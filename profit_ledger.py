"""Workspace-level cash movements and direct delivery expenses. Values are micro-USD."""
from datetime import date, datetime, timezone
from decimal import Decimal
import re

from admin_dashboard import reporting_dates
from customer_operations import positive
from workspace import RequestError

COSTS = ("labor", "render", "storage", "vendor", "fees", "tax", "other")
MANUAL = ("receipt", "refund", "external_model", *COSTS)
MAX_USD = 1_000_000_000


def init(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS profit_entries(
            id INTEGER PRIMARY KEY, owner INTEGER NOT NULL, day TEXT NOT NULL, kind TEXT NOT NULL,
            source TEXT NOT NULL, reference TEXT NOT NULL, usd INTEGER, currency TEXT NOT NULL,
            native_amount INTEGER, awaiting INTEGER NOT NULL DEFAULT 0, actor INTEGER, voided_by INTEGER, fx_reference TEXT,
            UNIQUE(source, reference, owner, kind));
        CREATE INDEX IF NOT EXISTS profit_entries_period ON profit_entries(day,owner);
        CREATE INDEX IF NOT EXISTS profit_entries_owner ON profit_entries(owner,day);
        CREATE TABLE IF NOT EXISTS profit_revisions(owner INTEGER,month TEXT,version INTEGER NOT NULL,
            PRIMARY KEY(owner,month));
        CREATE TRIGGER IF NOT EXISTS profit_entry_added AFTER INSERT ON profit_entries BEGIN
            INSERT INTO profit_revisions VALUES(NEW.owner,substr(NEW.day,1,7),1)
            ON CONFLICT(owner,month) DO UPDATE SET version=version+1;
        END;
        CREATE TRIGGER IF NOT EXISTS profit_entry_changed AFTER UPDATE ON profit_entries
            WHEN OLD.day!=NEW.day OR OLD.usd IS NOT NEW.usd OR OLD.currency!=NEW.currency OR
            OLD.native_amount IS NOT NEW.native_amount OR OLD.awaiting!=NEW.awaiting OR OLD.voided_by IS NOT NEW.voided_by BEGIN
            INSERT INTO profit_revisions VALUES(NEW.owner,substr(NEW.day,1,7),1)
            ON CONFLICT(owner,month) DO UPDATE SET version=version+1;
            UPDATE profit_revisions SET version=version+1 WHERE owner=OLD.owner AND month=substr(OLD.day,1,7)
                AND month!=substr(NEW.day,1,7);
        END;
        CREATE TABLE IF NOT EXISTS profit_reviews(owner INTEGER, month TEXT, signature TEXT NOT NULL,
            actor INTEGER NOT NULL, through TEXT NOT NULL, PRIMARY KEY(owner,month));
        CREATE TABLE IF NOT EXISTS profit_plan_months(owner INTEGER,month TEXT,plan TEXT NOT NULL,
            PRIMARY KEY(owner,month));
        INSERT OR IGNORE INTO profit_plan_months SELECT id,strftime('%Y-%m','now'),plan FROM users WHERE email IS NOT NULL;
        CREATE TRIGGER IF NOT EXISTS profit_initial_plan AFTER INSERT ON users WHEN NEW.email IS NOT NULL BEGIN
            INSERT OR REPLACE INTO profit_plan_months VALUES(NEW.id,strftime('%Y-%m','now'),NEW.plan);
        END;
        CREATE TRIGGER IF NOT EXISTS profit_changed_plan AFTER UPDATE OF plan,email ON users
            WHEN NEW.email IS NOT NULL AND (OLD.plan!=NEW.plan OR OLD.email IS NULL) BEGIN
            INSERT OR REPLACE INTO profit_plan_months VALUES(NEW.id,strftime('%Y-%m','now'),NEW.plan);
        END;
        CREATE TABLE IF NOT EXISTS profit_historical_plans(owner INTEGER,month TEXT,plan TEXT NOT NULL,
            reference TEXT NOT NULL,actor INTEGER NOT NULL,PRIMARY KEY(owner,month));
        CREATE TABLE IF NOT EXISTS profit_cash_sync(owner INTEGER PRIMARY KEY,stamp INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS profit_charge_versions(charge TEXT PRIMARY KEY,version INTEGER NOT NULL);
    """)


FACTS = """
WITH entries AS (
    SELECT owner, SUM(CASE WHEN awaiting=0 AND kind='receipt' THEN usd ELSE 0 END) AS receipts,
           SUM(CASE WHEN awaiting=0 AND kind='refund' THEN usd ELSE 0 END) AS refunds,
           SUM(CASE WHEN kind='external_model' THEN usd ELSE 0 END) AS external_model,
           SUM(CASE WHEN kind NOT IN ('receipt','refund','external_model') THEN usd ELSE 0 END) AS direct,
           SUM(awaiting=0 AND usd IS NULL) AS fx,
           SUM(awaiting=0 AND usd IS NULL AND kind='receipt') AS unpriced_receipts,
           SUM(awaiting=0 AND usd IS NULL AND kind='refund') AS unpriced_refunds, SUM(awaiting) AS open_refunds, COUNT(*) AS entries
    FROM profit_entries WHERE day BETWEEN :start AND :end AND voided_by IS NULL GROUP BY owner
), models AS (
    SELECT owner,SUM(CASE WHEN state='metered' THEN charged ELSE 0 END) AS model,
           SUM(CASE WHEN state='reserved' THEN charged ELSE 0 END) AS pending,
           SUM(state='reserved') AS unsettled,COUNT(*) AS calls FROM model_calls WHERE month=:month GROUP BY owner
), facts AS (
    SELECT u.id,u.name,h.reference AS plan_reference,COALESCE(h.plan,(SELECT plan FROM profit_plan_months p WHERE p.owner=u.id AND p.month<=:month
           ORDER BY p.month DESC LIMIT 1),'unknown') AS plan,
           COALESCE(receipts,0) AS receipts, COALESCE(refunds,0) AS refunds, COALESCE(direct,0) AS direct,
           COALESCE(model,0)+COALESCE(external_model,0) AS model,COALESCE(pending,0) AS pending,COALESCE(unsettled,0) AS unsettled,
           COALESCE(unpriced_receipts,0) AS unpriced_receipts,COALESCE(unpriced_refunds,0) AS unpriced_refunds,
           COALESCE(fx,0) AS fx,COALESCE(open_refunds,0) AS open_refunds,COALESCE(entries,0) AS entries,COALESCE(calls,0) AS calls,
           r.signature AS reviewed,r.through AS review_day,COALESCE(v.version,0) AS version
    FROM users u LEFT JOIN entries e ON e.owner=u.id LEFT JOIN models m ON m.owner=u.id
    LEFT JOIN profit_historical_plans h ON h.owner=u.id AND h.month=:month
    LEFT JOIN profit_revisions v ON v.owner=u.id AND v.month=:month
    LEFT JOIN profit_reviews r ON r.owner=u.id AND r.month=:month
    WHERE u.email IS NOT NULL AND (u.owner IS NULL OR e.owner IS NOT NULL OR m.owner IS NOT NULL) AND (u.registered_day IS NULL OR u.registered_day<=:end)
      AND NOT EXISTS(SELECT 1 FROM platform_admins a WHERE a.uid=u.id)
), balances AS (
    SELECT *,receipts-refunds AS net,receipts-refunds-direct-model AS gross,
       printf('%d/%d/%d/%d/%d/%d/%d/%d/%d/%d/%s',receipts,refunds,direct,model,pending,entries,calls,fx,open_refunds,version,plan) AS signature
    FROM facts
), customers AS (
    SELECT *,CASE WHEN fx=0 AND net>0 THEN 100.0*gross/net END AS margin,COALESCE(unsettled=0 AND open_refunds=0 AND fx=0 AND signature=reviewed AND review_day=:end,0) AS verified,
       CASE WHEN fx>0 THEN 'unpriced' WHEN gross>0 THEN 'profit' WHEN gross<0 THEN 'loss'
            WHEN entries+calls=0 THEN 'idle' ELSE 'even' END AS outcome FROM balances
)
"""
AMOUNTS = ('receipts','refunds','net','model','direct','gross','pending','fx','unpriced_receipts','unpriced_refunds')
PLAN = ('free','pro','team','unknown')
OUTCOMES = ('profit','loss','even','idle','unpriced')


def period(month, today=None):
    month, current, start, end = reporting_dates(month, today)
    return dict(month=month, current=current, start=start.isoformat(), end=end.isoformat())


def amounts(row):
    item = dict(row)
    if item["fx"]:
        item["net"] = item["gross"] = None
    return item


def customer(db, args, owner):
    row = db.execute(FACTS+"SELECT * FROM customers WHERE id=:owner",{**args,"owner":positive(owner)}).fetchone()
    if row is None:
        raise LookupError("该月份没有此客户工作区")
    return amounts(row)


def report(db, params, today=None):
    args = period(params.get("month"),today)
    if not db.in_transaction:
        db.execute("BEGIN")
    if "owner" in params:
        row = customer(db,args,params["owner"])
        items = db.execute("""SELECT id,day,kind,source,reference,usd,currency,native_amount,awaiting,voided_by,fx_reference
            FROM profit_entries WHERE owner=? AND day BETWEEN ? AND ? ORDER BY day DESC,id DESC""",
            (row["id"],args["start"],args["end"]))
        mapped = db.execute("SELECT 1 FROM billing_customers WHERE user_id=? AND customer_id IS NOT NULL",(row["id"],)).fetchone()
        return {**args,"customer":row,"items":[dict(i) for i in items],"mapped":bool(mapped),
                "cash_sync":next((r[0] for r in db.execute("SELECT stamp FROM profit_cash_sync WHERE owner=?",(row["id"],))),None)}
    plan = params.get("plan","all")
    outcome = params.get("outcome","all")
    q = params.get("q","").strip()
    if plan not in ("all",*PLAN) or outcome not in ("all","unchecked",*OUTCOMES) or len(q)>100:
        raise ValueError("盈利筛选条件无效")
    args.update(plan=plan,outcome=outcome,q=q)
    filtered = """ FROM customers WHERE (:plan='all' OR plan=:plan) AND
        (:q='' OR instr(lower(name),lower(:q))>0 OR CAST(id AS TEXT)=ltrim(:q,'#')) AND
        (:outcome='all' OR outcome=:outcome OR (:outcome='unchecked' AND verified=0))"""
    sums = ", ".join("SUM("+col+") AS "+col for col in AMOUNTS)
    groups = db.execute(FACTS+"SELECT plan,COUNT(*) AS customers,SUM(verified) AS verified,"
                        "SUM(outcome='profit') AS winners,SUM(outcome='loss') AS losers,"
                        "CASE WHEN SUM(fx)=0 AND SUM(net)>0 THEN 100.0*SUM(gross)/SUM(net) END AS margin,"+sums+
                        filtered+" GROUP BY plan ORDER BY plan",args).fetchall()
    total = sum(g["customers"] for g in groups)
    pages = max(1,(total+19)//20)
    page = min(positive(params.get("page",1)),pages)
    rows = db.execute(FACTS+"SELECT *"+filtered+
        " ORDER BY fx>0,CASE WHEN :outcome='profit' THEN -gross ELSE gross END,id LIMIT 20 OFFSET :skip",
        {**args,"skip":20*(page-1)})
    return {**args,"groups":[amounts(g) for g in groups],"customers":[amounts(r) for r in rows],
            "total":total,"pages":pages,"page":page}


def usd_amount(value):
    if not isinstance(value,str) or not re.fullmatch(r"[0-9]{1,10}(\.[0-9]{1,6})?",value):
        raise ValueError("请输入正数美元金额，最多六位小数")
    amount = Decimal(value)
    if not 0 < amount <= MAX_USD:
        raise ValueError("美元金额超出范围")
    return int(amount*1_000_000)


def reference(value):
    if not isinstance(value,str) or not 1<=len(value.strip())<=120 or any(ord(c)<32 for c in value):
        raise ValueError("请输入有效凭证编号（最多 120 字）")
    return value.strip()


def save(db, actor, data, today=None):
    args = period(data.get("month"),today)
    if not db.in_transaction:
        db.execute("BEGIN IMMEDIATE")
    row = customer(db,args,data.get("owner"))
    owner, uid = row["id"],actor["id"]
    action = data.get("action")
    if action=="review":
        if row["fx"] or row["unsettled"] or row["open_refunds"] or data.get("signature")!=row["signature"] or data.get("through")!=args["end"]:
            raise RequestError(409,"账目待结算或已变化，请刷新后核对")
        db.execute("""INSERT INTO profit_reviews VALUES(?,?,?,?,?) ON CONFLICT(owner,month) DO UPDATE SET
                   signature=excluded.signature,actor=excluded.actor,through=excluded.through""",
                   (owner,args["month"],row["signature"],uid,args["end"]))
    elif action=="plan":
        if (row["plan"]!="unknown" and not row["plan_reference"]) or data.get("plan") not in PLAN[:3]:
            raise RequestError(409,"该月已有套餐记录或所选套餐无效")
        if data.get("previous")!=row["plan_reference"]:
            raise RequestError(409,"套餐凭证已变化，请刷新")
        db.execute("""INSERT INTO profit_historical_plans VALUES(?,?,?,?,?) ON CONFLICT(owner,month)
                   DO UPDATE SET plan=excluded.plan,reference=excluded.reference,actor=excluded.actor""",
                   (owner,args["month"],data["plan"],reference(data.get("reference")),uid))
    elif action=="add":
        day,kind = data.get("day"),data.get("kind")
        if not isinstance(day,str) or not args["start"]<=day<=args["end"] or date.fromisoformat(day).isoformat()!=day:
            raise ValueError("入账日期须在所选月份且不晚于今天")
        if kind not in MANUAL:
            raise ValueError("未知收支类别")
        ref,usd = reference(data.get("reference")),usd_amount(data.get("amount"))
        if kind in ("receipt","refund") and ref.startswith(("ch_","re_","pi_","in_")):
            raise ValueError("Stripe 流水请从支付平台同步，线下收退款请填写独立凭证")
        old = db.execute("""SELECT day,usd,voided_by FROM profit_entries WHERE owner=? AND kind=?
                         AND source='manual' AND reference=?""",(owner,kind,ref)).fetchone()
        if old and (old["day"]!=day or old["usd"]!=usd or old["voided_by"] is not None):
            raise RequestError(409,"凭证已存在或已作废，请核对流水")
        if not old:
            db.execute("""INSERT INTO profit_entries(owner,day,kind,source,reference,usd,currency,actor)
                       VALUES(?,?,?,'manual',?,?,'usd',?)""",(owner,day,kind,ref,usd,uid))
    elif action in ("void","fx"):
        item = db.execute("SELECT * FROM profit_entries WHERE id=? AND owner=? AND day BETWEEN ? AND ?",
                          (positive(data.get("entry")),owner,args["start"],args["end"])).fetchone()
        if not item:
            raise LookupError("未找到该客户本月流水")
        if action=="void":
            if item["source"]!="manual":
                raise ValueError("仅可作废手工凭证")
            db.execute("UPDATE profit_entries SET voided_by=COALESCE(voided_by,?) WHERE id=?",(uid,item["id"]))
        else:
            if item["source"]!="stripe" or item["usd"] is not None or item["awaiting"] or item["voided_by"] is not None:
                raise RequestError(409,"此流水已折算或无需折算")
            db.execute("UPDATE profit_entries SET usd=?,fx_reference=?,actor=? WHERE id=?",
                       (usd_amount(data.get("amount")),reference(data.get("reference")),uid,item["id"]))
    else:
        raise ValueError("未知账务操作")
    return {"ok":True}


def utc_day(stamp):
    return datetime.fromtimestamp(stamp,timezone.utc).date().isoformat()
