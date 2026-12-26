"""Run tikflowso locally with python3 server.py."""
import argparse
import csv
import fcntl
import hashlib
import hmac
import io
import json
import logging
import mimetypes
import os
import re
import sqlite3
import threading
import zipfile
from contextlib import closing, ExitStack
from decimal import Decimal
import model_spend
import operations
import recycle
import request_limits
import uuid
import time
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler
from itertools import islice
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlsplit

import analytics
import account_security
import admin_dashboard
import customer_operations
import profit_ledger
import profit_stripe
import assistant_chats
import billing
import backup_vault
import contacts
import feeds
import partnerships
import studio
import purchase
import stream
import export_jobs
import insights
import inspiration
import daily_references
import notifications
import transcription
import vision
import platform_admin
import control_settings
from remake import content as content_studio, content_jobs, platforms, routes as remake_routes, store as remake_store, works as remake_works
import research_usage
import research_trials
import source_reconciliation
import research_decisions
import support_cases
import settings
import workspace as ws

ROOT = Path(__file__).resolve().parent
DATABASE = ROOT / ".data" / "tikflowso.sqlite3"
ROUTES = {"meta","overview","rankings","detail","trends","markets","trend-study"}


def connect():
    db = sqlite3.connect(DATABASE, timeout=15)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    return db


def initialize():
    DATABASE.parent.mkdir(parents=True, exist_ok=True)
    with closing(connect()) as db, db:
        if db.execute("PRAGMA user_version").fetchone()[0]>1:
            raise RuntimeError("数据库来自更新的发布版本，请使用对应镜像或恢复升级前备份")
        mode="WAL" if sqlite3.sqlite_version_info >= (3,51,3) or sqlite3.sqlite_version_info in ((3,50,7),(3,44,6)) else "DELETE"
        if db.execute("PRAGMA journal_mode="+mode).fetchone()[0].upper()!=mode:
            raise RuntimeError("数据库未能启用安全日志模式")
        analytics.init(db)
        source_reconciliation.init(db)
        daily_references.init(db)
        feeds.schema(db)
        operations.init(db)
        research_usage.init(db)
        research_trials.init(db)
        research_decisions.init(db)
        ws.init(db)
        # The exclusive server lock guarantees that these attempts have no surviving worker.
        db.execute("""UPDATE cost_attempts SET state='failed',finished_month=strftime('%Y-%m','now')
                      WHERE state='running'""")
        remake_store.init(db)
        assistant_chats.init(db)
        support_cases.init(db)
        platform_admin.init(db,DATABASE)
        contacts.init(db)
        export_jobs.init(db)
        stream.init(db)
        billing.init(db)
        partnerships.init(db)
        # Referral attribution is written only in a successful signup transaction.
        db.execute("""UPDATE users SET registered_day=(SELECT date(r.registered,'unixepoch')
                   FROM partner_referrals r WHERE r.buyer=users.id)
                   WHERE email IS NOT NULL AND registered_day IS NULL AND id IN (SELECT buyer FROM partner_referrals)""")
        db.execute("PRAGMA user_version=1")


def research_output_key(user,path,data):
    key = data.get("task_key", uuid.uuid4().hex)
    if not isinstance(key,str) or not re.fullmatch(r"[a-f0-9]{32}", key):
        raise ValueError("研究任务编号无效")
    # The first answer may create a chat even when the cloud fails and a local answer is saved.
    # Bind the opaque retry key to the same actor, workspace and brief without storing its text.
    brief = {k:v for k,v in data.items() if k not in ("chat","task_key")}
    return ws.digest(json.dumps([user["id"],ws.workspace(user),path,key,brief],sort_keys=True))


def validate_content_links(db,user,path,data):
    """Bind shared production to an authorized immutable revision, without copying a private chat."""
    if path == "quotes":
        records = data.get("items")
        if not isinstance(records,list) or len(records)>40:
            raise ValueError("请核对制作清单")
    elif path in ("assets","frames","drafts"):
        records = [data.get("data") if path=="drafts" else data]
    else:
        return
    for record in records:
        if not isinstance(record,dict):
            raise ValueError("请核对研究来源")
        linked = any(k in record for k in ("script_chat","script_turn","script_revision"))
        timed = "timeline" in record or "subtitle_png" in record
        if timed and (not linked or path != "quotes" or record.get("kind") != "sequence"):
            raise ValueError("配时字幕需要已保存的分镜脚本")
        if not linked and "decision_id" not in record and "decision_version" not in record:
            continue
        scope = {k:record.get(k) for k in ("source","market","date","days")}
        product = record.get("product")
        decision = assistant_chats.validate_decision(db,user,record,scope,product)
        if linked:
            params = {k:record.get("script_"+k) for k in ("chat","turn","revision")}
            saved = assistant_chats.draft(db,user,params)
            if timed:
                if not saved.get("timeline") or saved["timeline"] != record.get("timeline"):
                    raise ws.RequestError(409, "字幕与保存的口播不符，请重新载入稿件")
                record["timeline"] = saved["timeline"]
            if (saved["scope"]!=scope or saved["product_id"]!=product or
                    saved.get("decision_id")!=decision.get("decision_id") or saved["locale"]!=record.get("language")):
                raise ws.RequestError(409,"稿件与商品、研究窗口、判断或目标语言不符")


def body_json(raw, *, precise=False):
    value = json.loads(raw or b"{}", parse_float=Decimal if precise else float)
    if not isinstance(value,dict): raise ValueError("请求体必须为 JSON 对象")
    return value


def snapshot_rows(data, *, allow_rows=False):
    formats = [key for key in ("json", "csv", "rows") if key in data]
    if len(formats) != 1 or (formats[0] == "rows" and not allow_rows):
        raise ValueError("请只提供一种快照数据格式")
    key = formats[0]
    if key == "rows":
        return data[key]
    if not isinstance(data[key], str):
        raise ValueError("快照文件内容须为文本")
    content = data[key].removeprefix("\ufeff")
    if key == "csv":
        return list(analytics.csv_rows(io.StringIO(content, newline="")))
    return json.loads(content, parse_float=Decimal)


def csv_safe(value):
    return "'"+value if isinstance(value,str) and value.lstrip().startswith(("=","+","-","@")) else value


class QueueExport(Exception):
    pass


def csv_export(db,params,*,scope=None):
    first = analytics.scope_for(db,params) if scope is None else scope
    kind=params.get("kind") or "products"
    metric,rows=analytics.ranking_rows(db,first,{**params,"kind":kind})
    matches=list(islice(rows,1001))
    if len(matches)>1000:
        raise QueueExport
    matches.sort(key=analytics.ranking_order(metric))
    out = io.StringIO()
    export_jobs.write_csv(out,first,matches)
    return out.getvalue().encode("utf-8-sig"),len(matches)


class Handler(BaseHTTPRequestHandler):
    server_version = "tikflowso"

    audience = "product"
    cookie_name = "tikflowso"

    def log_message(self, fmt, *args):
        pass

    def send_response(self,code,message=None):
        self.result_status=code
        super().send_response(code,message)

    def end_headers(self):
        self.send_header("X-Content-Type-Options","nosniff")
        self.send_header("Referrer-Policy","same-origin")
        self.send_header("X-Frame-Options","SAMEORIGIN")
        self.send_header("Content-Security-Policy","default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob: https:; media-src 'self' blob:; connect-src 'self' blob:; object-src 'none'; frame-ancestors 'self'; base-uri 'self'; form-action 'self'")
        if os.getenv("TIKFLOWSO_PUBLIC_URL","").startswith("https://"): self.send_header("Strict-Transport-Security","max-age=31536000")
        self.send_header("X-Request-ID",getattr(self,"request_id",""))
        super().end_headers()

    def reply(self, status, payload, mime="application/json; charset=utf-8", headers=None):
        if not isinstance(payload,bytes):
            payload=json.dumps(payload,ensure_ascii=False,allow_nan=False).encode()
        self.send_response(status)
        self.send_header("Content-Type",mime)
        self.send_header("Content-Length",str(len(payload)))
        self.send_header("Cache-Control",getattr(self,"cache_control","no-store"))
        if getattr(self,"fresh",None):
            cookie=f"{self.cookie_name}={self.fresh}; HttpOnly; Path=/; SameSite=Lax; Max-Age=2592000"
            if os.environ.get("TIKFLOWSO_PUBLIC_URL","").startswith("https://"): cookie+="; Secure"
            self.send_header("Set-Cookie",cookie)
        for k,v in (headers or {}).items(): self.send_header(k,v)
        self.end_headers()
        self.wfile.write(payload)

    def current(self,db,create=True):
        cookie = SimpleCookie()
        cookie.load(self.headers.get("Cookie",""))
        token = cookie.get(self.cookie_name)
        self.token = token.value if token else ""
        user = ws.session(db,self.token,audience=self.audience) if token else None
        if user is not None and platform_admin.access(db,user)["admin"]:
            if not db.execute("SELECT 1 FROM sessions WHERE digest=? AND assured=1",(ws.digest(self.token),)).fetchone():
                user=None
        if user is None and create:
            user = ws.guest(db)
            self.fresh = ws.issue_session(db,user["id"],audience=self.audience)
            self.token = self.fresh
        return user

    def draft_scope(self,user):
        return ws.digest(f"decision:{self.token}:{user['id']}:{ws.workspace(user)}")

    def handle_request(self,stack):
        self.fresh=None
        req=urlsplit(self.path)
        path=unquote(req.path)
        host=self.headers.get("Host","")
        public=urlsplit(os.environ.get("TIKFLOWSO_PUBLIC_URL",""))
        public_host=public.netloc
        if not (host == public_host and host or re.fullmatch(r"(?:localhost|127\.0\.0\.1|\[::1\])(?::[0-9]+)?",host)):
            raise ws.RequestError(403,"未知站点域名，请检查 TIKFLOWSO_PUBLIC_URL")
        if self.audience=="product" and (path.startswith(("/api/admin/","/internal/")) or path=="/api/admin-handoff"):
            raise LookupError("页面不存在")
        if path == "/health" and self.command=="GET":
            try:
                with closing(connect()) as db:
                    db.execute("SELECT 1 FROM platform_admins LIMIT 1").fetchone()
            except sqlite3.Error:
                return self.reply(503,{"status":"unavailable"})
            return self.reply(200,{"status":"ok"})
        if path=="/downloads/tikflowso-extension.zip" and self.command=="GET":
            buffer=io.BytesIO()
            with zipfile.ZipFile(buffer,"w",zipfile.ZIP_DEFLATED,strict_timestamps=False) as archive:
                for name in ("manifest.json","popup.html","popup.js","identify.js","_locales/en/messages.json","_locales/zh_CN/messages.json"):
                    archive.write(ROOT/"extension"/name,name)
            return self.reply(200,buffer.getvalue(),"application/zip",{"Content-Disposition":'attachment; filename="tikflowso-extension.zip"'})
        if not path.startswith("/api/"):
            if self.command != "GET": raise ws.RequestError(405,"请求方法无效")
            if path in ("/","/board","/index.html"):
                with closing(connect()) as db,db: self.current(db)
                path="/index.html"
            base = ROOT / "web"
            directory = os.environ.get("TIKFLOWSO_PRODUCT_DIR")
            if directory:
                version = json.loads((Path(directory) / "active.json").read_text())["current"]
                if not re.fullmatch(r"[0-9a-f]{64}", version):
                    raise ws.RequestError(503, "产品版本不可用")
                base = Path(directory) / version
            base = base.resolve()
            file=(base/path.lstrip("/")).resolve()
            if not file.is_relative_to(base) or not file.is_file(): raise LookupError("页面不存在")
            if path!="/index.html":
                self.cache_control="private, no-cache"
                content=file.read_bytes()
                tag='"'+hashlib.sha256(content).hexdigest()+'"'
                if self.headers.get("If-None-Match")==tag: return self.reply(304,b"",headers={"ETag":tag})
                return self.reply(200,content,mimetypes.guess_type(file.name)[0] or "application/octet-stream",{"ETag":tag})
            return self.reply(200,file.read_bytes(),mimetypes.guess_type(file.name)[0] or "application/octet-stream")
        params={k:v[-1] for k,v in parse_qs(req.query).items()}
        raw=b""
        original_asset=None
        if self.command=="POST":
            origin=self.headers.get("Origin")
            scheme=public.scheme if public_host==host else "http"
            if origin and origin!=scheme+"://"+host: raise ws.RequestError(403,"请求来源不匹配")
            size=int(self.headers.get("Content-Length","0"))
            binary=path in ("/api/transcribe","/api/video-analysis","/api/partners/asset","/api/remakes/upload")
            limit=transcription.LIMIT_BYTES if path in ("/api/transcribe","/api/video-analysis") else 12*1024*1024
            if path=="/api/content-remakes/assets": limit=15*1024*1024
            if path=="/api/remakes/upload": limit=remake_works.media.MAX_BYTES+48000
            if not 0<=size<=limit: raise ws.RequestError(413,"文件超过大小上限")
            if self.headers.get_content_type()!=("application/octet-stream" if binary else "application/json"):
                raise ws.RequestError(415,"请求内容类型无效")
            if self.headers.get("Transfer-Encoding") or len(self.headers.get_all("Content-Length",[]))!=1:
                raise ws.RequestError(400,"请求必须包含唯一且明确的长度")
            if binary or size>128*1024:
                with closing(connect()) as pre:
                    actor=self.current(pre,create=False)
                    if binary or path in ("/api/content-remakes/assets","/api/import","/api/normalize-snapshots","/api/generate","/api/assistant/ask"):
                        if actor is None: raise ws.RequestError(401,"请先打开工作台或登录")
                        if path!="/api/transcribe": ws.signed_in(actor)
                        if path in ("/api/import","/api/normalize-snapshots"): ws.admin(actor)
                        if path=="/api/partners/asset":
                            original_asset=partnerships.require_asset(pre,actor,int(params.get("id",0)))
                    principal=("workspace",ws.workspace(actor)) if actor and actor["email"] else ("address",self.client_address[0])
                stack.enter_context(request_limits.admit(principal))
            raw=request_limits.receive(self,size,binary,stack)
        with closing(connect()) as db, db:
            if path=="/api/stream" and self.command=="POST":
                auth=self.headers.get("Authorization","").split(" ",1)
                data=stream.ingest(db,auth[1] if len(auth)==2 and auth[0].lower()=="bearer" else "",body_json(raw))
            elif path=="/api/notifications/feedback" and self.command=="POST":
                data=notifications.feedback(db,raw,self.headers.get("X-Notification-Signature"))
            elif path=="/api/billing/webhook" and self.command=="POST":
                data=billing.webhook(db,raw,self.headers.get("Stripe-Signature",""))
            else:
                v1=path.startswith("/api/v1/")
                if v1:
                    if self.command!="GET" or path.split("/")[-1] not in ROUTES: raise LookupError("接口不存在")
                    auth=self.headers.get("Authorization","").partition(" ")
                    key=db.execute("SELECT uid FROM access_keys WHERE digest=?",(ws.digest(auth[2]),)).fetchone()
                    if auth[0].lower()!="bearer" or not key: raise ws.RequestError(401,"访问密钥无效")
                    user=ws.get_user(db,key[0])
                    path=path.replace("/api/v1/","/api/",1)
                    ws.consume_api(db,user)
                    db.commit()  # Authenticated attempts count toward the minute limit even if the query fails.
                    ws.consume(db,user,"api")
                else:
                    user=self.current(db)
                self.actor,self.owner=user["id"],ws.workspace(user)
                if path.startswith("/api/admin/"):
                    action=path.removeprefix("/api/admin/")
                    if action=="access" and self.command=="GET":return self.reply(200,platform_admin.access(db,user))
                    data=body_json(raw) if self.command=="POST" else {}
                    if action=="claim" and self.command=="POST":
                        result=platform_admin.claim(db,user,DATABASE,data.get("code"),session_token=self.token)
                        self.fresh=ws.issue_session(db,user["id"],audience=self.audience)
                        db.commit()
                        return self.reply(200,result)
                    platform_admin.require_session(db,user,self.token)
                    if action=="dashboard" and self.command=="GET":
                        return self.reply(200,admin_dashboard.report(db,params.get("month"),params.get("rank_by","metered")))
                    if action=="customers" and self.command=="GET":
                        return self.reply(200,customer_operations.report(db,params))
                    if action=="balance-facts" and self.command=="GET":
                        period=profit_ledger.period(params.get("month"))
                        facts=profit_ledger.monthly_facts(db,period)
                        self.send_response(200)
                        self.send_header("Content-Type","application/x-ndjson")
                        self.send_header("Cache-Control","no-store")
                        self.end_headers()
                        self.wfile.write(json.dumps(period).encode()+b"\n")
                        for row in facts:
                            self.wfile.write(json.dumps(row,ensure_ascii=False).encode()+b"\n")
                        self.wfile.write(b'{"complete":true}\n')
                        return
                    if action=="profit" and self.command=="GET" and "owner" in params:
                        return self.reply(200,profit_ledger.detail(db,params))
                    if action=="profit-entry" and self.command=="POST":
                        result=profit_ledger.save(db,user,data)
                        db.commit()
                        return self.reply(200,result)
                    if action=="profit-sync" and self.command=="POST":
                        owner=customer_operations.positive(data.get("owner"))
                        profit_ledger.customer(db,profit_ledger.period(data.get("month")),owner)
                        db.commit()
                        return self.reply(200,profit_stripe.history(db,owner,billing._stripe))
                    if action=="customer-followup" and self.command=="POST":
                        result=customer_operations.save_followup(db,user,data)
                        db.commit()
                        return self.reply(200,result)
                    if action=="platforms":
                        db.commit()
                        with model_spend.scope(connect,ws.workspace(user)):
                            result = platforms.manage(db,0,data) if self.command=="POST" else platforms.listing(db,0)
                        return self.reply(200,result)
                    if action=="operations" and self.command=="GET": return self.reply(200,operations.overview(db))
                    if action=="retry" and self.command=="POST":
                        if data.get("event"):
                            changed=db.execute("UPDATE webhook_inbox SET state='retry',tries=0,due=0 WHERE event=? AND state='failed'",(ws.ident(data["event"],200),))
                        elif data.get("job"):
                            changed=db.execute("UPDATE export_jobs SET state='queued',lease=NULL,finished=NULL,error=NULL WHERE job=? AND state='failed'",(int(data["job"]),))
                        else:
                            changed=db.execute("UPDATE deliveries SET status='retry',attempts=0,due=0 WHERE aid=? AND channel=? AND status='failed'",(int(data["aid"]),ws.ident(data["channel"])))
                        return self.reply(200,{"queued":bool(changed.rowcount)})
                    if action=="monitor-capacity":
                        return self.reply(200,ws.monitor_capacity.review(db,user,data) if self.command=="POST" else ws.monitor_capacity.history(db,user,params,operator=True))
                    if action=="support":
                        return self.reply(200,support_cases.handle(db,user,data if self.command=="POST" else params,
                            operator=True,write=self.command=="POST"))
                    if self.command=="GET" and action=="weekly":
                        report=research_usage.weekly(db,params.get("date"),billing_enabled=billing.status(db,user)["configured"])
                        report["trials"]=research_trials.weekly(db,report["start"],report["end"])
                        return self.reply(200,report)
                    if self.command=="POST" and action=="trials":
                        result=research_trials.record(db,data)
                        db.commit()
                        return self.reply(200,result)
                    samples={"sample/en":"en.png","sample/zh":"zh.png","sample/empty":"empty.png","sample/video":"two-shots.mp4"}
                    if self.command=="GET" and action in samples:
                        file=platform_admin.SAMPLES/samples[action]
                        return self.reply(200,file.read_bytes(),mimetypes.guess_type(file.name)[0])
                    if self.command=="GET" and action=="settings":return self.reply(200,platform_admin.state(DATABASE))
                    if self.command=="GET" and action=="jobs":return self.reply(200,{"items":platform_admin.jobs(db)})
                    if self.command=="POST" and action=="provider":return self.reply(200,platform_admin.save(data,DATABASE))
                    if self.command=="POST" and action=="prompt":return self.reply(200,platform_admin.save_prompt(data))
                    if self.command=="POST" and action=="jobs":return self.reply(200,platform_admin.launch(db,connect,DATABASE,user,data))
                    raise LookupError("未知管理操作")
                if path=="/api/model-platforms":
                    ws.signed_in(user)
                    db.commit()
                    with model_spend.scope(connect,ws.workspace(user)):
                        result = (platforms.manage(db,user["id"],body_json(raw)) if self.command=="POST"
                                  else platforms.listing(db,user["id"]))
                    return self.reply(200,result)
                if user["email"]:
                    stack.enter_context(platforms.scope(db,user["id"]))
                if path==content_studio.ROOT or path.startswith(content_studio.ROOT+"/"):
                    with remake_store.using(connect):
                        request = body_json(raw) if raw else {}
                        if self.command=="POST":
                            validate_content_links(db,user,path[len(content_studio.ROOT):].strip("/"),request)
                        return content_studio.handle(self,db,user,path,params,request,connect)
                if path=="/api/remakes" or path.startswith("/api/remakes/"):
                    db.commit()
                    with remake_store.using(connect):
                        return remake_routes.handle(self,db,user,path,params,raw if isinstance(raw,Path) else body_json(raw))
                ws.check_source(db,user,params.get("source","demo"))
                if path=="/api/video-analysis" and self.command=="POST":
                    ws.signed_in(user)
                    if vision.status()=="configured" and not model_spend.policy(db,ws.workspace(user),params.get("source","demo"),studio.destination("video-analysis")):
                        raise ws.RequestError(403,"此来源尚未授权云端视频处理")
                    value=self.generate_with_quota(db,user,lambda:vision.analyze_video(raw,params.get("brief","")))
                    return self.reply(200,value)
                if path=="/api/transcribe" and self.command=="POST":
                    db.commit()
                    return self.reply(200,transcription.transcribe(raw,params.get("language","auto")))
                if path=="/api/partners/asset":
                    asset_id=int(params.get("id","0"))
                    if self.command=="POST":
                        data=partnerships.asset(db,user,asset_id,raw.read_bytes(),params.get("name",""),
                                                params.get("expires",""),expected=original_asset)
                        db.commit()
                        return self.reply(200,data)
                    file=partnerships.asset(db,user,asset_id)
                    return self.reply(200,file["bytes"],"application/octet-stream",{
                        "Content-Disposition":"attachment; filename*=UTF-8''"+quote(file["filename"],safe="")})
                if self.command=="GET":
                    if path=="/api/exports/file":
                        size,blob=export_jobs.file_for(db,user,int(params.get("job","0")))
                        with blob:
                            job=db.execute("SELECT params,rows FROM export_jobs WHERE job=?",(int(params["job"]),)).fetchone()
                            filters=json.loads(job["params"])
                            scope=analytics.scope_for(db,filters) if job["rows"] and filters.get("kind","products")=="products" else None
                            self.send_response(200)
                            self.send_header("Content-Type","text/csv; charset=utf-8")
                            self.send_header("Content-Length",str(size))
                            self.send_header("Content-Disposition",'attachment; filename="tikflowso-rankings.csv"')
                            self.send_header("Cache-Control","private, no-store")
                            self.end_headers()
                            while block:=blob.read(65536): self.wfile.write(block)
                        if scope:
                            db.commit()
                            research_usage.record(db,ws.workspace(user),scope,"export")
                        return
                    if path=="/api/contacts/export":
                        ws.admin(user)
                        if ws.effective_plan(db,user)!="team": raise ws.RequestError(403,"批量导出合作联系方式需要团队套餐")
                        rows=contacts.catalog(db,user,params)
                        buf=io.StringIO()
                        fields=("source","market","id","name","email","channel","rights")
                        writer=csv.DictWriter(buf,fields)
                        writer.writeheader()
                        for r in rows:
                            writer.writerow({k:csv_safe(r[k]) for k in fields})
                        ws.consume(db,user,"export_rows",len(rows))
                        db.commit()
                        return self.reply(200,buf.getvalue().encode("utf-8-sig"),"text/csv; charset=utf-8",{"Content-Disposition":'attachment; filename="creator-contacts.csv"'})
                    if path=="/api/export":
                        db.commit()
                        db.execute("BEGIN")
                        export_scope=analytics.scope_for(db,params)
                        try: blob,row_count=csv_export(db,params,scope=export_scope)
                        except QueueExport:
                            db.rollback()
                            params={**params,"date":export_scope["date"]}
                            key=ws.digest(json.dumps(params,sort_keys=True)+str(ws.now()//60))
                            result=export_jobs.submit(db,user,{"params":params,"request_key":key})
                            db.commit()
                            return self.reply(202,{**result,"state":"queued"},headers={"Location":"/api/exports"})
                        db.commit()
                        db.execute("BEGIN IMMEDIATE")
                        user=ws.get_user(db,user["id"])
                        ws.check_source(db,user,params.get("source","demo"))
                        ws.consume(db,user,"export_rows",row_count)
                        if row_count and params.get("kind","products")=="products":
                            research_usage.record(db,ws.workspace(user),export_scope,"export")
                        db.commit()
                        return self.reply(200,blob,"text/csv; charset=utf-8",{"Content-Disposition":'attachment; filename="tikflowso-rankings.csv"'})
                    data=self.read(db,user,path,params)
                    if not v1 and params.get("entry")=="welcome" and path in ("/api/overview","/api/detail","/api/rankings"):
                        db.commit()
                        destination={"/api/overview":"dashboard","/api/detail":"detail","/api/rankings":"products"}[path]
                        research_usage.visit(db,user["id"],self.draft_scope(user),params,destination)
                    if not v1 and (path=="/api/meta" or (path=="/api/detail" and "decision_evidence" in data)):
                        data["draft_scope"]=self.draft_scope(user)
                    # Search, monitoring and guide lookups reuse rankings without opening a selection board.
                    if not v1 and params.get("kind","products")=="products" and (
                            path=="/api/detail" or (path=="/api/rankings" and params.get("intent")=="selection")):
                        db.commit()
                        if path=="/api/detail":
                            research_usage.record(db,ws.workspace(user),data,"detail",params.get("id",""))
                        else:
                            research_usage.record(db,ws.workspace(user),data,"list",empty=not data["total"])
                else:
                    data=self.write(db,user,path,body_json(raw, precise=path=="/api/import"))
        self.reply(200,data)

    def read(self,db,user,path,params):
        if path=="/api/research-decisions":return research_decisions.read(db,user,params)
        if path=="/api/research-publications":return research_decisions.publications(db,user,params)
        if path=="/api/monitor-capacity":return ws.monitor_capacity.history(db,user,params)
        if path=="/api/plans":return ws.LIMITS
        if path=="/api/product-brief":
            scope=analytics.scope_for(db,params)
            item=ws.ident(params.get("product_id"),160)
            row=db.execute("""SELECT name,category,date,profile_json FROM analytics_daily WHERE source=:source AND
                market=:market AND kind='products' AND id=:item AND date BETWEEN :start_date AND :date
                ORDER BY date DESC LIMIT 1""",{**scope,"item":item}).fetchone()
            if not row:
                raise LookupError("当前市场和时间范围内没有此商品")
            research_usage.preview(db,user["id"],ws.workspace(user),self.draft_scope(user),not user["email"],scope,item)
            reviews = json.loads(row["profile_json"] or "{}").get("reviews", [])
            hint = purchase.shot_hint(reviews, item, row["date"], scope, params.get("locale")=="en-US",
                                      row["name"], row["category"])
            return {"name":row["name"], "category":row["category"], "product_id":item, "shot_hint":hint}
        if path=="/api/product-examples":
            # No arbitrary queries, quota use or synthetic visits to the research funnel.
            ws.check_source(db,user,"demo")
            scope=analytics.scope_for(db,{"source":"demo","market":"US","date":analytics.DEMO_END.isoformat(),"days":"7"})
            examples={}
            for sort in ("gmv","sales"):
                page=analytics.ranking_page(db,scope,{"kind":"products","sort":sort,"limit":"1"})
                if not page["items"]: raise LookupError("暂无演示商品")
                row=page["items"][0]
                examples[sort]={"item":row,"evidence":research_decisions.evidence(db,scope,row["id"])}
            research_usage.visit(db,user["id"],self.draft_scope(user),params)
            return {"total":page["total"],"examples":examples}
        if path=="/api/assistant/skills":return studio.research_skills.catalog()
        if path=="/api/assistant/draft":return assistant_chats.draft(db,user,params)
        if path=="/api/assistant/chats":return assistant_chats.history(db,user,params.get("chat"))
        if path=="/api/support": return support_cases.handle(db,user,params)
        if path=="/api/ranking-presets": return ws.ranking_presets(db,user,params)
        if path=="/api/inspiration":
            if not db.in_transaction: db.execute("BEGIN")
            return inspiration.board(db,params)
        if path=="/api/inspiration/videos":
            return daily_references.edition(db,params)
        if path=="/api/exports": return export_jobs.listing(db,user)
        if path=="/api/trend-study":
            if not db.in_transaction: db.execute("BEGIN")
            return insights.study(db,params)
        if path=="/api/alerts": return notifications.inbox(db,ws.workspace(user))
        if path in {"/api/"+route for route in ROUTES}:
            if path=="/api/detail": ws.consume(db,user,"detail_views")
            if not db.in_transaction: db.execute("BEGIN")
            data=analytics.handle(db,path,params)
            if path=="/api/rankings" and params.get("kind","products")=="products" and params.get("candidates")!="1":
                data["reconciliation"]=source_reconciliation.report(db,data["source"],data["market"],
                                                                   data["start_date"],data["date"])
            if path=="/api/detail" and data["item"]["kind"]=="products":
                data["decision_evidence"]=research_decisions.evidence(db,data,data["item"]["id"],data["related"])
                data["opportunity_context"]=research_decisions.opportunity_context(db,data["decision_evidence"],data["item"])
                data["market_reconciliation"]=source_reconciliation.summary(db,data)
                data["reference_options"]=research_decisions.references(db,data,data["item"]["id"])
            if path=="/api/overview" and (preview:=data.get("live_preview",{}).get("room")):
                bounded = bool(preview["start_at"] and preview["end_at"])
                if bounded or not preview["series"]:
                    stamps = db.execute("""SELECT stamp,value FROM stream_points WHERE source=:source AND market=:market
                        AND kind='lives' AND id=:id AND metric='online_viewers' AND stamp>=:begin AND stamp<=:end
                        AND stamp>=:start_date AND stamp<date(:date,'+1 day')
                        ORDER BY stamp DESC LIMIT 100""",
                        {**data,"id":preview["id"],"begin":preview["start_at"] if bounded else data["start_date"],
                         "end":preview["end_at"] if bounded else data["date"]+"T23:59:59.999999+00:00"}).fetchall()
                    if stamps:
                        preview.update(series=[{"time":stamp,"value":value} for stamp,value in reversed(stamps)],
                                       series_basis="session" if bounded else "window",series_source="stream")
            if path=="/api/detail" and data["item"]["kind"]=="lives":
                data["live_analysis"]["points"]=stream.recent(db,{**data,**data["item"]},window=(data["start_date"],data["date"]))
            if path=="/api/meta":
                allowed={r[0] for r in db.execute(analytics.source_policy.VISIBLE,(ws.workspace(user),))}
                data["sources"]=[s for s in data["sources"] if s["id"] in allowed]
            return data
        if path=="/api/partners" or path.startswith("/api/partners/"):
            return partnerships.handle(db,user,path,"GET",params)
        if path=="/api/model-permissions":
            ws.admin(user)
            source=params.get("source","demo")
            owner=ws.workspace(user)
            return {"items":[{"destination":d,"permission":model_spend.policy(db,owner,source,d)} for d in
                    sorted(set(filter(None,(studio.destination("agent"),studio.destination("image_translate"))))) ]}
        if path=="/api/recycle":
            ws.admin(user)
            return {"items":recycle.listing(db,ws.workspace(user))}
        if path=="/api/notifications/preferences":
            ws.admin(user)
            return {channel:bool(enabled) for channel,enabled in db.execute("SELECT channel,enabled FROM notification_preferences WHERE owner=?",(ws.workspace(user),))}
        if path=="/api/contacts": return {"items":contacts.catalog(db,user,params)}
        if path=="/api/me": return {**ws.me(db,user),"platform_admin":platform_admin.access(db,user)["admin"]}
        if path in ("/api/favorites","/api/monitors"):
            data=ws.list_items(db,user,path.split("/")[-1])
            if path=="/api/monitors":
                for monitor in data["items"]: monitor["points"]=stream.recent(db,monitor)
            return data
        if path=="/api/keys": return ws.keys(db,user)
        if path=="/api/config": return {"version":"1.4.0","transcription":transcription.available(),"model":studio.model_configured(),"cloud_vision":vision.configured(),"vision_provider":vision.selected(),"vision_status":vision.status(),"vision_model":vision.model() if vision.configured() else None, "billing":billing.status(db,user)}
        if path=="/api/imports":
            owner=ws.workspace(user)
            if not db.in_transaction: db.execute("BEGIN")
            visible=analytics.source_policy.VISIBLE
            coverage=db.execute(f"""WITH latest AS (
                SELECT source,market,MAX(date) AS day FROM analytics_daily
                WHERE source IN ({visible}) GROUP BY source,market)
                SELECT l.*,COUNT(*) AS rows FROM latest l JOIN analytics_daily d
                ON (d.source,d.market,d.date)=(l.source,l.market,l.day)
                GROUP BY l.source,l.market ORDER BY l.source,l.market""",(owner,))
            revisions=[]
            for r in db.execute(f"""SELECT * FROM snapshot_revisions WHERE source IN ({visible})
                                   ORDER BY revision DESC LIMIT 25""",(owner,)):
                before,after=json.loads(r["before_json"]),json.loads(r["after_json"])
                revisions.append({**{k:r[k] for k in ("revision","source","market","kind","id","date","changed_at")},
                                  "changes":{k:[before[k],v] for k,v in after.items() if before[k]!=v}})
            return {"deliveries":feeds.delivery_health(db,owner) if os.environ.get("TIKFLOWSO_FEEDS") else [],
                    "coverage":[dict(row) for row in coverage],"revisions":revisions,"items":[dict(row) for row in db.execute(
                "SELECT * FROM imports WHERE owner=? ORDER BY batch DESC LIMIT 25",(owner,))]}
        raise LookupError("接口不存在")

    def generate_with_quota(self,db,user,operation,*,research_key=None,after_input=False):
        period = attempt = None
        def admit():
            nonlocal period, attempt
            current=ws.consume(db,user,"generation")
            if research_key is not None:
                db.execute("INSERT OR IGNORE INTO cost_outputs(id,kind,owner) VALUES(?,'research',?)", (research_key,ws.workspace(user)))
                attempt = model_spend.begin_attempt(db,research_key,'answer')
            db.commit()
            period = current
            spend["attempt"] = attempt

        with model_spend.scope(connect,ws.workspace(user)) as spend:
            try:
                if after_input:
                    result = operation(admit)
                else:
                    admit()
                    result = operation()
                if attempt is not None:
                    model_spend.finish_attempt(db,attempt,success=not result.get("cloud_failed"),
                                               delivered=result.get("model_answer",False))
                    db.commit()  # The saved answer and the delivery must become visible together.
                return result
            except Exception:
                db.rollback()
                model_spend.finish_attempt(db,attempt,success=False)
                if period is not None and not spend["sent"]:
                    db.execute("UPDATE usage SET amount=max(amount-1,0) WHERE uid=? AND feature='generation' AND period=?",
                               (ws.workspace(user),period))
                db.commit()
                raise

    def write(self,db,user,path,data):
        if path=="/api/research-publications":
            return research_decisions.publications(db,user,data,write=True)
        if path=="/api/assistant/draft":return assistant_chats.save_draft(db,user,data)
        if path=="/api/research-decisions":
            if "draft_scope" in data and data["draft_scope"]!=self.draft_scope(user):
                raise ws.RequestError(403,"工作区已变更，请刷新商品详情")
            return research_decisions.save(db,user,data)
        if path=="/api/monitor-capacity":return ws.monitor_capacity.request(db,user,data)
        if path=="/api/normalize-snapshots":
            ws.admin(user)
            converted = analytics.daily_from_counters(snapshot_rows(data))
            # Unchanged source fields can carry exact Decimal prices through the conversion.
            return json.dumps(converted, ensure_ascii=False, allow_nan=False, default=str).encode()
        if path=="/api/admin-handoff":
            return {"proof":account_security.issue_handoff(db, user["id"], self.token)}
        if path=="/api/assistant/chats/remove":
            return assistant_chats.remove(db,user,data.get("chat"))
        if path=="/api/support": return support_cases.handle(db,user,data,write=True)
        if path=="/api/ranking-presets": return ws.ranking_presets(db,user,data,write=True)
        if path=="/api/saved-topics": return ws.save_topic(db,user,data)
        if path=="/api/exports": return export_jobs.submit(db,user,data)
        if path=="/api/alerts/read":
            db.execute("UPDATE alerts SET seen=1 WHERE owner=? AND aid=?",(ws.workspace(user),int(data["id"])))
            return {"ok":True}
        if path=="/api/partners" or path.startswith("/api/partners/"):
            return partnerships.handle(db,user,path,"POST",data)
        if path=="/api/model-permissions":
            ws.admin(user)
            source=ws.ident(data.get("source"),64)
            ws.check_source(db,user,source)
            dest=data.get("destination")
            if not dest or dest not in (studio.destination("agent"),studio.destination("image_translate")):
                raise ValueError("供应商或模型已变更，请重新选取")
            owner=ws.workspace(user)
            db.execute("DELETE FROM research_permissions WHERE owner=? AND source=? AND destination=?",(owner,source,dest))
            if data.get("allow") is True:
                db.execute("INSERT INTO research_permissions VALUES(?,?,?,?,?)",(owner,source,dest,
                           int(data.get("history") is True),int(data.get("comments") is True)))
            return {"ok":True}
        if path=="/api/recycle/restore": return recycle.restore(db,user,int(data["id"]))
        if path=="/api/notifications/preferences":
            ws.admin(user)
            for channel in ("email","sms"):
                if type(data.get(channel)) is not bool: raise ValueError("请选择通知通道")
                db.execute("INSERT OR REPLACE INTO notification_preferences VALUES(?,?,?)",(ws.workspace(user),channel,int(data[channel])))
            return {"ok":True}
        if path=="/api/password/reset":
            account_security.limit_attempt(db,"reset:"+self.client_address[0],self.client_address[0])
            account_security.reset_password(db,data.get("token"),data.get("password"))
            return {"ok":True}
        if path=="/api/sessions/revoke":
            ws.signed_in(user)
            account_security.revoke_sessions(db, user["id"])
            return {"ok":True}
        if path in ("/api/login","/api/register","/api/logout"):
            assured=False
            if path!="/api/logout":
                account_security.limit_attempt(db,data.get("email",""),self.client_address[0])
            if path=="/api/logout": uid=ws.guest(db)["id"]
            else: uid=ws.authenticate(db,path.split("/")[-1],data,user)
            if path=="/api/login" and platform_admin.access(db,ws.get_user(db,uid))["admin"]:
                account_security.verify_factor(db,uid,data.get("factor"))
                assured=True
            if path!="/api/logout": account_security.successful(db,data["email"],self.client_address[0])
            if path=="/api/register":
                partnerships.attribute(db,uid,data.get("referral_code"),data.get("referral_consent",False))
            db.execute("DELETE FROM sessions WHERE digest=?", (ws.digest(self.token),))
            self.fresh=ws.issue_session(db,uid,assured=assured,audience=self.audience)
            signed=ws.get_user(db,uid)
            if path!="/api/logout" and not user["email"] and data.get("resume_content") is True:
                original=self.draft_scope(user)
                self.token=self.fresh
                db.execute("""UPDATE research_previews SET session=? WHERE session=? AND actor=? AND guest=1
                    AND resumed IS NULL""",(self.draft_scope(signed),original,user["id"]))
            return ws.me(db,signed)
        if path=="/api/team/remove":
            ws.admin(user)
            db.execute("UPDATE users SET owner=NULL WHERE owner=? AND email=?",(user["id"],ws.email_value(data.get("email"))))
            return {"ok":True}
        if path=="/api/team/leave":
            ws.signed_in(user)
            db.execute("UPDATE users SET owner=NULL WHERE id=? AND owner IS NOT NULL",(user["id"],))
            return {"ok":True}
        if path=="/api/contacts": return contacts.mutate(db,user,data)
        if path=="/api/invite": return ws.invite(db,user,data)
        if path=="/api/join": return ws.join(db,user,data)
        if path in ("/api/favorites","/api/monitors"):
            result=ws.mutate_list(db,user,path.split("/")[-1],data)
            if path=="/api/monitors": ws.sample_workspace(db,ws.workspace(user))
            elif not data.get("remove") and data.get("kind")=="products":
                saved=db.execute("SELECT source,market,date,days FROM favorites WHERE owner=? AND market=? AND source=? AND kind=? AND id=?",
                                 (ws.workspace(user),data["market"],data["source"],data["kind"],data["id"])).fetchone()
                research_usage.record(db,ws.workspace(user),saved,"save",data["id"])
            return result
        if path=="/api/keys": return ws.keys(db,user,data)
        if path=="/api/checkout":
            ws.admin(user)
            return billing.checkout(db,user,data.get("plan"))
        if path=="/api/portal":
            ws.admin(user)
            return billing.portal(db,user)
        if path=="/api/assistant/ask":
            cloud = studio.model_configured()
            if cloud: ws.signed_in(user)
            return self.generate_with_quota(db,user,lambda admit:assistant_chats.answer(db,user,data,admit=admit),after_input=True,
                                            research_key=research_output_key(user,path,data) if cloud else None)
        if path=="/api/generate":
            data.pop("_cue_source",None)
            ws.check_source(db,user,str(data.get("source","demo")))
            # A remote inference may take seconds. Keep network I/O outside SQLite write locks.
            cloud = studio.model_configured()
            if cloud or (vision.configured() and data.get("tool")=="image_translate"): ws.signed_in(user)
            key = research_output_key(user,path,data) if cloud and data.get("tool")=="agent" else None
            return self.generate_with_quota(db,user,lambda admit=None:studio.generate(db,data,owner=ws.workspace(user),admit=admit),
                                            research_key=key,after_input=data.get("tool")=="agent")
        if path=="/api/import":
            ws.admin(user)
            label=ws.ident(data.get("source"),32)
            if not re.fullmatch(r"[a-zA-Z0-9_-]+",label): raise ValueError("来源标识支持字母、数字、下划线和短横线")
            source=f"ws-{ws.workspace(user)}-{label}"
            filename=ws.ident(data.get("filename") or "快照",180)
            actor=ws.workspace(user)
            try:
                rows=snapshot_rows(data, allow_rows=True)
                if not isinstance(rows,list) or not 1<=len(rows)<=20000: raise ValueError("每批需包含 1 至 20000 条记录")
                if not db.in_transaction: db.execute("BEGIN IMMEDIATE")
                result=analytics.import_rows(db,rows,source,owner=ws.workspace(user))
            except (ValueError,csv.Error) as exc:
                db.rollback()
                db.execute("INSERT INTO imports(owner,source,count,created,filename,status,error) VALUES(?,?,0,?,?,'failed',?)",
                           (actor,source,ws.now(),filename,str(exc)[:400]))
                db.commit()
                raise ValueError(str(exc)) from exc
            db.execute("INSERT INTO imports(owner,source,count,created,filename,latest_date) VALUES(?,?,?,?,?,?)",
                       (actor,source,len(rows),ws.now(),filename,result["date"]))
            result.update(market=str(rows[0]["market"]).strip().upper(),kind=rows[0]["kind"].strip())
            ws.sample_workspace(db,actor)
            return result
        raise LookupError("接口不存在")

    def dispatch(self):
        self.request_id=uuid.uuid4().hex
        studio.transport.request_id.set(self.request_id)
        started=time.monotonic()
        self.actor=self.owner=None
        error=None
        try:
            try:
                config = control_settings.read()
            except (OSError, ValueError):
                return self.reply(503,{"status":"unavailable","error":"后台配置无法读取"})
            with control_settings.pin(config), ExitStack() as stack:
                self.handle_request(stack)
        except (BrokenPipeError,ConnectionResetError): pass
        except (ws.RequestError,billing.BillingError) as exc:
            retry=getattr(exc,"retry_after",None)
            self.reply(exc.status,{"error":str(exc),**({"retry_after":retry} if retry else {})},
                       headers={"Retry-After":str(retry)} if retry else None)
        except (ValueError,TypeError) as exc: self.reply(400,{"error":str(exc)})
        except LookupError as exc: self.reply(404,{"error":str(exc)})
        except Exception as exc:
            error=type(exc).__name__
            logging.exception("Request failed %s",self.request_id)
            self.reply(500,{"error":"服务暂时无法处理请求，编号 "+self.request_id})
        finally:
            route=urlsplit(self.path)
            path=route.path.replace("/api/v1/","/api/",1)[:120]
            duration=round(1000*(time.monotonic()-started))
            status=getattr(self,"result_status",499)
            operations.observed(status,duration)
            logging.info(json.dumps({"id":self.request_id,"method":self.command,"path":path,"status":status,"ms":duration}))
            if path.startswith("/api/"):
                params=parse_qs(route.query)
                subject=next((str(params[k][0])[:120] for k in ("id","chat","job") if k in params),"")
                try:
                    with closing(connect()) as audit,audit:
                        operations.record(audit,self.actor,self.owner,path,self.command,subject,status,self.request_id,error)
                except sqlite3.Error: logging.exception("Audit storage unavailable %s",self.request_id)
    do_GET=do_POST=dispatch


class InternalHandler(Handler):
    audience = "operations"
    cookie_name = "tikflowso_ops"

    def handle_request(self,stack):
        # The public listener never maps this namespace. Only the operations service
        # holds the internal credential. Named commands still enforce the user's role.
        auth=self.headers.get("Authorization","")
        if not hmac.compare_digest(auth.encode(),self.server.service_auth):
            raise ws.RequestError(403,"服务身份无效")
        route=urlsplit(self.path)
        path=route.path.removeprefix("/internal/v1/")
        if not route.path.startswith("/internal/v1/") or not re.fullmatch(r"[a-z][a-z0-9/-]*",path):
            raise LookupError("未知内部接口")
        if path=="ready" and self.command=="GET":
            return self.reply(200,{"contract":1})
        allowed={"GET":{"me"},"POST":{"login","logout","admin-handoff"}}
        if not (path in allowed.get(self.command,set()) or path.startswith("admin/")):
            raise LookupError("未知内部接口")
        self.path="/api/"+path+("?"+route.query if route.query else "")
        return super().handle_request(stack)


def worker(stop):
    while not stop.wait(60):
        try:
            platforms.refresh_one(connect)
        except Exception:
            logging.exception("Model catalog refresh failed")
        try:
            with closing(connect()) as db:
                feeds.sync_configured(db)
        except Exception:
            logging.exception("Feed update failed")
        try:
            with closing(connect()) as db,db:
                ws.sample(db)
        except Exception:
            logging.exception("Monitor update failed")
        try:
            with closing(connect()) as db,db: operations.retention(db)
            if backup_vault.daily(DATABASE):
                with closing(connect()) as db,db: db.execute("INSERT OR REPLACE INTO maintenance_state VALUES('encrypted_backup',?)",(ws.now(),))
        except Exception:
            logging.exception("Daily encrypted backup failed")


def job_worker(stop,run_one):
    while not stop.is_set():
        try:
            if run_one(connect): continue
        except Exception:
            logging.exception("Background job failed")
        stop.wait(1)


def main():
    global DATABASE
    os.umask(0o077)
    logging.basicConfig(level=logging.INFO,format='%(message)s')
    settings.load()
    parser=argparse.ArgumentParser(description="tikflowso 本地分析服务")
    parser.add_argument("--ops-port",type=int,default=os.environ.get("TIKFLOWSO_OPS_PORT"),
                        help="Private core API port for the operations service")
    parser.add_argument("--ops-host",default=os.environ.get("TIKFLOWSO_OPS_HOST","127.0.0.1"))
    parser.add_argument("--db",type=Path,default=DATABASE)
    parser.add_argument("--port",type=int,default=8765)
    parser.add_argument("--host",default="127.0.0.1")
    args=parser.parse_args()
    DATABASE=args.db.resolve()
    control_settings.FILE=DATABASE.with_suffix(".providers.json")
    DATABASE.parent.mkdir(parents=True, exist_ok=True)
    # Keep a single worker pool per database for the lifetime of this server.
    instance_lock = open(str(DATABASE)+".server.lock","a")
    try:
        fcntl.flock(instance_lock,fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        parser.exit(1, "此数据库已有服务在运行\n")
    private=None
    if args.ops_port is not None:
        token=Path(os.environ["TIKFLOWSO_OPS_TOKEN_FILE"]).read_text().strip()
        if not re.fullmatch(r"[a-zA-Z0-9_-]{32,128}",token): parser.error("内部服务凭据格式无效")
        private=request_limits.Server((args.ops_host,args.ops_port),InternalHandler)
        private.service_auth=("Bearer "+token).encode()
    initialize()
    httpd=request_limits.Server((args.host,args.port),Handler)
    if private:
        threading.Thread(target=private.serve_forever,daemon=True).start()
    stop=threading.Event()
    threading.Thread(target=worker,args=(stop,),daemon=True).start()
    for task in (remake_works.run_one,content_jobs.run_one,export_jobs.run_one,notifications.run_one,billing.retry_one):
        threading.Thread(target=job_worker,args=(stop,task),daemon=True).start()
    print(f"tikflowso  http://{args.host}:{httpd.server_address[1]}",flush=True)
    try: httpd.serve_forever()
    except KeyboardInterrupt: pass
    finally:
        stop.set()
        if private:
            private.shutdown()
            private.server_close()
        httpd.server_close()
        instance_lock.close()


if __name__=="__main__": main()
