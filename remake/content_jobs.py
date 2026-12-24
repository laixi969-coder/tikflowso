"""Immutable quotes, quota admission and restartable item-level creative jobs."""

import base64
from contextlib import closing
import hashlib
import json
import logging
import os
from pathlib import Path
import tempfile
from urllib.parse import urlsplit

import control_settings
import model_spend
import workspace as ws
from . import content_media as cm, media, models, platforms, quality, works
from .content_store import authorize, content, research_fields, save_asset, text
from .store import dumps, uid, using

ROUTES = {
    "still": ("wardrobe", "images/generations"),
    "motion": ("video", "contents/generations/tasks"),
    "analyse": ("vision", "chat/completions"),
}
LOCAL = ("sequence", "place")
ROLES = ("商品实物", "拍法", "人物", "服装", "背景", "品牌", "商品", "首帧")


def sizes():
    allowed = os.environ.get("TIKFLOWSO_MOTION_SIZES", "720p").split(",")
    return [s for s in ("480p", "720p", "1080p") if s in allowed]


def route(kind):
    if kind in LOCAL:
        return {"label": "本机合成", "reserve": 0}
    role, path = ROUTES[kind]
    cfg = platforms.require(role)
    if role == "wardrobe" and "gpt-image" in cfg["model"].lower():
        path = "images/edits"
    price = model_spend.managed_reservation(
        cfg, cfg["base"] + "/" + path, {"model": cfg["model"], "duration": 4}, role, preview=True
    )
    return {
        "key": hashlib.sha256(dumps(cfg).encode()).hexdigest(),
        "label": ("个人" if cfg["owner"] else "共享")
        + " · "
        + urlsplit(cfg["base"]).netloc
        + " · "
        + cfg["model"],
        "reserve": price,
    }


def spec_for(data):
    if not isinstance(data, dict):
        raise ValueError("任务参数有误")
    kind = ws.ident(data.get("kind"))
    if kind not in (*ROUTES, *LOCAL):
        raise ValueError("请选择处理步骤")
    refs = data.get("refs")
    if not isinstance(refs, list) or not 1 <= len(refs) <= ({"sequence": 20, "still": 6}.get(kind, 1)):
        raise ValueError("请核对素材数量")
    roles = data.get("roles", ["商品实物"] * len(refs))
    if not isinstance(roles, list) or len(roles) != len(refs) or not all(x in ROLES for x in roles):
        raise ValueError("请确认每张图的用途")
    spec = {
        **research_fields(data),
        "refs": [ws.ident(x) for x in refs],
        "roles": roles,
        "kind": kind,
        "sku": text(data, "sku", 80),
        "name": ws.ident(data.get("name"), 180),
        "market": ws.ident(data.get("market"), 16),
        "product": text(data, "product", 160),
        "platform": text(data, "platform", 48),
        "scene": text(data, "scene", 150),
        "prompt": text(data, "prompt", 2000),
        "source": text(data, "source", 160),
        "ratio": text(data, "ratio", 10, "3:4"),
        "resolution": text(data, "resolution", 8, "720p"),
    }
    if spec["ratio"] not in cm.RATIOS or spec["resolution"] not in ("480p", "720p", "1080p"):
        raise ValueError("不支持此画幅或档位")
    if kind == "still" and (not spec["sku"] or roles[0] != "商品实物" or not spec["prompt"]):
        raise ValueError("请指定 SKU、实物与创作要求")
    if kind in LOCAL:
        spec["ratio"] = "9:16"
        seconds = data.get("seconds", 3)
        if type(seconds) not in (int, float) or not 0.25 <= seconds <= 15:
            raise ValueError("每页时长应在 0.25 到 15 秒之间")
        spec["seconds"] = seconds
    if kind == "sequence" and "timeline" in data:
        cues = data["timeline"]  # Server has bound these to the author's saved revision.
        if len(cues) != len(refs):
            raise ValueError("每镜需要一项素材，请按脚本顺序选择")
        png = ws.ident(data.get("subtitle_png"), 700000)
        _, mime, info = cm.image(base64.b64decode(png, validate=True))
        if mime != "image/png" or (info["width"], info["height"]) != (720, 160 * len(cues)):
            raise ValueError("字幕画幅不符，请重新载入脚本")
        spec.update(timeline=cues, subtitle_png=png, illustration=data.get("illustration") is True)
        del spec["seconds"]
    if kind == "place":
        if data.get("confirmed") is not True:
            raise ValueError("请核验目标视频的再创作与交付权限")
        spec["confirmed"] = True
        spec.update(work=ws.ident(data.get("work")), revision=data.get("revision"), index=data.get("index"))
        if type(spec["index"]) != int or type(spec["revision"]) != int:
            raise ValueError("请选择目标镜头与版本")
    return spec


def inputs(db, user, spec):
    owner = ws.workspace(user)
    ws.check_actor(db, user)
    if spec["source"]:
        ws.check_source(db, user, spec["source"])
    assets = [authorize(db, owner, ident, spec["market"], "use") for ident in spec["refs"]]
    kind = spec["kind"]
    if kind not in LOCAL and any(not a["mime"].startswith("image/") for a in assets):
        raise ValueError("此步骤需要静图")
    # An old SKU may legitimately supply a composition or a background. Every
    # visible page of a local cut, by contrast, becomes part of its product claim.
    for a, role in zip(assets, spec["roles"]):
        if kind == "analyse" or (kind == "still" and role not in ("商品实物", "商品", "首帧")):
            continue
        for key, label in (("product", "商品 ID"), ("sku", "SKU"), ("source", "研究来源")):
            value = a["sku"] if key == "sku" else a["details"].get(key)
            if value and spec[key] and value != spec[key]:
                raise ValueError(f"素材「{a['name']}」的{label}与目标不符，请换图或分开制作")
            if value:
                spec[key] = value
    if kind in LOCAL and spec["product"] and not spec["sku"]:
        raise ValueError("请选择商品款色或临时 SKU，再合成短片")
    if cues := spec.get("timeline"):
        fields = [("SKU", spec["sku"])]
        positions = [64, 880]  # Leave space below for player controls.
        for i, (a, cue) in enumerate(zip(assets, cues), 1):
            length = cue["end"] - cue["start"]
            if a["mime"] == "video/mp4" and abs(a["details"]["seconds"] - length) > 1/48:
                raise ValueError(f"第 {i} 镜需 {length} 秒，当前片段为 {a['details']['seconds']} 秒，请更换或调整脚本")
            fields.append((f"第 {i} 镜字幕", cue["text"]))
            meta = a["details"]
            if meta.get("timeline"):
                raise ValueError(f"第 {i} 镜已有字幕，请选择原素材以免重复排字")
            for label in meta.get("labels", []):
                fields.append((f"第 {i} 页排字", label["text"]))
                # Project the editor's box through the same fit-and-pad as media.VERTICAL.
                scale = min(720 / meta["width"], 1280 / meta["height"])
                _, y, _, h = label["box"]
                top = (1280 - meta["height"] * scale) / 2 + y * scale
                positions = [pos for pos in positions if top >= pos+160 or top + h*scale <= pos]
        if not positions:
            raise ValueError("字幕会遮挡页内文字，请调整排字位置或选择原图")
        spec["subtitle_y"] = positions[0]
        quality.consistent(fields)
    if kind == "motion" and spec["resolution"] not in sizes():
        raise ValueError("该清晰度尚未开放")
    if kind == "motion" and not spec["sku"]:
        raise ValueError("微动需要选定商品款色")
    if kind == "place":
        row = works.row_for(db, owner, spec["work"])
        if row["mode"] == "demo":
            raise ValueError("本地分镜样片仅供预览，请使用正式作品")
        shots = json.loads(row["data"]).get("shots", [])
        if (
            row["revision"] != spec["revision"]
            or row["stage"] != "complete"
            or not -1 <= spec["index"] < len(shots)
        ):
            raise ws.RequestError(409, "目标时间轴已更新或尚未完成，请重新预览")
        if spec["index"] >= 0 and assets[0]["mime"] == "video/mp4":
            edges = media.timeline(s["seconds"] for s in shots)
            i = spec["index"]
            if assets[0]["details"]["seconds"] + 1 / 48 < (edges[i+1] - edges[i]) / 24:
                raise ValueError("片段短于目标镜头，请先调整时长或改为追加")
    return assets


def quote(db, user, data):
    rows = data.get("items")
    if not isinstance(rows, list) or not 1 <= len(rows) <= 40:
        raise ValueError("一次选择 1–40 个任务")
    plan = []
    for row in rows:
        spec = spec_for(row)
        assets = inputs(db, user, spec)
        spec["provider"] = route(spec["kind"])
        spec["materials"] = [a["name"] for a in assets]
        plan.append(spec)
    works.capacity(db, ws.workspace(user))
    count = sum(s["kind"] != "analyse" for s in plan)
    if (
        count
        + db.execute("SELECT count(*) FROM content_assets WHERE owner=?", (ws.workspace(user),)).fetchone()[
            0
        ]
        > 500
    ):
        raise ValueError("本次制作将超过素材库 500 项上限，请先清理旧素材")
    me = ws.me(db, user)
    remaining = me["limits"]["generation"] - me["usage"].get("generation", 0)
    ident = uid()
    db.execute("DELETE FROM content_quotes WHERE created<? AND confirmed IS NULL", (ws.now() - 900,))
    db.execute(
        "INSERT INTO content_quotes VALUES(?,?,?,?,?,NULL)",
        (ident, ws.workspace(user), user["id"], dumps(plan), ws.now()),
    )
    return {
        "id": ident,
        "items": [{k:v for k,v in item.items() if k != "subtitle_png"} for item in plan],
        "remaining": remaining,
        "quota": sum(s["kind"] in ROUTES for s in plan),
    }


def submit(db, user, data):
    owner = ws.workspace(user)
    ident = ws.ident(data.get("quote"))
    row = db.execute(
        "SELECT * FROM content_quotes WHERE id=? AND actor=? AND owner=?", (ident, user["id"], owner)
    ).fetchone()
    if not row or data.get("confirm") is not True:
        raise ws.RequestError(409, "请核对并确认报价")
    if row["confirmed"]:
        return {
            "jobs": [
                j[0]
                for j in db.execute("SELECT id FROM content_jobs WHERE quote=? ORDER BY rowid", (ident,))
            ]
        }
    if row["created"] < ws.now() - 900:
        raise ws.RequestError(409, "报价已过期，请重新确认")
    jobs = []
    for spec in json.loads(row["plan"]):
        inputs(db, user, spec)
        kind = spec["kind"]
        if route(kind) != spec["provider"]:
            raise ws.RequestError(409, "报价或模型路由已更改，请重新确认")
        job = uid()
        period = ws.consume(db, user, "generation") if kind in ROUTES else None
        if period:
            db.execute("INSERT INTO cost_outputs(id,kind,owner) VALUES(?,?,?)", (job, "creative", owner))
        db.execute(
            """INSERT INTO content_jobs(id,owner,actor,quote,spec,state,period,created)
                      VALUES(?,?,?,?,?,'queued',?,?)""",
            (job, owner, user["id"], ident, dumps(spec), period, ws.now()),
        )
        jobs.append(job)
    db.execute("UPDATE content_quotes SET confirmed=? WHERE id=?", (ws.now(), ident))
    return {"jobs": jobs}


def release(db, row, state, message):
    if row["period"]:
        db.execute(
            "UPDATE usage SET amount=max(0,amount-1) WHERE uid=? AND period=? AND feature='generation'",
            (row["owner"], row["period"]),
        )
    db.execute("UPDATE content_jobs SET state=?,message=? WHERE id=?", (state, message, row["id"]))


def alter(db, user, data):
    row = db.execute(
        "SELECT * FROM content_jobs WHERE id=? AND actor=? AND owner=?",
        (ws.ident(data.get("id")), user["id"], ws.workspace(user)),
    ).fetchone()
    if not row:
        raise LookupError("找不到任务")
    if data.get("action") == "cancel" and row["state"] == "queued" and not row["handle"]:
        release(db, row, "cancelled", "未发起生成，已取消")
    elif data.get("action") == "retry" and row["state"] == "failed" and row["handle"]:
        spec = json.loads(row["spec"])
        inputs(db, user, spec)
        if route(spec["kind"]) != spec["provider"]:
            raise ws.RequestError(409, "原平台已变更，请先恢复原路由")
        period = ws.consume(db, user, "generation")
        db.execute(
            "UPDATE content_jobs SET state='queued',period=?,message=NULL WHERE id=?", (period, row["id"])
        )
    elif data.get("action") == "settle" and row["state"] == "uncertain":
        release(db, row, "failed", "已人工核对，工作区额度已退回。外部费用单列")
    else:
        raise ws.RequestError(409, "任务状态已变化，请刷新")
    return {"ok": True}


def compute(db, user, row, spec, folder):
    assets = inputs(db, user, spec)
    kind = spec["kind"]
    if route(kind) != spec["provider"]:
        raise ws.RequestError(409, "平台或费用已变化，未发送素材，请重新报价")
    if kind in LOCAL:
        original = None
        if kind == "place":
            target = works.row_for(db, row["owner"], spec["work"])
            original = (works.blob(spec["work"], "final"), json.loads(target["data"])["shots"])
        return cm.assemble(folder, [(content(db, a), a["mime"]) for a in assets], spec, original)
    refs = [media.photo(folder, content(db, a), f"source-{i}") for i, a in enumerate(assets)]
    inputs(db, user, spec)
    if kind == "analyse":
        return cm.analyse(refs[0])
    if kind == "still":
        return cm.still(folder, refs, spec)

    def remember(handle):
        with db:
            db.execute(
                "UPDATE content_jobs SET handle=? WHERE id=? AND state='running'",
                (dumps(handle), row["id"]),
            )

    return cm.motion(folder, refs[0], spec, json.loads(row["handle"]) if row["handle"] else None, remember)


def run_one(connect):
    with using(connect), closing(connect()) as db, db:
        if not db.execute("SELECT 1 FROM content_jobs WHERE state='queued' LIMIT 1").fetchone():
            return False
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("""UPDATE content_jobs SET state='running' WHERE id=(
            SELECT id FROM content_jobs WHERE state='queued' ORDER BY created,rowid LIMIT 1) RETURNING *""").fetchone()
        if not row:
            return False
        spec = json.loads(row["spec"])
        attempt = model_spend.begin_attempt(db, row["id"], spec["kind"])
        db.execute("UPDATE content_jobs SET attempt=? WHERE id=?", (attempt, row["id"]))
        db.commit()
        billing = {}
        try:
            user = ws.get_user(db, row["actor"])
            if not user or not user["email"] or ws.workspace(user) != row["owner"]:
                raise ValueError("发起人已离开工作区")
            with (
                platforms.scope(db, user["id"]),
                control_settings.pin(),
                model_spend.scope(connect, row["owner"], attempt) as billing,
            ):
                with tempfile.TemporaryDirectory() as temp:
                    result = compute(db, user, row, spec, Path(temp))
            db.execute("BEGIN IMMEDIATE")
            if not db.execute(
                "SELECT 1 FROM content_jobs WHERE id=? AND state='running'", (row["id"],)
            ).fetchone():
                model_spend.finish_attempt(db, attempt, success=False)
                return True
            inputs(db, user, spec)
            output = None
            message = ""
            if isinstance(result, str):
                message = result
            else:
                spec.pop("subtitle_png", None)
                record = {**spec, "rights": "export"}
                output = save_asset(
                    db,
                    user,
                    record,
                    result,
                    parents=spec["refs"],
                    details={**spec, "job": row["id"], "ai": spec["kind"] in ROUTES},
                )["id"]
            db.execute(
                "UPDATE content_jobs SET state='done',message=?,output=? WHERE id=?",
                (message, output, row["id"]),
            )
            model_spend.finish_attempt(db, attempt, success=True, delivered=True)
        except Exception as exc:
            db.rollback()
            if not isinstance(exc, (ValueError, ws.RequestError, OSError)):
                logging.exception("Content task %s failed", row["id"])
            db.execute("BEGIN IMMEDIATE")
            model_spend.finish_attempt(db, attempt, success=False)
            current = db.execute(
                "SELECT * FROM content_jobs WHERE id=? AND state='running'", (row["id"],)
            ).fetchone()
            if current:
                reason = (
                    str(exc)[:300]
                    if isinstance(exc, (ValueError, ws.RequestError))
                    else "媒体处理失败，请核对输入"
                )
                if isinstance(exc, models.RemoteFailed):
                    db.execute("UPDATE content_jobs SET handle=NULL WHERE id=?", (row["id"],))
                ambiguous = (
                    billing.get("sent")
                    and not current["handle"]
                    and (
                        isinstance(exc, OSError)
                        or isinstance(exc, ws.RequestError)
                        and exc.status == 502
                        and getattr(exc.__cause__, "code", 500) >= 500
                        or str(exc) == "视频服务没有返回有效任务编号"
                    )
                )
                if ambiguous:
                    db.execute(
                        "UPDATE content_jobs SET state='uncertain',message=? WHERE id=?",
                        ("未取得平台确认，请先核对供应商订单及费用", row["id"]),
                    )
                else:
                    release(db, current, "failed", reason)
        return True
