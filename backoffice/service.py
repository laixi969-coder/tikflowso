"""Independent operations HTTP service. All business reads and writes use the private core v1 API."""
import argparse
from contextlib import closing
from http.client import HTTPConnection, HTTPException
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
import os
from pathlib import Path
import re
from threading import BoundedSemaphore
from urllib.parse import parse_qs, urlencode, urlsplit

from .profit_report import summarize

ROOT=Path(__file__).resolve().parent
SHARED={"styles.css","tools.css","locale.js","locale-extra.js","model-platforms.js","monitor-capacity.js","resource-center.js"}
GET={"me","admin/access","admin/dashboard","admin/customers","admin/profit","admin/platforms","admin/operations",
     "admin/monitor-capacity","admin/support","admin/weekly","admin/sample/en","admin/sample/zh","admin/sample/empty",
     "admin/sample/video","admin/settings","admin/jobs"}
POST={"login","logout","admin-handoff","admin/claim","admin/profit-entry","admin/profit-sync","admin/customer-followup",
      "admin/platforms","admin/retry","admin/monitor-capacity","admin/support","admin/provider","admin/prompt","admin/jobs",
      "admin/trials"}


class OperationsServer(ThreadingHTTPServer):
    def __init__(self,*args):
        self.workers=BoundedSemaphore(24)
        super().__init__(*args)

    def process_request(self,client,address):
        client.settimeout(20)
        if not self.workers.acquire(blocking=False):
            try:
                client.sendall(b"HTTP/1.0 503 Service Unavailable\r\nContent-Length: 0\r\n\r\n")
            finally:
                self.shutdown_request(client)
            return
        try:
            super().process_request(client,address)
        except BaseException:
            self.workers.release()
            raise

    def process_request_thread(self,client,address):
        try:
            super().process_request_thread(client,address)
        finally:
            self.workers.release()


class Handler(BaseHTTPRequestHandler):
    server_version="TikflowsoOperations"

    def log_request(self, code="-", size="-"):
        self.log_message("%s %s %s",self.command,urlsplit(self.path).path,code)

    def reply(self,status,data,mime="application/json; charset=utf-8",headers=()):
        if not isinstance(data,bytes):
            data=json.dumps(data,ensure_ascii=False,allow_nan=False).encode()
        self.send_response(status)
        self.send_header("Content-Type",mime)
        self.send_header("Content-Length",str(len(data)))
        self.send_header("Cache-Control","no-store")
        self.send_header("X-Content-Type-Options","nosniff")
        self.send_header("Referrer-Policy","no-referrer")
        self.send_header("X-Frame-Options","DENY")
        self.send_header("Content-Security-Policy","default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; media-src 'self' blob:; connect-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
        if self.server.origin.startswith("https://"):
            self.send_header("Strict-Transport-Security","max-age=31536000")
        for name,value in headers:
            self.send_header(name,value)
        self.end_headers()
        self.wfile.write(data)

    def handle_route(self):
        target=urlsplit(self.path)
        origin=self.server.origin
        host=self.headers.get("Host","")
        local=host in ("localhost:"+str(self.server.server_port),"127.0.0.1:"+str(self.server.server_port))
        if host!=urlsplit(origin).netloc and not local:
            return self.reply(403,{"error":"未知运营后台域名"})
        path=target.path
        if path=="/health" and self.command=="GET":
            return self.forward("ready","","GET",None)
        if not path.startswith("/api/"):
            if self.command!="GET":
                return self.reply(405,{"error":"请求方法无效"})
            name=path[1:] or "index.html"
            if not re.fullmatch(r"[A-Za-z0-9_.-]+",name):
                return self.reply(404,{"error":"页面不存在"})
            file=(ROOT.parent/"web" if name in SHARED else ROOT/"web")/name
            if not file.is_file():
                return self.reply(404,{"error":"页面不存在"})
            return self.reply(200,file.read_bytes(),mimetypes.guess_type(name)[0] or "application/octet-stream")
        action=path.removeprefix("/api/")
        if action not in (GET if self.command=="GET" else POST):
            return self.reply(404,{"error":"未知运营接口"})
        body=None
        if self.command=="POST":
            if self.headers.get("Origin") not in (None,origin if not local else "http://"+host):
                return self.reply(403,{"error":"请求来源不匹配"})
            if self.headers.get_content_type()!="application/json":
                return self.reply(415,{"error":"请求内容类型无效"})
            sizes=self.headers.get_all("Content-Length",[])
            if len(sizes)!=1 or self.headers.get("Transfer-Encoding") or not sizes[0].isdigit():
                return self.reply(400,{"error":"请求长度无效"})
            size=int(sizes[0])
            if size>256*1024:
                return self.reply(413,{"error":"请求过大"})
            body=self.rfile.read(size)
            if len(body)!=size:
                return self.reply(400,{"error":"请求不完整"})
        return self.forward(action,target.query,self.command,body)

    def forward(self,action,query,method,body):
        params={k:v[-1] for k,v in parse_qs(query).items()}
        summary=action=="admin/profit" and "owner" not in params
        if summary:
            action="admin/balance-facts"
            query=urlencode({"month":params["month"]}) if "month" in params else ""
        headers={"Host":"localhost","Authorization":self.server.credential,"Content-Type":"application/json"}
        cookie=SimpleCookie()
        cookie.load(self.headers.get("Cookie",""))
        name=self.server.cookie_name
        if name in cookie and re.fullmatch(r"[\w-]{20,128}",cookie[name].value):
            headers["Cookie"]="tikflowso_ops="+cookie[name].value
        with closing(HTTPConnection(*self.server.core,timeout=150)) as core:
            core.request(method,"/internal/v1/"+action+("?"+query if query else ""),body,headers)
            result=core.getresponse()
            out=[]
            cookie=SimpleCookie()
            cookie.load(result.getheader("Set-Cookie",""))
            if "tikflowso_ops" in cookie:
                fresh=cookie["tikflowso_ops"].value
                out.append(("Set-Cookie",name+"="+fresh+"; HttpOnly; SameSite=Strict; Path=/; Max-Age=2592000"+
                            ("; Secure" if self.server.origin.startswith("https://") else "")))
            for header in ("Retry-After","X-Request-ID"):
                if result.getheader(header):
                    out.append((header,result.getheader(header)))
            if summary and result.status==200:
                period=json.loads(result.readline())
                def rows():
                    for line in result:
                        row=json.loads(line)
                        if row.get("complete") is True:
                            return
                        yield row
                    raise ConnectionError("incomplete monthly balance stream")
                return self.reply(200,summarize(period,rows(),params),headers=out)
            return self.reply(result.status,result.read(),result.getheader("Content-Type","application/json"),out)

    def dispatch(self):
        try:
            self.handle_route()
        except (BrokenPipeError,ConnectionResetError):
            return
        except (OSError,HTTPException):
            self.reply(503,{"error":"核心服务暂不可用，请稍后重试"})
        except ValueError as exc:
            self.reply(400,{"error":str(exc)})
    do_GET=do_POST=dispatch


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host",default="127.0.0.1")
    parser.add_argument("--port",type=int,default=8766)
    parser.add_argument("--core",default=os.environ.get("TIKFLOWSO_OPS_CORE","http://127.0.0.1:8767"))
    parser.add_argument("--origin",default=os.environ.get("TIKFLOWSO_ADMIN_URL"))
    args=parser.parse_args()
    core=urlsplit(args.core)
    if core.scheme!="http" or not core.hostname or core.username or core.password or core.path or core.query or core.fragment:
        parser.error("核心地址须为私有 HTTP origin")
    token=Path(os.environ["TIKFLOWSO_OPS_TOKEN_FILE"]).read_text().strip()
    if not re.fullmatch(r"[a-zA-Z0-9_-]{32,128}",token):
        parser.error("内部服务凭据格式无效")
    with OperationsServer((args.host,args.port),Handler) as server:
        server.origin=args.origin or "http://127.0.0.1:"+str(server.server_port)
        server.cookie_name="__Host-tikflowso_ops" if server.origin.startswith("https://") else "tikflowso_ops"
        server.credential="Bearer "+token
        server.core=(core.hostname,core.port or 80)
        print("tikflowso operations "+server.origin,flush=True)
        server.serve_forever()


if __name__=="__main__": main()
