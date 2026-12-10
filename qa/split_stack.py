"""Start a disposable product/core and operations pair for HTTP and browser acceptance."""
import argparse
from contextlib import ExitStack, closing
import os
from pathlib import Path
import secrets
import signal
import socket
import subprocess
import sys
import tempfile


def main():
    p=argparse.ArgumentParser()
    p.add_argument("--db",required=True,type=Path)
    p.add_argument("--port",default="0")
    args=p.parse_args()
    base=Path(__file__).resolve().parents[1]
    with ExitStack() as stack:
        def stop(*_):
            raise SystemExit()
        signal.signal(signal.SIGTERM,stop)
        tmp=Path(stack.enter_context(tempfile.TemporaryDirectory()))
        key=tmp/"key"
        key.write_text(secrets.token_urlsafe(48))
        env={**os.environ,"TIKFLOWSO_OPS_TOKEN_FILE":str(key)}
        with closing(socket.socket()) as sock:
            sock.bind(("127.0.0.1",0))
            internal=sock.getsockname()[1]
        def launch(command):
            proc=subprocess.Popen([sys.executable,*command],cwd=base,env=env,stdout=subprocess.PIPE,text=True)
            stack.callback(proc.wait)
            stack.callback(proc.terminate)
            line=proc.stdout.readline()
            if not line: raise RuntimeError("测试服务启动失败")
            return proc,line.strip().split()[-1]
        core,product=launch(["server.py","--db",str(args.db),"--port",args.port,"--ops-port",str(internal)])
        ops,url=launch(["-m","backoffice.service","--port","0","--core",f"http://127.0.0.1:{internal}"])
        args.db.with_suffix(".ops-url").write_text(url)
        print("tikflowso  "+product,flush=True)
        core.wait()


if __name__=="__main__": main()
