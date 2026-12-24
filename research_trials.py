"""Anonymous, moderator-recorded outcomes for the five-minute product selection trial."""
from datetime import date, datetime, timedelta, timezone

from workspace import RequestError


def init(db):
    db.execute("""CREATE TABLE IF NOT EXISTS research_trials(
        week TEXT NOT NULL, task TEXT NOT NULL, arm TEXT NOT NULL, participant INTEGER NOT NULL,
        day TEXT NOT NULL, seconds INTEGER NOT NULL, outcome TEXT NOT NULL,
        identified INTEGER NOT NULL, explained INTEGER NOT NULL, delivered INTEGER NOT NULL, prompted INTEGER NOT NULL,
        PRIMARY KEY(week,task,arm,participant)) WITHOUT ROWID""")


def record(db, data):
    # No account identifiers, customer references or free-text notes are accepted.
    checks = ("identified","explained","delivered","prompted")
    if set(data) != {"date","task","group","participant","seconds","outcome",*checks}:
        raise ValueError("仅填写匿名试用表的指定字段")
    if data["task"] not in ("leader","risk") or data["group"] not in ("A","B"):
        raise ValueError("请选择试用任务和测试组")
    if type(data["participant"]) is not int or not 1 <= data["participant"] <= 9999:
        raise ValueError("请填写 1 至 9999 的匿名编号")
    if type(data["seconds"]) is not int or not 0 <= data["seconds"] <= 86400:
        raise ValueError("请填写实际耗时的整数秒数")
    if not isinstance(data["date"],str):
        raise ValueError("请填写试用日期")
    day = date.fromisoformat(data["date"])
    if day.isoformat() != data["date"] or day > datetime.now(timezone.utc).date():
        raise ValueError("请填写已发生的试用日期（UTC）")
    if any(type(data[k]) is not bool for k in checks):
        raise ValueError("请逐项核对试用结果")
    outcome = data["outcome"]
    if outcome not in ("finished","abandoned","timeout"):
        raise ValueError("请选择试用结束状态")
    if outcome == "timeout" and data["seconds"] < 300:
        raise ValueError("不足 300 秒时请记录完成或放弃")
    if outcome == "finished" and data["seconds"] > 300:
        outcome = "timeout"
    week = (day-timedelta(days=day.weekday())).isoformat()
    key = (week,data["task"],data["group"],data["participant"])
    result = (day.isoformat(),data["seconds"],outcome,*(data[k] for k in checks))
    inserted = db.execute("""INSERT INTO research_trials VALUES(?,?,?,?,?,?,?,?,?,?,?)
        ON CONFLICT(week,task,arm,participant) DO NOTHING""",key+result).rowcount
    if not inserted:
        previous = db.execute("""SELECT day,seconds,outcome,identified,explained,delivered,prompted
            FROM research_trials WHERE week=? AND task=? AND arm=? AND participant=?""",key).fetchone()
        if tuple(previous) != result:
            raise RequestError(409,"本周同一任务、测试组和匿名编号已录入其他结果，请核对编号")
    return {"recorded":bool(inserted)}


def weekly(db, start, end):
    rows = db.execute("""SELECT task,arm,COUNT(*),
        SUM(outcome='finished' AND seconds<=300 AND identified AND explained AND delivered AND NOT prompted),
        SUM(outcome='timeout'),SUM(outcome='abandoned'),SUM(prompted)
        FROM research_trials WHERE week=? AND day<=? GROUP BY task,arm ORDER BY task,arm""",(start,end))
    return [{"task":task,"group":arm,"participants":total,"passed":passed,"timeouts":timeouts,
             "abandoned":abandoned,"prompted":prompted,"failed":total-passed-timeouts-abandoned}
            for task,arm,total,passed,timeouts,abandoned,prompted in rows]
