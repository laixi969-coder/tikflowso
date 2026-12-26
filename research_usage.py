"""Weekly research adoption, measured with first-party workspace actions."""
from datetime import date, datetime, timedelta, timezone
from statistics import median
import time


def init(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS research_days(
          owner INTEGER NOT NULL, cohort TEXT NOT NULL, day TEXT NOT NULL,
          PRIMARY KEY(owner,cohort,day)) WITHOUT ROWID;
        CREATE TABLE IF NOT EXISTS research_runs(
          owner INTEGER NOT NULL, source TEXT NOT NULL, market TEXT NOT NULL, cutoff TEXT NOT NULL,
          days INTEGER NOT NULL, day TEXT NOT NULL, started INTEGER NOT NULL, finished INTEGER,
          PRIMARY KEY(owner,source,market,cutoff,days,day)) WITHOUT ROWID;
        CREATE TABLE IF NOT EXISTS research_details(
          owner INTEGER NOT NULL, source TEXT NOT NULL, market TEXT NOT NULL, cutoff TEXT NOT NULL,
          days INTEGER NOT NULL, day TEXT NOT NULL, item TEXT NOT NULL,
          PRIMARY KEY(owner,source,market,cutoff,days,day,item)) WITHOUT ROWID;
        CREATE INDEX IF NOT EXISTS research_week ON research_days(day,cohort,owner);
        CREATE INDEX IF NOT EXISTS research_completed ON research_runs(day,owner,source) WHERE finished IS NOT NULL;
        CREATE TABLE IF NOT EXISTS research_entries(
          actor INTEGER PRIMARY KEY, session TEXT NOT NULL, origin TEXT NOT NULL, opened INTEGER NOT NULL,
          first_sort TEXT NOT NULL, switched INTEGER DEFAULT 0, destination TEXT, entered INTEGER);
        CREATE INDEX IF NOT EXISTS entries_by_date ON research_entries(opened);
        CREATE TABLE IF NOT EXISTS research_previews(
          actor INTEGER NOT NULL, owner INTEGER NOT NULL, session TEXT NOT NULL, guest INTEGER NOT NULL,
          source TEXT NOT NULL, market TEXT NOT NULL, product TEXT NOT NULL, cutoff TEXT NOT NULL,
          days INTEGER NOT NULL, opened INTEGER NOT NULL, resumed INTEGER,
          PRIMARY KEY(actor,session,guest,source,market,product,cutoff,days,opened)) WITHOUT ROWID;
        CREATE INDEX IF NOT EXISTS previews_by_date ON research_previews(opened);
        CREATE INDEX IF NOT EXISTS previews_by_session ON research_previews(session);
        CREATE INDEX IF NOT EXISTS research_started ON research_runs(started);
    """)
    if "decision_at" not in {r[1] for r in db.execute("PRAGMA table_info(research_runs)")}:
        db.execute("ALTER TABLE research_runs ADD COLUMN decision_at INTEGER")
    if "first_empty" not in {r[1] for r in db.execute("PRAGMA table_info(research_runs)")}:
        db.execute("ALTER TABLE research_runs ADD COLUMN first_empty INTEGER")


def record(db,owner,scope,action,item="",moment=None,*,empty=False):
    stamp=int(time.time()) if moment is None else moment
    day=datetime.fromtimestamp(stamp,timezone.utc).date().isoformat()
    event_day=day
    cohort="demo" if scope["source"]=="demo" else "imported"
    window=(owner,scope["source"],scope["market"],scope["date"],scope["days"])
    match_window="owner=? AND source=? AND market=? AND cutoff=? AND days=?"
    if action in ("list","detail"):
        db.execute("INSERT OR IGNORE INTO research_days VALUES(?,?,?)",(owner,cohort,day))
    if action=="list":
        db.execute("INSERT OR IGNORE INTO research_runs(owner,source,market,cutoff,days,day,started,first_empty) VALUES(?,?,?,?,?,?,?,?)",
                   (*window,day,stamp,int(empty)))
        return
    eligible=match_window+" AND (day=? OR started BETWEEN ? AND ?)"
    args=(*window,day,stamp-300,stamp)
    if action=="detail":
        db.execute(f"""INSERT OR IGNORE INTO research_details
            SELECT owner,source,market,cutoff,days,day,? FROM research_runs
            WHERE {eligible} ORDER BY day DESC LIMIT 1""",(item,*args))
        return
    if action not in ("save","export","decision"):raise ValueError("Unknown research action")
    # A newly opened list after midnight must not hide a qualifying detail from the preceding run.
    joined="research_runs JOIN research_details USING(owner,source,market,cutoff,days,day)"
    if action!="export":
        eligible+=" AND item=?"
        args=(*args,item)
    if action=="decision":
        # A prior favorite/export may already have completed the broad funnel.
        db.execute(f"""UPDATE research_runs SET decision_at=? WHERE {match_window} AND decision_at IS NULL
            AND day IN (SELECT day FROM {joined} WHERE {eligible} AND started<=?)""",
            (stamp,*window,*args,stamp))
    eligible+=" AND finished IS NULL"
    completed=db.execute(f"""UPDATE research_runs SET finished=? WHERE {match_window} AND finished IS NULL
        AND day=(SELECT day FROM {joined} WHERE {eligible} ORDER BY day DESC LIMIT 1)
        RETURNING day""",(stamp,*window,*args)).fetchone()
    if completed and event_day != completed[0]:
        db.execute("INSERT OR IGNORE INTO research_days VALUES(?,?,?)",(owner,cohort,event_day))


def visit(db,actor,session,params,destination=None):
    """Observe first entry separately from intentional product research."""
    stamp=int(time.time())
    if destination:
        db.execute("""UPDATE research_entries SET destination=?,entered=? WHERE actor=? AND session=?
            AND destination IS NULL""",(destination,stamp,actor,session))
        return
    origin="home" if params.get("origin")=="home" else "intro"
    sort="sales" if params.get("sort")=="sales" else "gmv"
    db.execute("""INSERT INTO research_entries(actor,session,origin,opened,first_sort) VALUES(?,?,?,?,?)
        ON CONFLICT(actor) DO UPDATE SET switched=1 WHERE session=excluded.session AND destination IS NULL
          AND first_sort!=excluded.first_sort""",(actor,session,origin,stamp,sort))


def preview(db,actor,owner,session,guest,scope,product):
    stamp=int(time.time())
    window=(scope["source"],scope["market"],product,scope["date"],scope["days"])
    if not guest:
        db.execute("""UPDATE research_previews SET resumed=? WHERE session=? AND guest=1 AND resumed IS NULL
            AND source=? AND market=? AND product=? AND cutoff=? AND days=?""",(stamp,session,*window))
    db.execute("INSERT OR IGNORE INTO research_previews VALUES(?,?,?,?,?,?,?,?,?,?,NULL)",
               (actor,owner,session,int(guest),*window,stamp))


def weekly(db,as_of=None,*,billing_enabled=False):
    end=date.fromisoformat(as_of) if as_of else datetime.now(timezone.utc).date()
    start=end-timedelta(days=end.weekday())
    first_stamp=int(datetime(start.year,start.month,start.day,tzinfo=timezone.utc).timestamp())
    stop_stamp=first_stamp+((end-start).days+1)*86400
    rows=[]
    outcomes=[]
    now=int(time.time())
    for cohort in ("demo","imported"):
        days=dict(db.execute("""SELECT owner,COUNT(*) FROM research_days WHERE day BETWEEN ? AND ? AND cohort=?
                                GROUP BY owner""",(start.isoformat(),end.isoformat(),cohort)))
        first=db.execute("""SELECT owner,MIN(finished) FROM research_runs WHERE finished<?
            AND (source='demo')=? GROUP BY owner""",(stop_stamp,cohort=="demo"))
        completed=sum(stamp>=first_stamp for owner,stamp in first if owner in days)
        repeat=sum(n>=2 for n in days.values())
        new_starts,within_five,decided,first_empty=db.execute("""WITH first_visits AS (
            SELECT owner,started AS first_start,first_empty AS empty,
                   ROW_NUMBER() OVER (PARTITION BY owner ORDER BY started,source,market,cutoff,days) AS position,
                   MIN(decision_at) OVER (PARTITION BY owner) AS first_decision,
                   MIN(CASE WHEN finished < ? THEN finished END) OVER (PARTITION BY owner) AS first_finish
            FROM research_runs WHERE (source='demo')=? AND started<?
        ) SELECT COUNT(*),COUNT(CASE WHEN first_finish-first_start BETWEEN 0 AND 300 THEN 1 END),
            COUNT(CASE WHEN first_decision-first_start BETWEEN 0 AND 300 THEN 1 END),SUM(empty)
          FROM first_visits WHERE position=1 AND first_start>=? AND first_start<?""",
          (stop_stamp+300,cohort=="demo",stop_stamp+300,first_stamp,stop_stamp)).fetchone()
        def share(n):
            return round(n/len(days)*100,2) if days else None
        rows.append({"cohort":cohort,"active":len(days),"first_completed":completed,"first_completed_pct":share(completed),
                     "repeat_days":repeat,"repeat_pct":share(repeat),"first_starts":new_starts,"first_empty":first_empty,
                     "within_300s":within_five,"within_300s_pct":round(100*within_five/new_starts,2) if new_starts else None})
        durations=[r[0] for r in db.execute("""SELECT MIN(decision_at)-MIN(started) FROM research_runs
            WHERE (source='demo')=? AND started<? GROUP BY owner
            HAVING MIN(started)>=? AND MIN(decision_at)<?""",(cohort=="demo",stop_stamp,first_stamp,stop_stamp))]
        outcomes.append({"cohort":cohort,"starts":new_starts,"decided":decided,
                         "median_seconds":median(durations) if durations else None,
                         **decision_outcomes(db,cohort,first_stamp,stop_stamp,now)})
    costs=production(db,first_stamp,stop_stamp)
    return {"start":start.isoformat(),"end":end.isoformat(),"items":rows,"outcomes":outcomes,
            "production":costs,"quality":quality(db,first_stamp,stop_stamp,now,costs),
            "entries":entries(db,first_stamp,stop_stamp), "publishing":publishing(db,first_stamp,stop_stamp),
            "creation":creation(db,first_stamp,stop_stamp,billing_enabled)}


def publishing(db,start,stop):
    """Use the first non-empty voluntary assessment and time independently per post."""
    rows=db.execute("""
        WITH shared AS (
          SELECT (d.source='demo') AS demo,p.created,p.rowid AS seq,p.decision,p.actor,
            json_extract(p.payload,'$.platform') AS platform,
            json_extract(p.payload,'$.reference') AS ref,json_extract(p.payload,'$.outcome') AS outcome,
            json_extract(p.payload,'$.edit_minutes') AS minutes
          FROM decision_publications p JOIN research_decisions d ON d.id=p.decision
          WHERE p.created<? AND json_extract(p.payload,'$.share_quality')=1
        ), ranked AS (
          SELECT *,ROW_NUMBER() OVER (PARTITION BY decision,actor,platform,ref
                     ORDER BY outcome IS NULL,created,seq) AS grade_position,
                   ROW_NUMBER() OVER (PARTITION BY decision,actor,platform,ref
                     ORDER BY minutes IS NULL,created,seq) AS time_position
            FROM shared
        )
        SELECT demo,CASE WHEN grade_position=1 THEN outcome END,CASE WHEN time_position=1 THEN minutes END
          FROM ranked WHERE created>=? AND (grade_position=1 OR time_position=1)
    """,(stop,start)).fetchall()
    result=[]
    for cohort in ("demo","imported"):
        selected=[(outcome,minutes) for demo,outcome,minutes in rows if demo==(cohort=="demo")]
        minutes=[n for _,n in selected if n is not None]
        grades=[grade for grade,_ in selected if grade]
        result.append(dict(cohort=cohort,graded=len(grades),ready=grades.count("ready"),
            reworked=grades.count("reworked"),abandoned=grades.count("abandoned"),
            timed=len(minutes),median_minutes=median(minutes) if minutes else None))
    return result


def decision_outcomes(db,cohort,start,stop,now):
    # Window membership comes from the saved decision. Reviews get seven full days of follow-up.
    owners,mature,reviewed,created=db.execute("""
        WITH decisions AS (
          SELECT owner,source,created,reviewed,json_extract(evidence,'$.market') AS market,
                 json_extract(evidence,'$.product') AS product,
                 NOT EXISTS(SELECT 1 FROM research_decisions prev WHERE prev.owner=d.owner AND prev.id<d.id
                    AND (prev.source='demo')=:demo) AS first_save
          FROM research_decisions d WHERE created>=:start AND created<:stop AND (source='demo')=:demo
        ), workspaces AS (
          SELECT owner,MAX(first_save AND created+604800<=:now) AS mature,
            MAX(first_save AND created+604800<=:now AND COALESCE(reviewed<=created+604800,0)) AS reviewed,
            MAX(EXISTS(
              SELECT 1 FROM content_jobs j WHERE j.owner=d.owner AND j.created>=d.created AND j.created<:stop
              AND json_extract(j.spec,'$.kind') IN ('still','motion')
              AND json_extract(j.spec,'$.source')=d.source AND json_extract(j.spec,'$.market')=d.market
              AND json_extract(j.spec,'$.product')=d.product
            )) AS submitted
          FROM decisions d GROUP BY owner
        ) SELECT COUNT(*),TOTAL(mature),TOTAL(reviewed),TOTAL(submitted) FROM workspaces
    """,{"start":start,"stop":stop,"now":now,"demo":cohort=="demo"}).fetchone()
    return {"owners":owners,"mature":int(mature),"reviewed":int(reviewed),"submitted":int(created)}


def quality(db,start,stop,now,costs):
    reviews = {}
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='assistant_drafts'").fetchone():
        for source,total,ready in db.execute("""
                WITH graded AS (
                    SELECT turn,MIN(created) AS reviewed,MAX(shootable) AS ready
                    FROM assistant_drafts WHERE shootable IS NOT NULL GROUP BY turn
                )
                SELECT CASE json_extract(t.scope,'$.source') WHEN 'demo' THEN 'demo' ELSE 'imported' END,
                       COUNT(*),SUM(ready)
                FROM graded g JOIN assistant_turns t ON t.id=g.turn
                WHERE g.reviewed>=? AND g.reviewed<? GROUP BY 1""",(start,stop)):
            reviews[source]=(total,ready)
    groups = {key:dict(cohort=key,graded=total,shootable=ready,mature=0,delivered=0)
              for key,(total,ready) in reviews.items()}
    for source,total,ready in db.execute("""
            SELECT CASE json_extract(j.spec,'$.source') WHEN 'demo' THEN 'demo' WHEN '' THEN 'other' ELSE 'imported' END,
                COUNT(*),COUNT(DISTINCT CASE WHEN m.state IN ('approved','adopted')
                          AND m.exported BETWEEN j.created AND j.created+86400 THEN m.id END)
            FROM content_jobs j LEFT JOIN content_assets m ON m.owner=j.owner AND m.id=j.output
            WHERE j.created>=? AND j.created<? AND j.created+86400<=?
              AND json_extract(j.spec,'$.kind') IN ('still','motion') GROUP BY 1""",(start,stop,now)):
        group=groups.setdefault(source,dict(cohort=source,graded=0,shootable=0))
        group.update(mature=total,delivered=ready)
    for cost in costs:
        group=groups.setdefault(cost["cohort"],dict(cohort=cost["cohort"],graded=0,shootable=0,mature=0,delivered=0))
        count=cost["qualified"]
        group.update(qualified=count,delivery_cost=(cost["charged_micros"]+count//2)//count if count and not cost["unsettled"] else None)
    for source,wrong,unknown,adopted in db.execute("""
            SELECT CASE COALESCE(json_extract(a.details,'$.source'),'') WHEN 'demo' THEN 'demo'
                     WHEN '' THEN 'other' ELSE 'imported' END,
                   COUNT(DISTINCT CASE WHEN r.reason='mismatch' THEN r.asset END),
                   COUNT(DISTINCT CASE WHEN r.reason='unverified' THEN r.asset END),
                   COUNT(DISTINCT CASE WHEN r.action='adopted' THEN r.asset END)
            FROM content_reviews r JOIN content_assets a ON r.owner=a.owner AND r.asset=a.id
            WHERE r.reviewed>=? AND r.reviewed<? GROUP BY 1""",(start,stop)):
        group=groups.setdefault(source,dict(cohort=source,graded=0,shootable=0,mature=0,delivered=0))
        group.update(mismatch=wrong,unverified=unknown,adopted=adopted)
    return list(groups.values())


def production(db,start,stop):
    """Attribute all attempts to the submit week. Never mistake a reservation for metered spend."""
    rows=db.execute("""
        WITH jobs AS (
          SELECT j.id,j.owner,j.state,j.output,
            CASE json_extract(j.spec,'$.source') WHEN 'demo' THEN 'demo' WHEN '' THEN 'other'
              ELSE 'imported' END AS cohort,
            json_extract(j.spec,'$.provider.reserve') IS NULL AS private
          FROM content_jobs j WHERE j.created>=? AND j.created<?
            AND json_extract(j.spec,'$.kind') IN ('still','motion') AND j.state!='cancelled'
        ), costs AS (
          SELECT j.id,j.owner,j.output,j.cohort,
            SUM(CASE WHEN c.state='metered' THEN c.charged ELSE 0 END) AS charged,
            (j.private OR j.state NOT IN ('done','failed') OR COUNT(c.id)=0
              OR COUNT(c.id)!=COUNT(CASE WHEN c.state='metered' THEN 1 END)) AS incomplete
          FROM jobs j LEFT JOIN cost_attempts a ON a.output=j.id
            LEFT JOIN model_calls c ON c.attempt_id=a.id AND c.owner=j.owner
          GROUP BY j.id
        )
        SELECT cohort,COUNT(*),SUM(charged),SUM(incomplete),
          COUNT(DISTINCT CASE WHEN m.state IN ('approved','adopted') THEN m.id END),
          COUNT(DISTINCT CASE WHEN m.exported IS NOT NULL THEN m.id END),
          COUNT(DISTINCT CASE WHEN m.exported IS NOT NULL AND m.state IN ('approved','adopted') THEN m.id END)
        FROM costs LEFT JOIN content_assets m ON m.id=costs.output AND m.owner=costs.owner
        GROUP BY cohort ORDER BY cohort
    """,(start,stop))
    return [{"cohort":cohort,"jobs":jobs,"charged_micros":charged,"unsettled":unknown,
             "approved":approved,"exported":exported,"qualified":qualified,
             "unit_micros":(charged+approved//2)//approved if approved and not unknown else None}
            for cohort,jobs,charged,unknown,approved,exported,qualified in rows]


def entries(db,start,stop):
    return [{"cohort":origin,"visitors":visitors,"switched":switched,"direct":direct,"board":board}
            for origin,visitors,switched,direct,board in db.execute("""
        SELECT origin,COUNT(*),
          COUNT(CASE WHEN entered<? AND destination='detail' AND switched=1 THEN 1 END),
          COUNT(CASE WHEN entered<? AND destination='detail' AND switched=0 THEN 1 END),
          COUNT(CASE WHEN entered<? AND destination='dashboard' THEN 1 END)
        FROM research_entries WHERE opened>=? AND opened<? GROUP BY origin
    """,(stop,stop,stop,start,stop))]


def creation(db,start,stop,billing_enabled):
    # Session handoff is separate from signed-in workspace counts. Do not link a guest to an account.
    result=[]
    for demo in (True,False):
        args={"start":start,"stop":stop,"demo":demo}
        guests,resumed=db.execute("""
            SELECT COUNT(DISTINCT session),COUNT(DISTINCT CASE WHEN resumed<:stop THEN session END)
            FROM research_previews WHERE guest=1 AND opened>=:start AND opened<:stop AND (source='demo')=:demo
        """,args).fetchone()
        users,submitted,approved,exported=db.execute("""
            WITH products AS (
              SELECT owner,source,market,product,MIN(opened) AS opened FROM research_previews
              WHERE guest=0 AND opened>=:start AND opened<:stop AND (source='demo')=:demo
              GROUP BY owner,source,market,product
            )
            SELECT COUNT(DISTINCT p.owner),COUNT(DISTINCT j.owner),
              COUNT(DISTINCT CASE WHEN m.state IN ('approved','adopted') THEN p.owner END),
              COUNT(DISTINCT CASE WHEN m.state IN ('approved','adopted') AND m.exported<:stop THEN p.owner END)
            FROM products p LEFT JOIN content_jobs j ON p.owner=j.owner AND j.created>=p.opened AND j.created<:stop
              AND json_extract(j.spec,'$.kind') IN ('still','motion')
              AND json_extract(j.spec,'$.source')=p.source AND json_extract(j.spec,'$.market')=p.market
              AND json_extract(j.spec,'$.product')=p.product
            LEFT JOIN content_assets m ON m.owner=j.owner AND j.output=m.id
        """,args).fetchone()
        upgrades=None
        if billing_enabled:
            upgrades=db.execute("""
                SELECT COUNT(DISTINCT p.owner) FROM research_previews p JOIN billing_events b
                  ON p.owner=b.user_id AND b.upgraded=1 AND b.processed_at>=p.opened AND b.processed_at<:stop
                WHERE p.guest=0 AND p.opened>=:start AND p.opened<:stop AND (p.source='demo')=:demo
            """,args).fetchone()[0]
        result.append({"cohort":"demo" if demo else "imported","guests":guests,"resumed":resumed,
                       "previews":users,"submitted":submitted,"approved":approved,"exported":exported,
                       "upgraded":upgrades})
    return result
