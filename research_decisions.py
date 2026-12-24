"""Immutable product research decisions with comparable, source-scoped evidence."""
from datetime import date, timedelta
from hashlib import sha256
import json

import analytics
import insights
import research_usage
import source_reconciliation
import workspace as ws


def init(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS research_decisions (
          id INTEGER PRIMARY KEY, owner INTEGER NOT NULL, author INTEGER NOT NULL,
          request_key TEXT NOT NULL, source TEXT NOT NULL, created INTEGER NOT NULL,
          reason TEXT NOT NULL, evidence TEXT NOT NULL, UNIQUE(owner,author,request_key)
        );
        CREATE INDEX IF NOT EXISTS decisions_by_workspace ON research_decisions(owner,id);
        CREATE INDEX IF NOT EXISTS decisions_by_date ON research_decisions(created,owner);
        CREATE TABLE IF NOT EXISTS decision_publications (
          decision INTEGER NOT NULL REFERENCES research_decisions(id) ON DELETE CASCADE,
          actor INTEGER NOT NULL, request_key TEXT NOT NULL, payload TEXT NOT NULL, created INTEGER NOT NULL,
          PRIMARY KEY(decision,actor,request_key)
        );
    """)
    if "reviewed" not in {r[1] for r in db.execute("PRAGMA table_info(research_decisions)")}:
        db.execute("ALTER TABLE research_decisions ADD COLUMN reviewed INTEGER")


def totals(rows):
    if not rows:
        return {"covered_days": 0, "sales": None, "gmv": None, "avg_price": None, "estimated": None}
    units = sum(row["sales"] for row in rows)
    amount = sum(row["gmv_units"] for row in rows)
    flags = {row["gmv_estimated"] for row in rows}
    estimated = True if 1 in flags else (None if None in flags else False)
    return {"covered_days": len(rows), "sales": units, "sales_exact":str(units), "gmv": analytics.money_text(amount),
            "avg_price": analytics.money_text(analytics.average_cents(amount, units)) if units else None, "estimated": estimated}


def evidence(db, scope, product, related=None):
    rows = db.execute("""SELECT date,name,sales,gmv_units,gmv_estimated FROM analytics_daily
        WHERE source=:source AND market=:market AND kind='products' AND id=:id
        AND date BETWEEN :prev_date AND :date ORDER BY date""", {**scope, "id": product}).fetchall()
    current = [row for row in rows if row["date"] >= scope["start_date"]]
    if not current:
        raise LookupError("当前市场和时间范围内没有此商品")
    previous = [row for row in rows if row["date"] < scope["start_date"]]
    if related is None:
        links = analytics.product_video_links(db, scope, "products", product)
    else:
        links = sorted((row for row in related if row["kind"] == "videos"),
                       key=lambda r: (-analytics.iso_day(r["last_seen"]).toordinal(), -r["linked_days"], r["id"]))
    snapshot = {key: scope[key] for key in ("source","market","date","start_date","days","currency","prev_date")}
    snapshot.update(product=product, name=current[-1]["name"],
                    previous_end=(date.fromisoformat(scope["start_date"])-timedelta(days=1)).isoformat(),
                    current=totals(current), previous=totals(previous), video_count=len(links),
                    daily=[{"date":r["date"],"sales":r["sales"],"gmv":analytics.money_text(r["gmv_units"]),
                            "estimated":r["gmv_estimated"]} for r in rows],
                    videos=[{k: row[k] for k in ("id","name","linked_days","first_seen","last_seen")}
                            for row in links[:5]])
    snapshot["version"] = sha256(json.dumps(snapshot, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    return snapshot


def references(db, scope, product, keys=None):
    """Resolve references from the authorized source, never from user-supplied facts."""
    available = {}
    def add(key, value):
        version = sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
        available[key] = {"version":version, **value}
    if keys is None or "market" in keys:
        report = source_reconciliation.report(db, scope["source"], scope["market"], scope["start_date"], scope["date"])
        add("market", {"days":{day["date"]:day["status"] for day in report["days"]}})
    if keys is None or "refunds" in keys:
        rows = db.execute("""SELECT date,refund_units FROM analytics_daily
            WHERE source=:source AND market=:market AND kind='products' AND id=:id
            AND date BETWEEN :start_date AND :date ORDER BY date""", {**scope,"id":product})
        add("refunds", {"days":dict(rows)})
    if keys is None or any(key.startswith("review:") for key in keys):
        row = db.execute("""SELECT date,profile_json FROM analytics_daily
            WHERE source=:source AND market=:market AND kind='products' AND id=:id
            AND date BETWEEN :start_date AND :date ORDER BY date DESC LIMIT 1""", {**scope,"id":product}).fetchone()
        if row and row["profile_json"]:
            reviews = json.loads(row["profile_json"]).get("reviews",[])
            for index, review in insights.review_samples(reviews,scope):
                # No comment text in the saved decision. The authorized profile supplies the original.
                add(f"review:{index}", {"snapshot":row["date"], "index":index, "date":review.get("date"),
                    "digest":sha256(json.dumps(review,ensure_ascii=False,sort_keys=True).encode()).hexdigest()})
    return available


def selection_plan(raw):
    if raw is None:
        return None
    if not isinstance(raw,dict) or raw.get("action") not in ("follow", "hold", "evidence"):
        raise ValueError("请选跟进、暂缓或补数据")
    plan = {"action":raw["action"], "condition":ws.ident(raw.get("condition"),500)}
    if raw.get("demonstration"):
        plan["demonstration"] = ws.ident(raw["demonstration"],500)
    costs = raw.get("economics",{})
    if not isinstance(costs,dict) or set(costs) - {"price","cost","ship","other","fee","commission"}:
        raise ValueError("成本字段无效")
    if costs:
        plan["economics"] = {key:analytics.money_text(analytics.numeric(value, key, required=True, money=True))
                             for key,value in costs.items()}
    return plan


def save(db, user, data):
    source = ws.ident(data.get("source"), 160)
    product = ws.ident(data.get("product"), 160)
    request_key = ws.ident(data.get("request_key"), 100)
    reason = ws.ident(data.get("reason"), 1200)
    version = ws.ident(data.get("version"), 64)
    selected = data.get("references",{})
    if not isinstance(selected,dict) or len(selected)>102 or any(not isinstance(v,str) or len(v)!=64 for v in selected.values()):
        raise ValueError("请选择有效的判断依据")
    plan = selection_plan(data.get("plan"))
    owner = ws.workspace(user)
    if not db.in_transaction:
        db.execute("BEGIN IMMEDIATE")
    ws.check_source(db, user, source)
    scope = analytics.scope_for(db, {**data, "source":source})
    old = db.execute("""SELECT id,reason,evidence FROM research_decisions
        WHERE owner=? AND author=? AND request_key=?""", (owner,user["id"],request_key)).fetchone()
    if old:
        stored = json.loads(old["evidence"])
        if (stored["version"] != version or old["reason"] != reason or stored["product"] != product
                or stored.get("plan") != plan
                or {k:v["version"] for k,v in stored.get("references",{}).items()} != selected
                or any(stored[k] != scope[k] for k in ("source","market","date","days"))):
            raise ws.RequestError(409, "这次保存已用于另一条判断")
        return {"id": old["id"]}
    snapshot = evidence(db, scope, product)
    if snapshot["version"] != version:
        raise ws.RequestError(409, "数据已修订，请刷新商品详情并核对后再保存")
    if selected:
        options = references(db,scope,product,selected)
        if any(options.get(key,{}).get("version") != value for key,value in selected.items()):
            raise ws.RequestError(409, "引用资料已更新，请重新核对选择")
        snapshot["references"] = {key:options[key] for key in selected}
    if plan:
        snapshot["plan"] = plan
    stamp = ws.now()
    row = db.execute("""INSERT INTO research_decisions(owner,author,request_key,source,created,reason,evidence)
        VALUES(?,?,?,?,?,?,?)""", (owner,user["id"],request_key,source,stamp,reason,
                                  json.dumps(snapshot,ensure_ascii=False)))
    research_usage.record(db, owner, scope, "decision", product, stamp)
    return {"id": row.lastrowid}


def comparison(db, stored, latest):
    """Only compare extra facts that were explicitly cited. Legacy evidence hashes stay valid."""
    originals = stored.get("references",{})
    available = references(db,stored,stored["product"],originals)
    revised = {k:available.get(k) for k in originals}
    changes = []
    def compare_days(metric, before, after):
        for day in sorted(before.keys() | after.keys()):
            if day not in before or day not in after or before[day] != after[day]:
                changes.append({"date":day,"metric":metric,"before":before.get(day),"after":after.get(day),
                                "added":day not in before,"removed":day not in after})
    def daily(snapshot):
        return {d["date"]:d for d in (snapshot or {}).get("daily",[])}
    compare_days("facts",daily(stored),daily(latest))
    for key, original in originals.items():
        new = revised[key]
        if key in ("refunds","market"):
            compare_days(key,original["days"],new["days"])
        elif new != original:
            changes.append({"date":original["snapshot"],"metric":key,"before":original,"after":new})
    facts_changed = latest is None or latest["version"] != stored["version"]
    return {"current":latest, "changed":facts_changed or revised!=originals, "facts_changed":facts_changed,
            "references":revised, "changes":sorted(changes,key=lambda entry:entry["date"]),
            "market_reconciliation":source_reconciliation.summary(db,stored)}


def observation(db, stored):
    start = date.fromisoformat(stored["date"])+timedelta(days=1)
    end = start+timedelta(days=stored["days"]-1)
    scope = {**stored,"start_date":start.isoformat(),"date":end.isoformat(),"id":stored["product"]}
    rows = db.execute("""SELECT sales,gmv_units,gmv_estimated FROM analytics_daily
        WHERE source=:source AND market=:market AND kind='products' AND id=:id
        AND date BETWEEN :start_date AND :date""", scope).fetchall()
    return {"start_date":scope["start_date"],"date":scope["date"],"current":totals(rows),
            "previous":stored["current"],"prev_date":stored["start_date"],"previous_end":stored["date"],
            "currency":stored["currency"],"days":stored["days"], "market_reconciliation":source_reconciliation.summary(db,scope)}


def publications(db, user, data, *, write=False):
    """Manual, actor-scoped observations. They do not change the decision or measure attribution."""
    from remake import content_store
    if not db.in_transaction:
        db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
    ws.signed_in(user)
    ws.check_actor(db,user)
    actor, owner = user["id"], ws.workspace(user)
    decision = analytics.int_param(data,"id",0,2**63-1)
    s = read(db,user,{"id":decision,"saved":"1"})["evidence"]
    assets = {}
    for (ident,) in db.execute("""SELECT id FROM content_assets WHERE owner=? AND actor=? AND market=?
            AND json_extract(details,'$.decision_id')=? ORDER BY created DESC""",(owner,actor,s["market"],decision)):
        try:
            asset = content_store.authorize(db,owner,ident,s["market"],"export")
        except (LookupError, ValueError, ws.RequestError):
            continue
        details = asset["details"]
        if details.get("decision_version")==s["version"] and all(
                details.get(key)==s[key] for key in ("source","product","date","days")):
            assets[ident] = {"id":ident,"name":asset["name"],"sku":asset["sku"],"digest":asset["digest"]}
    if write:
        if data.get("authorized") is not True:
            raise ValueError("请确认已获授权记录这次发布")
        if data.get("decision_version")!=s["version"]:
            raise ws.RequestError(409,"请重新核对判断依据")
        asset_id = data.get("asset_id")
        if asset_id not in (None,""):
            asset_id = ws.ident(asset_id)
        if asset_id and asset_id not in assets:
            raise ws.RequestError(403,"制作素材与当前判断不符或无授权")
        key = ws.ident(data.get("request_key"),100)
        result = {field:ws.ident(data.get(field),160) for field in ("platform","reference","version")}
        result.update(published=analytics.iso_day(data.get("published")).isoformat(),currency=s["currency"],
                      authorized=True, asset=assets.get(asset_id))
        for field in ("impressions","clicks","orders","refund_units","cost"):
            value=analytics.numeric(data.get(field),field,money=field=="cost")
            result[field]=analytics.money_text(value) if value is not None and field=="cost" else value
        payload = json.dumps(result,ensure_ascii=False,sort_keys=True)
        prior=db.execute("SELECT payload FROM decision_publications WHERE decision=? AND actor=? AND request_key=?",
                         (decision,actor,key)).fetchone()
        if prior and prior[0]!=payload:
            raise ws.RequestError(409,"这次登记已用于另一条发布记录")
        if not prior:
            db.execute("INSERT INTO decision_publications VALUES(?,?,?,?,?)",(decision,actor,key,payload,ws.now()))
    items=[]
    for row in db.execute("""SELECT payload,created FROM decision_publications
            WHERE decision=? AND actor=? ORDER BY created DESC,rowid DESC""",(decision,actor)):
        item=json.loads(row["payload"])
        if not item["asset"] or assets.get(item["asset"]["id"])==item["asset"]:
            items.append({**item,"created":row["created"]})
    return {"items":items,"assets":list(assets.values()),"currency":s["currency"],"decision_version":s["version"]}


def read(db, user, params):
    owner = ws.workspace(user)
    allowed = f"owner=? AND source IN ({analytics.source_policy.VISIBLE})"
    if not db.in_transaction:
        db.execute("BEGIN IMMEDIATE" if "id" in params and params.get("saved")!="1" and params.get("observe")!="1" else "BEGIN")
    if "id" in params:
        decision = analytics.int_param(params, "id", 1, 2**63-1)
        row = db.execute(f"SELECT id,created,reason,evidence FROM research_decisions WHERE {allowed} AND id=?",
                         (owner,owner,decision)).fetchone()
        if not row:
            raise LookupError("未找到选品判断")
        stored = json.loads(row["evidence"])
        if params.get("saved") == "1":
            return {**dict(row), "evidence":stored}
        if params.get("observe") == "1":
            return observation(db,stored)
        try:
            latest = evidence(db, analytics.scope_for(db,stored), stored["product"])
        except LookupError:
            latest = None
        # Only an explicit comparison on another UTC day counts. Downloads and dashboard reads do not.
        stamp=ws.now()
        if stamp//86400 > row["created"]//86400:
            db.execute("UPDATE research_decisions SET reviewed=? WHERE id=? AND reviewed IS NULL", (stamp,decision))
        return comparison(db,stored,latest)
    if params.get("latest")=="1":
        row = db.execute(f"SELECT evidence FROM research_decisions WHERE {allowed} ORDER BY id DESC LIMIT 1",
                         (owner,owner)).fetchone()
        if not row:
            return {"items":[]}
        snapshot=json.loads(row["evidence"])
        fields=("source","market","date","days","product","name")
        return {"items":[{"evidence":{key:snapshot[key] for key in fields}}]}
    before = analytics.int_param(params, "before", 2**63-1, 2**63-1)
    rows = db.execute(f"""SELECT id,created,reason,evidence FROM research_decisions
        WHERE {allowed} AND id<? ORDER BY id DESC LIMIT 21""", (owner,owner,before)).fetchall()
    return {"items": [{**dict(r), "evidence": json.loads(r["evidence"])} for r in rows[:20]],
            "next": rows[19]["id"] if len(rows)>20 else None}
