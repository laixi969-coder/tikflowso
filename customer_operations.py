"""Customer adoption and platform model costs for registered, non-operator workspaces."""
from datetime import timedelta

from admin_dashboard import delivery_units, reporting_dates
import model_spend
import workspace as ws


# Group each fact source before joining. A multi-model output and a multi-member workspace
# both represent a single customer action.
CUSTOMERS = """
WITH research AS (
    SELECT owner, SUM(day>=:start) AS days, SUM(day<:start) AS prior_days
    FROM research_days WHERE cohort='imported' AND day BETWEEN :prior_start AND :end GROUP BY owner
), outputs AS (
    SELECT owner, SUM(completed_month=:month AND kind='film') AS films,
           SUM(completed_month=:month AND kind='research') AS answers,
           SUM(completed_month=:prior) AS previous_outputs
    FROM cost_outputs WHERE completed_month IN (:month,:prior) AND owner IS NOT NULL GROUP BY owner
), spend AS (
    SELECT owner,
           SUM(CASE WHEN month=:month AND state='metered' THEN charged ELSE 0 END) AS metered,
           SUM(CASE WHEN month=:prior AND state='metered' THEN charged ELSE 0 END) AS previous,
           SUM(CASE WHEN month=:month AND state='reserved' THEN charged ELSE 0 END) AS pending,
           SUM(month=:month AND state='reserved') AS pending_calls
    FROM model_calls WHERE month IN (:month,:prior) GROUP BY owner
), facts AS (
    SELECT u.id,u.name,u.plan,u.registered_day,
           COALESCE(u.registered_day BETWEEN :start AND :end,0) AS is_new,
           COALESCE(r.days,0) AS days,COALESCE(r.prior_days,0) AS prior_days,
           COALESCE(o.films,0) AS films,COALESCE(o.answers,0) AS answers,COALESCE(o.previous_outputs,0) AS previous_outputs,
           COALESCE(r.prior_days,0)+COALESCE(o.previous_outputs,0)>0 AS prior_active,
           COALESCE(s.metered,0) AS metered,COALESCE(s.previous,0) AS previous,
           COALESCE(s.pending,0) AS pending,COALESCE(s.pending_calls,0) AS pending_calls,
           COALESCE(f.handled,0) AS handled,customer_budget(u.id) AS budget
    FROM users u LEFT JOIN research r ON r.owner=u.id LEFT JOIN outputs o ON o.owner=u.id
    LEFT JOIN spend s ON s.owner=u.id
    LEFT JOIN customer_followups f ON f.owner=u.id AND f.month=:month
    WHERE u.owner IS NULL AND u.email IS NOT NULL AND (u.registered_day IS NULL OR u.registered_day<=:end)
      AND NOT EXISTS (SELECT 1 FROM platform_admins a WHERE a.uid=u.id)
), customers AS (
    SELECT *, days+films+answers>0 AS active,metered-previous AS delta,
           budget IS NOT NULL AND metered+pending>0 AND (metered+pending)*5>=budget*4 AS near_budget FROM facts
)
"""
SEGMENTS = {
    "all": "1",
    "open": "handled=0 AND ((is_new AND NOT active) OR (prior_active AND NOT active) OR near_budget OR pending_calls>0)",
    "onboarding": "is_new AND NOT active",
    "not_returned": "prior_active AND NOT active",
    "increased": "metered>previous",
    "budget": "near_budget=1",
    "pending": "pending_calls>0",
    "handled": "handled=1",
}
ORDER = {"increased":"delta DESC","pending":"pending DESC","onboarding":"registered_day ASC","handled":"id",
         "not_returned":"previous DESC","all":"metered DESC","budget":"metered+pending DESC","open":"near_budget DESC,metered DESC"}
PAGE_SIZE = 12


def positive(raw):
    try:
        value = int(str(raw))
        if 1 <= value <= 2**63-1:
            return value
    except (TypeError,ValueError):
        pass
    raise ValueError("编号或页码无效")


def report(db, params, today=None):
    month,current,start,end = reporting_dates(params.get("month"),today)
    prior_start = (start-timedelta(days=1)).replace(day=1)
    base,overrides = model_spend.workspace_budgets() if current==month else (None,{})
    db.create_function("customer_budget",1,lambda owner: overrides.get(str(owner),base),deterministic=True)
    args = dict(month=month, prior=prior_start.isoformat()[:7], start=start.isoformat(),
                prior_start=prior_start.isoformat(), end=end.isoformat())
    if not db.in_transaction:
        db.execute("BEGIN")
    if "owner" in params:
        owner = positive(params["owner"])
        row = db.execute(CUSTOMERS+"SELECT * FROM customers WHERE id=:owner",{**args,"owner":owner}).fetchone()
        if row is None:
            raise LookupError("所选月份没有此客户工作区")
        log = db.execute("""SELECT f.handled,f.note,f.revision,f.updated,u.name AS editor FROM customer_followups f
                            JOIN users u ON f.actor=u.id WHERE f.owner=? AND f.month=?""",(owner,month)).fetchone()
        return {"customer":dict(row),"followup":dict(log) if log else None,
                "budget":row["budget"],"units":[u for u in delivery_units(db,month,owner) if u["model"] is None],
                "models":model_breakdown(db,{**args,"owner":owner}),"month":month,"current_month":current,"previous_month":args["prior"]}

    segment = params.get("segment","all")
    plan = params.get("plan","all")
    search = params.get("q","").strip()
    if segment not in SEGMENTS or plan not in ("all","free","pro","team") or len(search)>100:
        raise ValueError("客户筛选条件无效")
    args.update(plan=plan,q=search)
    where = """WHERE (:plan='all' OR plan=:plan) AND
               (:q='' OR instr(lower(name),lower(:q))>0 OR CAST(id AS TEXT)=ltrim(:q,'#'))"""
    counts = ", ".join(f"SUM({condition}) AS {key}_count" for key,condition in SEGMENTS.items())
    # Keep plan composition, cohort denominators and queue counts on the same filtered population.
    groups = [dict(r) for r in db.execute(CUSTOMERS+f"""
        SELECT plan,COUNT(*) AS customers,SUM(active) AS active,SUM(is_new) AS registered,
               SUM(is_new AND active) AS activated,SUM(prior_active) AS prior_active,
               SUM(prior_active AND active) AS retained,SUM(metered) AS metered,SUM(pending) AS pending,
               {counts} FROM customers {where} GROUP BY plan ORDER BY plan
    """,args)]
    matched = sum(g[segment+"_count"] for g in groups)
    pages = max(1,(matched+PAGE_SIZE-1)//PAGE_SIZE)
    page = min(positive(params.get("page",1)),pages)
    rows = db.execute(CUSTOMERS+f"""SELECT * FROM customers {where} AND ({SEGMENTS[segment]})
        ORDER BY {ORDER[segment]},id LIMIT :limit OFFSET :offset""",
        {**args,"limit":PAGE_SIZE,"offset":(page-1)*PAGE_SIZE})
    tracking_since = db.execute("SELECT since FROM customer_tracking WHERE id=1").fetchone()[0]
    return dict(month=month,current_month=current,previous_month=args["prior"],through=end.isoformat(),tracking_since=tracking_since,
                groups=groups,customers=[dict(r) for r in rows],matched=matched,page=page,pages=pages)


def model_breakdown(db,args):
    return [dict(r) for r in db.execute("""
        SELECT c.model,
          SUM(CASE WHEN c.month=:month AND c.state='metered' THEN c.charged ELSE 0 END) AS metered,
          SUM(CASE WHEN c.month=:prior AND c.state='metered' THEN c.charged ELSE 0 END) AS previous,
          SUM(CASE WHEN c.month=:month AND c.state='reserved' THEN c.charged ELSE 0 END) AS pending,
          SUM(c.month=:month) AS calls,SUM(c.month=:prior) AS previous_calls,
          SUM(CASE WHEN c.month=:month AND c.state='metered' AND a.state='failed' THEN c.charged ELSE 0 END) AS failed,
          SUM(CASE WHEN c.month=:month AND c.state='metered' AND a.retry=1 THEN c.charged ELSE 0 END) AS retry
        FROM model_calls c LEFT JOIN cost_attempts a ON a.id=c.attempt_id
        WHERE c.owner=:owner AND c.month IN (:month,:prior) GROUP BY c.model
        ORDER BY (SUM(CASE WHEN c.state='metered' AND c.month=:month THEN c.charged
                           WHEN c.state='metered' THEN -c.charged ELSE 0 END)) DESC, c.model
    """,args)]


def save_followup(db, actor, data):
    if not isinstance(data.get("month"),str):
        raise ValueError("请选择统计月份")
    month,_,_,end = reporting_dates(data["month"])
    owner = positive(data.get("owner"))
    revision,handled,note = data.get("revision"),data.get("handled"),data.get("note")
    if (type(revision) is not int or revision<0 or type(handled) is not bool
        or not isinstance(note,str) or len(note)>500):
        raise ValueError("跟进状态或备注无效")
    if not db.in_transaction:
        db.execute("BEGIN IMMEDIATE")
    if not db.execute("""SELECT 1 FROM users u WHERE id=? AND email IS NOT NULL AND owner IS NULL
          AND (registered_day IS NULL OR registered_day<=?) AND NOT EXISTS
          (SELECT 1 FROM platform_admins WHERE uid=u.id)""",(owner,end.isoformat())).fetchone():
        raise LookupError("所选月份没有此客户工作区")
    previous = db.execute("SELECT revision FROM customer_followups WHERE owner=? AND month=?",(owner,month)).fetchone()
    if revision != (previous[0] if previous else 0):
        raise ws.RequestError(409,"其他管理员已更新记录，请重新读取后再保存")
    db.execute("""INSERT INTO customer_followups(owner,month,handled,note,actor,updated,revision)
        VALUES(?,?,?,?,?,?,?) ON CONFLICT(owner,month) DO UPDATE SET handled=excluded.handled,note=excluded.note,
        actor=excluded.actor,updated=excluded.updated,revision=excluded.revision""",
        (owner,month,handled,note.strip(),actor["id"],ws.now(),revision+1))
    return {"ok":True}
