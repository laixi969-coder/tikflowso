"""Read-only platform reporting. Model calls are recorded in UTC months and micro-USD."""
import calendar
from datetime import date, datetime, timedelta, timezone
import re

import model_spend


SPEND = """
    COUNT(*) AS calls,
    COUNT(CASE WHEN state='metered' THEN 1 END) AS metered_calls,
    SUM(CASE WHEN state='metered' THEN charged ELSE 0 END) AS metered,
    SUM(CASE WHEN state='reserved' THEN charged ELSE 0 END) AS pending,
    COALESCE(SUM(input_tokens),0) AS input_tokens,
    COALESCE(SUM(output_tokens),0) AS output_tokens
"""
RANK_METRICS = {"metered": "metered", "pending": "pending", "calls": "calls",
                "tokens": "COALESCE(SUM(input_tokens),0) + COALESCE(SUM(output_tokens),0)"}


def delivery_units(db, month, owner=None):
    # Attribute every contributing call to the delivery month, including earlier stages and retries.
    customer = "AND o.owner=:owner" if owner is not None else ""
    units = db.execute(f"""
        WITH per_model AS (
            SELECT o.kind,o.id,c.model,
                   SUM(CASE WHEN c.state='metered' THEN c.charged ELSE 0 END) AS metered,
                   SUM(CASE WHEN c.state='reserved' THEN c.charged ELSE 0 END) AS pending,
                   SUM(c.state='reserved') AS unsettled
            FROM cost_outputs o JOIN cost_attempts a ON a.output=o.id
            JOIN model_calls c ON c.attempt_id=a.id WHERE o.completed_month=:month {customer}
            GROUP BY o.kind,o.id,c.model
        ), samples AS (
            SELECT * FROM per_model UNION ALL
            SELECT kind,id,NULL,SUM(metered),SUM(pending),SUM(unsettled) FROM per_model GROUP BY kind,id
        )
        SELECT kind,model,COUNT(*) AS outputs,SUM(unsettled=0) AS settled,
               AVG(CASE WHEN unsettled=0 THEN metered END) AS average,
               SUM(metered) AS metered,SUM(pending) AS pending
        FROM samples GROUP BY kind,model ORDER BY kind,average DESC,model
    """, {"month":month,"owner":owner})
    return [dict(r) for r in units]


def output_costs(db, month):
    # First failures, failed retries and successful retries are mutually exclusive.
    losses = db.execute("""
        WITH costs AS (
            SELECT o.kind,a.id,a.retry,a.state,c.model,
                   SUM(CASE WHEN c.state='metered' THEN c.charged ELSE 0 END) AS metered,
                   SUM(CASE WHEN c.state='reserved' THEN c.charged ELSE 0 END) AS pending
            FROM cost_attempts a JOIN cost_outputs o ON o.id=a.output
            LEFT JOIN model_calls c ON c.attempt_id=a.id
            WHERE a.finished_month=? AND (a.retry=1 OR a.state='failed')
            GROUP BY a.id,c.model
        )
        SELECT kind,model,retry,state,COUNT(*) AS attempts,SUM(metered) AS metered,SUM(pending) AS pending
        FROM costs WHERE model IS NOT NULL GROUP BY kind,model,retry,state UNION ALL
        SELECT kind,NULL,retry,state,COUNT(DISTINCT id),SUM(metered),SUM(pending)
        FROM costs GROUP BY kind,retry,state ORDER BY kind,model,retry,state
    """, (month,))
    return {"units": delivery_units(db,month), "attempts": [dict(r) for r in losses]}


def reporting_dates(month=None, today=None):
    today = today or datetime.now(timezone.utc).date()
    current = today.isoformat()[:7]
    if month is None:
        month = current
    if not re.fullmatch(r"[0-9]{4}-(0[1-9]|1[0-2])", month) or not "1970-01" <= month <= current:
        raise ValueError("请选择有效的历史或当前月份")
    start = date.fromisoformat(month + "-01")
    end = min(today, start.replace(day=calendar.monthrange(start.year, start.month)[1]))
    return month,current,start,end


def report(db, month=None, rank_by="metered", today=None):
    month,current,start,end = reporting_dates(month,today)
    if rank_by not in RANK_METRICS:
        raise ValueError("未知排行指标")
    months = [month]
    first = start
    for _ in range(5):
        first = (first - timedelta(days=1)).replace(day=1)
        months.insert(0, first.isoformat()[:7])

    if not db.in_transaction:
        db.execute("BEGIN")
    measured = {r["month"]: dict(r) for r in db.execute(f"""
        SELECT month,{SPEND} FROM model_calls WHERE month BETWEEN ? AND ? GROUP BY month
    """, (months[0], month))}
    empty = dict(calls=0, metered_calls=0, metered=0, pending=0, input_tokens=0, output_tokens=0)
    trend = [measured.get(m, dict(month=m, **empty)) for m in months]

    def ranking(column):
        return [dict(r) for r in db.execute(f"""
            SELECT {column} AS name,{SPEND} FROM model_calls WHERE month=? GROUP BY {column}
            ORDER BY {RANK_METRICS[rank_by]} DESC, SUM(charged) DESC, {column} LIMIT 8
        """, (month,))]

    active = db.execute("SELECT COUNT(DISTINCT owner) FROM research_days WHERE day BETWEEN ? AND ?",
                        (start.isoformat(), end.isoformat())).fetchone()[0]
    daily = {r["day"]: dict(r) for r in db.execute("""
        SELECT day, COUNT(CASE WHEN cohort='demo' THEN 1 END) AS demo,
               COUNT(CASE WHEN cohort='imported' THEN 1 END) AS imported
        FROM research_days WHERE day BETWEEN ? AND ? GROUP BY day
    """, (start.isoformat(), end.isoformat()))}
    activity = []
    for offset in range(end.day):
        day = (start + timedelta(days=offset)).isoformat()
        activity.append(daily.get(day, dict(day=day, demo=0, imported=0)))

    jobs = dict(db.execute("""
        SELECT status,COUNT(*) FROM cloud_jobs
        WHERE created>=unixepoch(?) AND created<unixepoch(?,'+1 day') GROUP BY status
    """, (start.isoformat(), end.isoformat())))
    return dict(month=month, current_month=current, rank_by=rank_by, trend=trend, models=ranking("model"),
                workspaces=ranking("owner"), active=active, activity=activity, jobs=jobs,
                budget=model_spend.platform_budget() if month == current else None,
                output_costs=output_costs(db,month))
