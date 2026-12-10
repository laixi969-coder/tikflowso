"""Exercise independent releases on a disposable Compose installation."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import time
from urllib.error import HTTPError

from deployment_acceptance import clean, client, command, container, free_port, project
from load_acceptance import fetch, ROOT


def exercise(home, core_image=None):
    if not (home/"operations.json").is_file():
        args=["--core-image",core_image] if core_image else []
        product_port, ops_port = free_port(), free_port()
        while ops_port == product_port:
            ops_port = free_port()
        command(home,"up","--port",product_port,"--admin-port",ops_port,*args)
    product="http://127.0.0.1:"+ (home/"port").read_text().strip()
    ops=json.loads((home/"operations.json").read_text())["url"]
    staff,customer=client(),client()
    account={"email":"operator@fixture.invalid","password":"preview-fixture-only"}
    fetch(staff,product,"/api/register",account)
    fetch(staff,ops,"/api/login",account)
    enrollment=fetch(staff,ops,"/api/admin/claim",{"code":(home/"data/tikflowso.admin-setup.txt").read_text().strip()})["enrollment"]
    try: fetch(staff,ops,"/api/admin/settings")
    except HTTPError as exc: assert exc.code==401
    else: raise AssertionError("Admin enrollment should require a fresh MFA login")
    fetch(staff,ops,"/api/login",{**account,"factor":enrollment["recovery_codes"][0]})
    fetch(customer,product,"/api/register",{"email":"user@fixture.invalid","password":"customer-fixture-only"})
    assert fetch(customer,product,"/api/me")["email"]=="user@fixture.invalid"
    for target,path,code in ((product,"/api/admin/settings",404),(product,"/internal/v1/ready",404),
                             (product,"/admin.js",404),(ops,"/api/admin/settings",401)):
        try:fetch(customer,target,path)
        except HTTPError as exc:assert exc.code==code
        else:raise AssertionError("Cross-surface route accepted")
    profit=fetch(staff,ops,"/api/admin/profit")
    assert profit["total"]==1 and profit["customers"][0]["outcome"]=="idle"
    immutable=container(home)
    def cid():
        return subprocess.check_output(["docker","ps","-q","--filter","label=com.docker.compose.project="+project(home),
            "--filter","label=com.docker.compose.service=operations"],text=True).strip()
    def body(c,base,path):return hashlib.sha256(fetch(c,base,path,raw=True)).hexdigest()
    before_product=body(customer,product,"/styles.css")
    before_ops=body(staff,ops,"/operations.css")
    with tempfile.TemporaryDirectory() as tmp:
        source=Path(tmp)
        for file in ROOT.glob("*.py"): shutil.copyfile(file,source/file.name)
        for name in ("compose.ops.yaml","compose.yaml",".dockerignore"):shutil.copyfile(ROOT/name,source/name)
        for name in ("web","backoffice"):shutil.copytree(ROOT/name,source/name,ignore=shutil.ignore_patterns("__pycache__"))
        for file in (source/"web/styles.css",source/"backoffice/web/operations.css"):
            with file.open("a") as f:f.write("\n/* isolated release probe */\n")
        stop=threading.Event()
        def reads():
            count=0
            while not stop.is_set():
                assert fetch(customer,product,"/api/me")["email"]=="user@fixture.invalid"
                assert fetch(customer,product,"/api/overview")["metrics"]
                count+=1
                stop.wait(.2)
            return count
        with ThreadPoolExecutor() as pool:
            check=pool.submit(reads)
            try:
                task=fetch(customer,product,"/api/exports",{"params":{"kind":"products","source":"demo"},"request_key":"split-proof"})
                command(home,"admin-release",source=source)
                assert body(staff,ops,"/operations.css")!=before_ops
                assert body(customer,product,"/styles.css")==before_product
                assert fetch(staff,ops,"/api/admin/profit")["customers"]==profit["customers"]
                command(home,"admin-rollback")
                assert body(staff,ops,"/operations.css")==before_ops
                assert container(home)==immutable
                admin_id=cid()
                command(home,"product-release",source=source)
                assert body(customer,product,"/styles.css")!=before_product
                command(home,"product-rollback")
                assert body(customer,product,"/styles.css")==before_product
                assert cid()==admin_id and container(home)==immutable
                entries=fetch(customer,product,"/api/exports")["items"]
                assert any(r["job"]==task["job"] and r["state"]=="ready" for r in entries)
            finally:stop.set()
            print("PASS independent upgrades and rollbacks, retained sessions, completed export, uninterrupted reads:",check.result())


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--core-image")
    args=parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="tf-independent-") as temp:
        home=Path(temp).resolve()
        try:exercise(home,args.core_image)
        finally:clean(home)
