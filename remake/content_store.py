"""Workspace-scoped immutable media, permissions, editable drafts and the production queue."""

from datetime import date, datetime, timezone
import hashlib
import json

import workspace as ws
from .store import uid, dumps

SCHEMA = """
CREATE TABLE IF NOT EXISTS content_blobs(
 owner INTEGER NOT NULL, digest TEXT NOT NULL, body BLOB NOT NULL,
 PRIMARY KEY(owner,digest));
CREATE TABLE IF NOT EXISTS content_assets(
 id TEXT PRIMARY KEY, owner INTEGER NOT NULL, actor INTEGER NOT NULL, digest TEXT NOT NULL,
 mime TEXT NOT NULL, name TEXT NOT NULL, market TEXT NOT NULL, sku TEXT NOT NULL,
 rights TEXT NOT NULL, expires TEXT NOT NULL, state TEXT NOT NULL, details TEXT NOT NULL,
 parents TEXT NOT NULL, created INTEGER NOT NULL, exported INTEGER,
 FOREIGN KEY(owner,digest) REFERENCES content_blobs(owner,digest));
CREATE INDEX IF NOT EXISTS content_inventory ON content_assets(owner,created);
CREATE TABLE IF NOT EXISTS content_reviews(
 id TEXT PRIMARY KEY, asset TEXT NOT NULL REFERENCES content_assets(id) ON DELETE CASCADE,
 owner INTEGER NOT NULL, actor INTEGER NOT NULL, reviewed INTEGER NOT NULL,
 action TEXT NOT NULL CHECK(action IN ('approved','adopted','rejected')),
 reason TEXT, checks TEXT NOT NULL, note TEXT NOT NULL, digest TEXT NOT NULL,
 CHECK((action='rejected' AND reason IS NOT NULL AND reason IN ('mismatch','unverified','other'))
    OR (action!='rejected' AND reason IS NULL)));
CREATE INDEX IF NOT EXISTS content_asset_reviews ON content_reviews(asset,reviewed);
CREATE INDEX IF NOT EXISTS content_review_period ON content_reviews(reviewed,owner);
CREATE TABLE IF NOT EXISTS content_drafts(
 id TEXT PRIMARY KEY, owner INTEGER NOT NULL, actor INTEGER NOT NULL, revision INTEGER NOT NULL,
 title TEXT NOT NULL, data TEXT NOT NULL, updated INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS content_imports(
 id TEXT PRIMARY KEY, owner INTEGER NOT NULL, actor INTEGER NOT NULL, pages TEXT NOT NULL, expires INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS content_quotes(
 id TEXT PRIMARY KEY, owner INTEGER NOT NULL, actor INTEGER NOT NULL, plan TEXT NOT NULL,
 created INTEGER NOT NULL, confirmed INTEGER);
CREATE TABLE IF NOT EXISTS content_jobs(
 id TEXT PRIMARY KEY, owner INTEGER NOT NULL, actor INTEGER NOT NULL, quote TEXT NOT NULL,
 spec TEXT NOT NULL, state TEXT NOT NULL, period TEXT, handle TEXT, output TEXT,
 message TEXT, created INTEGER NOT NULL, attempt INTEGER);
CREATE INDEX IF NOT EXISTS content_queue ON content_jobs(state,created);
CREATE INDEX IF NOT EXISTS content_by_date ON content_jobs(created);
CREATE INDEX IF NOT EXISTS content_history ON content_jobs(owner,created);
CREATE TABLE IF NOT EXISTS content_delivery_reviews(
 id TEXT PRIMARY KEY, owner INTEGER NOT NULL, actor INTEGER NOT NULL,
 digest TEXT NOT NULL, checks TEXT NOT NULL, reviewed INTEGER NOT NULL,
 UNIQUE(owner,actor,digest));
"""


def init(db):
    db.executescript(SCHEMA)
    # No durable handle after a paid dispatch means that blindly retrying could double bill.
    db.execute(
        "UPDATE content_jobs SET state='queued' WHERE state='running' AND (period IS NULL OR handle IS NOT NULL)"
    )
    db.execute("""UPDATE content_jobs SET state='uncertain',message='服务重启，提交状态未知，请先核对供应商账单'
                  WHERE state='running'""")


def cleanup(db, owner):
    db.execute(
        """DELETE FROM content_blobs WHERE owner=? AND NOT EXISTS
        (SELECT 1 FROM content_assets WHERE owner=content_blobs.owner AND digest=content_blobs.digest)""",
        (owner,),
    )


def erase(db, actor):
    rows = db.execute(
        """SELECT owner,period,count(*) FROM content_jobs WHERE actor=? AND period IS NOT NULL
                         AND state IN ('queued','running','uncertain') GROUP BY owner,period""",
        (actor,),
    ).fetchall()
    for owner, period, n in rows:
        db.execute(
            "UPDATE usage SET amount=max(0,amount-?) WHERE uid=? AND period=? AND feature='generation'",
            (n, owner, period),
        )
    owners = {r[0] for r in db.execute("SELECT owner FROM content_assets WHERE actor=?", (actor,))}
    # Older backups may predate review history, and journal replay can run
    # before foreign-key enforcement is enabled on the restore connection.
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='content_reviews'").fetchone():
        db.execute("""DELETE FROM content_reviews WHERE owner=? OR actor=? OR asset IN
                      (SELECT id FROM content_assets WHERE actor=?)""", (actor, actor, actor))
    db.execute("""UPDATE content_assets SET details=json_remove(details,'$.reviewer','$.note',
                  '$.reviewed_at','$.checks','$.review_id') WHERE json_extract(details,'$.reviewer')=?""", (actor,))
    for table in ("content_assets", "content_jobs", "content_drafts", "content_quotes", "content_imports"):
        db.execute(f"DELETE FROM {table} WHERE owner=? OR actor=?", (actor, actor))
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='content_delivery_reviews'").fetchone():
        db.execute("DELETE FROM content_delivery_reviews WHERE owner=? OR actor=?", (actor, actor))
    for owner in owners | {actor}:
        cleanup(db, owner)


def text(data, field, limit=150, default=""):
    value = data.get(field, default)
    if not isinstance(value, str) or len(value) > limit:
        raise ValueError(f"{field} 格式无效或超长")
    return value.strip()


def research_fields(record):
    """Only pass references, never a private chat or decision text, to a production record."""
    fields = {}
    if record.get("date") or record.get("days") is not None:
        end = text(record, "date", 10)
        days = record.get("days")
        if (not end or date.fromisoformat(end).isoformat() != end or
                type(days) is not int or not 1 <= days <= 366):
            raise ValueError("请提供有效的研究截止日和 1–366 天的研究周期")
        fields.update(date=end, days=days)
    for key in ("decision_id", "script_chat", "script_revision"):
        n = record.get(key)
        if n is not None:
            if type(n) is not int or not 0 < n < 2**63:
                raise ValueError("研究记录或脚本版本无效")
            fields[key] = n
    for key in ("decision_version", "script_turn", "language"):
        if record.get(key) is not None and (value := text(record, key, 160)):
            fields[key] = value
    if "language" in fields and fields["language"] not in ("zh-CN", "en-US"):
        raise ValueError("请选择支持的制作语言")
    return fields


def today():
    return datetime.now(timezone.utc).date().isoformat()


def lookup(db, owner, ident):
    row = db.execute(
        "SELECT * FROM content_assets WHERE id=? AND owner=?", (ws.ident(ident), owner)
    ).fetchone()
    if not row:
        raise LookupError("素材不存在或已被移除")
    return {**dict(row), "details": json.loads(row["details"]), "parents": json.loads(row["parents"])}


def authorize(db, owner, ident, market=None, purpose="view", seen=None):
    seen = set() if seen is None else seen
    a = lookup(db, owner, ident)
    if ident in seen:
        return a
    if len(seen) >= 200:
        raise ValueError("素材引用过多，请拆分任务")
    seen.add(ident)
    if a["rights"] == "revoked" or (a["expires"] and a["expires"] < today()):
        raise ws.RequestError(403, "素材授权已撤销或已过期")
    if market and a["market"] != market:
        raise ws.RequestError(403, "目标市场与授权不符，请重新取得授权")
    if purpose != "view" and a["rights"] == "reference":
        raise ws.RequestError(403, "素材仅供研究参考")
    if purpose == "export" and a["rights"] != "export":
        raise ws.RequestError(403, "素材未授权对外交付")
    if purpose in ("export", "use") and a["state"] not in ("approved", "adopted"):
        raise ws.RequestError(409, "请先逐项核验并通过审核")
    if a["details"].get("source"):
        ws.check_source(db, ws.get_user(db, owner), a["details"]["source"])
    for parent in a["parents"]:
        authorize(db, owner, parent, a["market"], purpose, seen)
    return a


def content(db, a):
    return db.execute(
        "SELECT body FROM content_blobs WHERE owner=? AND digest=?", (a["owner"], a["digest"])
    ).fetchone()[0]


def save_asset(db, user, record, media, *, details=None, parents=(), reviewed=False):
    from .works import capacity

    owner = ws.workspace(user)
    ws.check_actor(db, user)
    if db.execute("SELECT count(*) FROM content_assets WHERE owner=?", (owner,)).fetchone()[0] >= 500:
        raise ValueError("素材库已达到 500 项，请先清理")
    raw, mime, meta = media
    digest = hashlib.sha256(raw).hexdigest()
    name = ws.ident(record.get("name"), 180)
    market = ws.ident(record.get("market"), 16)
    if market not in ws.analytics.MARKETS:
        raise ValueError("请选择有效市场")
    rights = record.get("rights")
    if rights not in ("reference", "generate", "export"):
        raise ValueError("请选择授权用途")
    expires = text(record, "expires", 10)
    if expires and (date.fromisoformat(expires).isoformat() != expires or expires < today()):
        raise ValueError("授权日期已失效")
    parents = list(dict.fromkeys(parents))
    details = dict(details or {})
    details.update(research_fields(record))
    for parent in parents:
        original = authorize(db, owner, parent, market, "use")
        if original["rights"] != "export":
            rights = "generate"
        if original["expires"]:
            expires = min(expires or original["expires"], original["expires"])
        if original["details"].get("ai"):
            details["ai"] = True
    inserted = db.execute(
        "INSERT OR IGNORE INTO content_blobs VALUES(?,?,?)", (owner, digest, raw)
    ).rowcount
    asset = uid()
    db.execute(
        """INSERT INTO content_assets VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,NULL)""",
        (
            asset,
            owner,
            user["id"],
            digest,
            mime,
            name,
            market,
            text(record, "sku", 80),
            rights,
            expires,
            "approved" if reviewed else "review",
            dumps({**(details or {}), **meta}),
            dumps(parents),
            ws.now(),
        ),
    )
    capacity(db, owner)
    return {"id": asset, "reused": not inserted, "digest": digest}


def save_draft(db, user, data):
    owner = ws.workspace(user)
    plan = data.get("data")
    if not isinstance(plan, dict) or len(dumps(plan).encode()) > 128 * 1024:
        raise ValueError("草稿无效或过大")
    research_fields(plan)
    title = ws.ident(data.get("title"), 150)
    if plan.get("source"):
        ws.check_source(db, user, ws.ident(plan["source"], 160))
    if data.get("id"):
        ident = ws.ident(data["id"])
        row = db.execute(
            """UPDATE content_drafts SET revision=revision+1,data=?,title=?,updated=?,actor=?
            WHERE owner=? AND id=? AND revision=? RETURNING revision""",
            (dumps(plan), title, ws.now(), user["id"], owner, ident, data.get("revision")),
        ).fetchone()
        if not row:
            raise ws.RequestError(409, "草稿已更新或不存在，请另存副本")
        version = row[0]
    else:
        if db.execute("SELECT count(*) FROM content_drafts WHERE owner=?", (owner,)).fetchone()[0] >= 150:
            raise ValueError("请先清理旧草稿")
        ident, version = uid(), 1
        db.execute(
            "INSERT INTO content_drafts VALUES(?,?,?,?,?,?,?)",
            (ident, owner, user["id"], version, title, dumps(plan), ws.now()),
        )
    return {"id": ident, "revision": version}
