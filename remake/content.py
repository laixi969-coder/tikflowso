"""Authenticated content studio HTTP endpoints. No external requests on workspace load."""

import base64
import hashlib
import io
import json
import zipfile
from urllib.parse import urlsplit

import model_spend
import workspace as ws
from . import (
    content_jobs as jobs,
    content_media as cm,
    content_store as store,
    network,
    platforms,
    routes,
    works,
)
from .store import dumps, uid

ROOT = "/api/content-remakes"
EXT = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp", "video/mp4": "mp4"}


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
            assets.append(store.authorize(db, owner, row["id"]))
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


def archive(db, user, data):
    ids = data.get("ids")
    if not isinstance(ids, list) or not 1 <= len(ids) <= 40:
        raise ValueError("请选择 1 至 40 项")
    buf = io.BytesIO()
    manifest = []
    with zipfile.ZipFile(buf, "w") as z:
        for i, ident in enumerate(ids, 1):
            a = store.authorize(
                db, ws.workspace(user), ident, market=store.text(data, "market", 16), purpose="export"
            )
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
                        for k in ("platform", "product", "scene", "width", "height", "seconds", "fps", "ai")
                        if k in a["details"]
                    },
                }
            )
            if a["details"].get("kind") == "motion":
                parent = store.authorize(db, ws.workspace(user), a["parents"][0], purpose="export")
                still = f"{i:02d}-still.{EXT[parent['mime']]}"
                picture = store.content(db, parent)
                if buf.tell() + len(picture) > 100 * 1024 * 1024:
                    raise ValueError("整包最多 100 MiB，请分批下载")
                z.writestr(still, picture)
                manifest[-1]["paired_still"] = still
                manifest[-1]["still_sha256"] = parent["digest"]
            db.execute("UPDATE content_assets SET exported=COALESCE(exported,?) WHERE id=?", (ws.now(), ident))
        z.writestr("manifest.json", dumps(manifest))
        z.writestr("copy.txt", "\n\n".join(store.text(data, k, 10000) for k in ("title", "body", "tags")))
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
            picture = cm.image(raw)
            details = {"origin": store.text(data, "origin", 250, "本地上传")}
        db.execute("BEGIN IMMEDIATE")
        details.update(
            kind="edit" if parents else "upload",
            product=store.text(data, "product", 160),
            platform=store.text(data, "platform", 48),
            source=store.text(data, "source", 160),
        )
        if details["source"]:
            ws.check_source(db, user, details["source"])
        return store.save_asset(
            db, user, data, picture, details=details, parents=parents, reviewed=not parents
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
            if data.get("checked") is not True:
                raise ValueError("请先核验商品和使用范围")
            db.execute(
                """UPDATE content_assets SET state=?,details=json_set(details,'$.reviewer',?,'$.reviewed_at',?,'$.note',?)
                WHERE id=?""",
                (action, user["id"], ws.now(), store.text(data, "note", 500), ident),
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
