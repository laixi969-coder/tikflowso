"""Independently publish the product bundle or the operations container."""
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import tempfile
import time
from urllib.error import URLError
from urllib.request import urlopen
from urllib.parse import urlsplit


def build_product_bundle(directory, source):
    with tempfile.TemporaryDirectory(dir=directory) as tmp:
        tree = Path(tmp) / "bundle"
        shutil.copytree(source, tree)
        if not all((tree / name).is_file() for name in ("index.html", "app.js")):
            raise ValueError("产品包缺少入口")
        for script in tree.glob("*.js"):
            imports = re.findall(r"""(?:from\s*|import\s*\(?)['"](\./[^'"]+\.js)['"]""", script.read_text())
            for dep in imports:
                if not (script.parent / dep).is_file():
                    raise ValueError("产品模块缺失 " + dep)
        digest = hashlib.sha256()
        for file in sorted(tree.rglob("*")):
            if file.is_file():
                digest.update(file.relative_to(tree).as_posix().encode() + b"\0" + hashlib.sha256(file.read_bytes()).digest())
        version = digest.hexdigest()
        if not (directory / version).exists():
            (tree / "release.json").write_text(json.dumps({"version": version}))
            tree.rename(directory / version)
        return version


def publish_state(path, state):
    pending = path.with_suffix(".tmp")
    pending.write_text(json.dumps(state))
    pending.replace(path)


def product(home, root, rollback=False, *, port=None):
    directory = home / "product"
    directory.mkdir(exist_ok=True)
    manifest = directory / "active.json"
    saved = json.loads(manifest.read_text()) if manifest.is_file() else {}
    target = saved.get("previous") if rollback else build_product_bundle(directory, root / "web")
    if not target or not (directory / target / "release.json").is_file():
        raise ValueError("目标产品版本不可用")
    old = saved.get("current")
    if target != old:
        publish_state(manifest, {"current": target, "previous": old})
    if port:
        try:
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline:
                try:
                    with urlopen(f"http://127.0.0.1:{port}/release.json", timeout=2) as response:
                        if json.load(response).get("version") == target:
                            break
                except (URLError, OSError, ValueError):
                    pass
                time.sleep(.25)
            else:
                raise ValueError("产品服务尚未读取目标版本，已恢复原版本")
        except BaseException:
            publish_state(manifest, saved)
            raise
    return target


def config(home, args, product_port):
    path=home/"operations.json"
    saved=json.loads(path.read_text()) if path.is_file() else {}
    port=args.admin_port if args.admin_port is not None else saved.get("port",product_port+1 if product_port<65535 else 8766)
    if not 0<port<=65535 or port==product_port: raise ValueError("后台须使用独立端口")
    url=(args.admin_url or saved.get("url") or f"http://127.0.0.1:{port}").rstrip("/")
    parsed=urlsplit(url)
    if (not parsed.hostname or parsed.path or parsed.query or parsed.fragment or parsed.username is not None or
        parsed.password is not None or any(c.isspace() for c in url) or
        not (parsed.scheme=="https" or parsed.scheme=="http" and parsed.hostname in ("127.0.0.1","localhost","::1"))):
        raise ValueError("后台地址须为 HTTPS 或本机 HTTP origin")
    if args.public_url and url==args.public_url.rstrip("/"):
        raise ValueError("产品和后台须使用独立 origin")
    key=home/"ops-credential"
    if not key.exists():
        with os.fdopen(os.open(key,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600),"w") as out:
            out.write(secrets.token_urlsafe(48)+"\n")
    return {"port":port,"url":url},str(key)


def operations(home, root, project, env, cfg, docker, rollback=False):
    current=project+"-ops:current"
    previous=project+"-ops:previous"
    candidate=project+"-ops:candidate"
    env={**env,"TF_OPS_IMAGE":candidate,"TF_OPS_PORT":str(cfg["port"]),"TF_OPS_URL":cfg["url"]}
    def compose(*args,capture=False):
        return docker("compose","--env-file","/dev/null","-p",project,"-f",str(root/"compose.ops.yaml"),*args,env=env,capture=capture)
    cid=compose("ps","-aq","operations",capture=True).strip()
    old=docker("inspect","--format","{{.Image}}",cid,capture=True).strip() if cid else None
    if rollback: docker("tag",previous,candidate)
    else: compose("build","operations")
    docker("run","--rm","--network","none","--read-only",candidate,"python","-c",
           "from backoffice.service import SHARED,ROOT; assert (ROOT/'web/index.html').is_file() and all((ROOT.parent/'web'/p).is_file() for p in SHARED)")
    docker("tag",candidate,current)
    env["TF_OPS_IMAGE"]=current
    start=("up","-d","--no-deps","--no-build","--force-recreate","--wait","--wait-timeout","45","operations")
    try:
        compose(*start)
    except BaseException:
        if old:
            docker("tag",old,current)
            file=home/"operations.json"
            if file.exists():
                last=json.loads(file.read_text())
                env.update(TF_OPS_PORT=str(last["port"]),TF_OPS_URL=last["url"])
            compose(*start)
        raise
    if old and old!=docker("image","inspect","--format","{{.Id}}",current,capture=True).strip():
        docker("tag",old,previous)
    pending=home/"operations.json.tmp"
    pending.write_text(json.dumps(cfg))
    pending.replace(home/"operations.json")
    print("运营后台",cfg["url"])
