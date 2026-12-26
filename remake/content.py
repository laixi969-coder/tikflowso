"""Authenticated content studio HTTP endpoints. No external requests on workspace load."""

import base64
import hashlib
import io
import json
import zipfile
from urllib.parse import urlsplit

import model_spend
import privacy
import workspace as ws
from . import (
    content_jobs as jobs,
    content_media as cm,
    content_store as store,
    network,
    platforms,
    quality,
    routes,
    video_edits,
    works,
)
from .store import dumps, uid

ROOT = "/api/content-remakes"
EXT = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp", "video/mp4": "mp4"}


def hide_private_links(record):
    for k in ("script_chat", "script_turn", "script_revision"):
        record.pop(k, None)


def inventory(db, user):
    owner = ws.workspace(user)
    caps = {
        role: {
            "name": cfg["model"],
            "host": urlsplit(cfg["base"]).netloc,
            "personal": bool(cfg["owner"]),
            "fingerprint": hashlib.sha256(dumps(cfg).encode()).hexdigest(),
        }
        for role in ("vision", "wardrobe", "video", "share")
        if (cfg := platforms.route(role))
    }
    assets = []
    for row in db.execute(
        "SELECT id FROM content_assets WHERE owner=? ORDER BY created DESC,rowid DESC", (owner,)
    ):
        try:
            asset = store.authorize(db, owner, row["id"])
            if asset["actor"] != user["id"]:
                hide_private_links(asset["details"])
            asset["details"].pop("reviewer", None)
            if "note" in asset["details"]:
                asset["details"]["note"] = privacy.scrub(asset["details"]["note"])
            asset["reviews"] = [
                {**dict(r), "mine": bool(r["mine"]), "checks": json.loads(r["checks"])}
                for r in db.execute(
                    """SELECT reviewed,action,reason,checks,note,actor=? AS mine FROM content_reviews
                       WHERE asset=? AND owner=? ORDER BY reviewed DESC,rowid DESC LIMIT 5""",
                    (user["id"], asset["id"], owner),
                )
            ]
            assets.append(asset)
        except (LookupError, ws.RequestError, ValueError):
            a = store.lookup(db, owner, row["id"])
            assets.append(
                {
                    "id": a["id"],
                    "state": "blocked",
                    "name": "已失效或无权访问",
                    "market": a["market"],
                    "removable": user["id"] in (owner, a["actor"]),
                }
            )
    tasks = []
    for row in db.execute(
        """SELECT id,actor,spec,state,output,message,created,period,handle IS NOT NULL AS resumable FROM content_jobs
        WHERE owner=? AND actor=? ORDER BY created DESC,rowid DESC LIMIT 100""",
        (owner, user["id"]),
    ):
        spec = json.loads(row["spec"])
        spec.pop("subtitle_png", None)
        try:
            if spec["source"]:
                ws.check_source(db, user, spec["source"])
            for ref in spec["refs"]:
                store.authorize(db, owner, ref)
        except (LookupError, ws.RequestError, ValueError):
            continue
        spend = db.execute(
            """SELECT sum(CASE WHEN c.state='metered' THEN c.charged ELSE 0 END) AS metered,
            sum(CASE WHEN c.state='reserved' THEN c.reserved ELSE 0 END) AS pending
            FROM model_calls c JOIN cost_attempts a ON a.id=c.attempt_id WHERE a.output=?""",
            (row["id"],),
        ).fetchone()
        tasks.append({**dict(row), "spec": spec, **dict(spend)})
    drafts = []
    for r in db.execute(
        "SELECT id,title,revision,json_extract(data,'$.source') AS source FROM content_drafts WHERE owner=? ORDER BY updated DESC",
        (owner,),
    ):
        if not r["source"] or ws.analytics.source_policy.visible(db, owner, r["source"]):
            drafts.append(dict(r))
    return {
        "assets": assets,
        "tasks": tasks,
        "drafts": drafts,
        "caps": caps,
        "markets": list(ws.analytics.MARKETS),
        "motion_sizes": jobs.sizes(),
        "owner": owner == user["id"],
    }


def delivery(db, user, data, *, review=False):
    ids = data.get("ids")
    if not isinstance(ids, list) or not 1 <= len(ids) <= 40:
        raise ValueError("请选择 1 至 40 项")
    owner = ws.workspace(user)
    market = store.text(data, "market", 16)
    language = store.text(data, "language", 16)
    if language:
        quality.language(language)
    assets = [store.authorize(db, owner, ident, market=market, purpose="export") for ident in ids]
    copy = [store.text(data, k, 10000) for k in ("title", "body", "tags")]
    if review or any(copy) or data.get("review"):
        plan = store.text(data, "plan", 150)
        if not plan or not market:
            raise ws.RequestError(409, "请先确认方案名称、目标市场及交付文案")
        versions = [[a["id"], a["digest"], a["details"].get("review_id")] for a in assets]
        digest = hashlib.sha256(dumps([market, language, plan, versions, copy]).encode()).hexdigest()
        if not review and not db.execute(
            "SELECT 1 FROM content_delivery_reviews WHERE id=? AND owner=? AND actor=? AND digest=?",
            (store.text(data, "review", 64), owner, user["id"], digest),
        ).fetchone():
            raise ws.RequestError(409, "方案、文案或素材版本未通过当前审核，请重新核对后下载")
    if review:
        checks = data.get("checks")
        if not isinstance(checks, dict) or not all(checks.get(k) is True for k in ("copy", "order")):
            raise ValueError("请核对标题、正文、标签中的价格规格及交付顺序")
    # Even a media-only export may carry on-image text or timed captions.
    fields = [("所选 SKU", " ".join(a["sku"] for a in assets)),
              *zip(("标题", "正文", "标签"), copy)]
    for page_no, a in enumerate(assets, 1):
        for cue in a["details"].get("timeline", []):
            fields.append((f"第 {page_no} 项 {cue['start']} 秒字幕", cue["text"]))
        for label in a["details"].get("labels", []):
            x, y = label["box"][:2]
            fields.append((f"第 {page_no} 页排字（左 {x}，上 {y}）", label["text"]))
    quality.consistent(fields)
    if review:
        token = db.execute(
            """INSERT INTO content_delivery_reviews VALUES(?,?,?,?,?,?)
               ON CONFLICT(owner,actor,digest) DO UPDATE SET reviewed=excluded.reviewed RETURNING id""",
            (uid(), owner, user["id"], digest, dumps({"copy": True, "order": True}), ws.now()),
        ).fetchone()[0]
        return {"review": token}
    return assets, copy


def archive(db, user, data):
    assets, copy = delivery(db, user, data)
    buf = io.BytesIO()
    manifest = []
    with zipfile.ZipFile(buf, "w") as z:
        for i, a in enumerate(assets, 1):
            raw = store.content(db, a)
            if buf.tell() + len(raw) > 100 * 1024 * 1024:
                raise ValueError("整包最多 100 MiB，请分批下载")
            path = f"{i:02d}.{EXT[a['mime']]}"
            z.writestr(path, raw)
            manifest.append(
                {
                    "file": path,
                    "sha256": a["digest"],
                    "market": a["market"],
                    "sku": a["sku"],
                    **{
                        k: a["details"][k]
                        for k in ("platform", "product", "scene", "width", "height", "seconds", "fps", "ai",
                                  "date", "days", "language", "illustration", "audio")
                        if k in a["details"]
                    },
                }
            )
            if cues := a["details"].get("timeline"):
                track = f"{i:02d}.srt"
                subtitles = video_edits.captions(cues, a["details"]["seconds"]).encode("utf-8")
                z.writestr(track, subtitles)
                manifest[-1].update(subtitles=track, subtitles_sha256=hashlib.sha256(subtitles).hexdigest())
            if a["details"].get("kind") == "motion":
                parent = store.authorize(db, ws.workspace(user), a["parents"][0], purpose="export")
                still = f"{i:02d}-still.{EXT[parent['mime']]}"
                picture = store.content(db, parent)
                if buf.tell() + len(picture) > 100 * 1024 * 1024:
                    raise ValueError("整包最多 100 MiB，请分批下载")
                z.writestr(still, picture)
                manifest[-1]["paired_still"] = still
                manifest[-1]["still_sha256"] = parent["digest"]
            db.execute("UPDATE content_assets SET exported=COALESCE(exported,?) WHERE id=?", (ws.now(), a["id"]))
        z.writestr("manifest.json", dumps(manifest))
        z.writestr("copy.txt", "\n\n".join(copy))
    return buf.getvalue()


def page(db, user, params):
    row = db.execute(
        "SELECT pages FROM content_imports WHERE id=? AND owner=? AND actor=? AND expires>?",
        (ws.ident(params.get("id")), ws.workspace(user), user["id"], ws.now()),
    ).fetchone()
    if not row:
        raise LookupError("链接预览已过期，请重新导入")
    info = json.loads(row[0])
    index = int(params.get("index", "-1"))
    if not 0 <= index < len(info["pages"]) or not info["pages"][index]:
        raise ValueError("原图缺失，请手动补图")
    db.commit()
    try:
        result = cm.image(network.download_media(info["pages"][index], timeout=15, limit=cm.IMAGE_LIMIT))
    except (OSError, ValueError):
        raise ValueError("该页暂不可读，请重试或本地补图") from None
    ws.check_actor(db, user)
    return result, {"origin": info["origin"], "page": index + 1}


def read(db, user, path, params):
    owner = ws.workspace(user)
    if not path:
        return inventory(db, user)
    if path == "draft":
        row = db.execute(
            "SELECT * FROM content_drafts WHERE owner=? AND id=?", (owner, ws.ident(params.get("id")))
        ).fetchone()
        if not row:
            raise LookupError("草稿不存在")
        data = json.loads(row["data"])
        if data.get("source"):
            ws.check_source(db, user, data["source"])
        if row["actor"] != user["id"]:
            hide_private_links(data)
        return {**dict(row), "data": data}
    if path == "match":
        matches = db.execute(
            "SELECT id FROM content_assets WHERE owner=? AND digest=?",
            (owner, ws.ident(params.get("digest"))),
        )
        found = []
        for r in matches:
            try:
                found.append(store.authorize(db, owner, r[0])["id"])
            except (LookupError, ValueError, ws.RequestError):
                continue
        return {"ids": found}
    raise LookupError("未知内容操作")


def write(db, user, path, data):
    owner = ws.workspace(user)
    if path == "imports":
        cfg = platforms.require("share")
        if (
            data.get("confirm") is not True
            or data.get("fingerprint") != hashlib.sha256(dumps(cfg).encode()).hexdigest()
        ):
            raise ws.RequestError(409, "解析平台已变化，请重新确认")
        db.commit()
        info = cm.resolve(ws.ident(data.get("url"), 3000))
        db.execute("BEGIN IMMEDIATE")
        ws.check_actor(db, user)
        token = uid()
        db.execute("DELETE FROM content_imports WHERE expires<=?", (ws.now(),))
        db.execute(
            "INSERT INTO content_imports VALUES(?,?,?,?,?)",
            (token, owner, user["id"], dumps(info), ws.now() + 1800),
        )
        return {**info, "id": token, "pages": [bool(i) for i in info["pages"]]}
    if path == "frames":
        if data.get("confirmed") is not True:
            raise ValueError("请核实视频关键帧的权利范围")
        work = ws.ident(data.get("work"))
        target = works.row_for(db, owner, work)
        if (
            target["stage"] not in ("board", "complete")
            or target["mode"] != "live"
            or target["revision"] != data.get("revision")
        ):
            raise ws.RequestError(409, "请选择最新的正式分镜")
        indexes = data.get("indexes")
        shots = json.loads(target["data"])["shots"]
        if (
            not isinstance(indexes, list)
            or not 1 <= len(indexes) <= 20
            or any(type(i) != int or not 0 <= i < len(shots) for i in indexes)
        ):
            raise ValueError("请选择 1–20 个已核验镜头")
        source = store.text(data, "source", 160)
        if source:
            ws.check_source(db, user, source)
        db.commit()
        frames = [cm.image(works.blob(work, "board-" + str(i))) for i in indexes]
        db.execute("BEGIN IMMEDIATE")
        if works.row_for(db, owner, work)["revision"] != target["revision"]:
            raise ws.RequestError(409, "分镜已更新，请重新选择")
        if source:
            ws.check_source(db, user, source)
        ids = []
        for i, frame in zip(indexes, frames):
            info = {
                "kind": "board",
                "work": work,
                "revision": target["revision"],
                "index": i,
                "ai": True,
                "origin": "复刻分镜 " + str(i + 1),
                "source": source,
                "platform": store.text(data, "platform", 48),
                "product": store.text(data, "product", 160),
            }
            name = target["title"][:135] + " · 第 " + str(i + 1) + " 镜"
            ids.append(
                store.save_asset(db, user, {**data, "name": name}, frame, details=info, reviewed=True)["id"]
            )
        return {"ids": ids}
    if path == "assets":
        if data.get("confirmed") is not True:
            raise ValueError("请确认使用权限")
        parents = data.get("parents", [])
        if (
            not isinstance(parents, list)
            or len(parents) > 20
            or not all(isinstance(p, str) for p in parents)
        ):
            raise ValueError("原始素材引用有误")
        db.commit()
        if data.get("import"):
            picture, details = page(db, user, {"id": data["import"], "index": data.get("index", -1)})
        else:
            raw = base64.b64decode(ws.ident(data.get("bytes"), 14 * 1024 * 1024), validate=True)
            picture = cm.image(raw) if parents else cm.upload(raw)
            details = {"origin": store.text(data, "origin", 250, "本地上传")}
        db.execute("BEGIN IMMEDIATE")
        details.update(
            kind="edit" if parents else "upload",
            product=store.text(data, "product", 160),
            platform=store.text(data, "platform", 48),
            source=store.text(data, "source", 160),
        )
        if parents:
            base = store.authorize(db, owner, parents[0], purpose="use")
            if ((base["sku"] and base["sku"] != store.text(data, "sku", 80)) or
                    any(base["details"].get(k) and base["details"][k] != details[k] for k in ("product","source"))):
                raise ValueError("编辑版须沿用原商品、SKU 和研究来源")
            # Editing preserves the research window. Private script links stay with their author.
            research = store.research_fields(base["details"])
            if base["actor"] != user["id"]:
                hide_private_links(research)
            details.update(research)
            labels = data.get("labels", [])
            if not isinstance(labels, list) or len(labels) > 100:
                raise ValueError("单图最多保留 100 段排字")
            details["labels"] = []
            for label in labels:
                box = label.get("box") if isinstance(label, dict) else None
                if (not isinstance(box, list) or len(box) != 4 or any(type(i) is not int for i in box)
                        or min(box[:2]) < 0 or min(box[2:]) < 1 or box[0]+box[2] > picture[2]["width"]
                        or box[1]+box[3] > picture[2]["height"]):
                    raise ValueError("排字位置超出图片范围")
                details["labels"].append({"text":ws.ident(label.get("text"),150), "box":box})
            quality.consistent([("商品 SKU", base["sku"]),
                                *((f"第 {i} 段排字", label["text"]) for i,label in enumerate(details["labels"], 1))])
        if details["source"]:
            ws.check_source(db, user, details["source"])
        return store.save_asset(
            db, user, data, picture, details=details, parents=parents, reviewed=not parents and picture[1] != "video/mp4"
        )
    if path == "drafts":
        return store.save_draft(db, user, data)
    if path == "delete-draft":
        read(db, user, "draft", {"id": data.get("id")})
        db.execute(
            "DELETE FROM content_drafts WHERE owner=? AND id=? AND revision=?",
            (owner, ws.ident(data.get("id")), data.get("revision")),
        )
        if not db.execute("SELECT changes()").fetchone()[0]:
            raise ws.RequestError(409, "草稿已更新，请刷新")
        return {"ok": True}
    if path == "review-delivery":
        return delivery(db, user, data, review=True)
    if path == "review":
        ident = ws.ident(data.get("id"))
        action = data.get("action")
        a = store.lookup(db, owner, ident)
        if action in ("delete", "revoke"):
            if user["id"] not in (owner, a["actor"]):
                raise ws.RequestError(403, "仅上传者或所有者可以移除素材")
            if action == "delete":
                db.execute("DELETE FROM content_assets WHERE id=?", (ident,))
                store.cleanup(db, owner)
            else:
                db.execute("UPDATE content_assets SET rights='revoked' WHERE id=?", (ident,))
        elif action in ("approved", "adopted", "rejected"):
            store.authorize(db, owner, ident, purpose="export" if action == "adopted" else "view")
            required = ["product", "brand", "rights"]
            if a["mime"] == "video/mp4":
                required.append("motion")
            checks = data.get("checks", {})
            if not isinstance(checks, dict):
                raise ValueError("质检记录无效")
            result = {k: checks.get(k) is True for k in required}
            if action != "rejected" and (data.get("checked") is not True or not all(result.values())):
                raise ValueError("请逐项核验商品、品牌、使用范围和视频画面")
            reason = data.get("reason", "other") if action == "rejected" else None
            if action == "rejected" and reason not in ("mismatch", "unverified", "other"):
                raise ValueError("请选择退回原因")
            review_id, reviewed = uid(), ws.now()
            note = privacy.scrub(store.text(data, "note", 500))
            db.execute(
                """INSERT INTO content_reviews(id,asset,owner,actor,reviewed,action,reason,checks,note,digest)
                   VALUES(?,?,?,?,?,?,?,?,?,?)""",
                (review_id, ident, owner, user["id"], reviewed, action, reason, dumps(result), note, a["digest"]),
            )
            db.execute(
                """UPDATE content_assets SET state=?,details=json_set(details,'$.reviewer',?,'$.reviewed_at',?,
                   '$.note',?,'$.checks',json(?),'$.review_id',?)
                WHERE id=?""",
                (action, user["id"], reviewed, note, dumps(result), review_id, ident),
            )
        else:
            raise ValueError("未知审核状态")
        return {"ok": True}
    if path == "quotes":
        return jobs.quote(db, user, data)
    if path == "jobs":
        return jobs.submit(db, user, data)
    if path == "control":
        return jobs.alter(db, user, data)
    raise LookupError("未知内容操作")


def handle(handler, db, user, path, params, raw, connect):
    ws.signed_in(user)
    path = path[len(ROOT) :].strip("/")
    post = handler.command == "POST"
    db.commit()
    db.execute("BEGIN IMMEDIATE" if post or params.get("download") else "BEGIN")
    ws.check_actor(db, user)
    with model_spend.scope(connect, ws.workspace(user)):
        if not post and path == "page":
            (blob, mime, _), _ = page(db, user, params)
            return routes.media(handler, blob, mime)
        if not post and path == "file":
            download = params.get("download")
            a = store.authorize(
                db, ws.workspace(user), params.get("id"), purpose="export" if download else "view"
            )
            if download:
                db.execute("UPDATE content_assets SET exported=COALESCE(exported,?) WHERE id=?", (ws.now(), a["id"]))
            blob = store.content(db, a)
            db.commit()
            return routes.media(
                handler, blob, a["mime"], "tikflowso." + EXT[a["mime"]] if download else None
            )
        if post and path == "export":
            body = archive(db, user, raw)
            db.commit()
            return routes.media(handler, body, "application/zip", "tikflowso-content.zip")
        result = write(db, user, path, raw) if post else read(db, user, path, params)
    db.commit()
    return handler.reply(200, result)
