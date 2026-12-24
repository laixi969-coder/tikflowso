"""Cross-midnight research events retain the run and the item that actually qualified."""
from contextlib import closing
from datetime import datetime, timezone
import sqlite3
import unittest

import json
from unittest.mock import patch

import billing
import workspace
from remake import content_store
import research_decisions
import research_usage


def init(db):
    research_usage.init(db)
    research_decisions.init(db)
    workspace.init(db)
    billing.init(db)
    db.executescript(content_store.SCHEMA)


class ResearchMidnightTests(unittest.TestCase):
    def test_reopening_list_or_viewing_a_different_item_after_midnight(self):
        monday = int(datetime(2026,11,16,tzinfo=timezone.utc).timestamp())
        scope = {"source":"pilot","market":"US","date":"2026-11-11","days":7}
        with closing(sqlite3.connect(":memory:")) as db:
            init(db)
            def log(owner, seconds, action, item=""):
                research_usage.record(db,owner,scope,action,item,monday+seconds)
            for owner,action in ((1,"save"),(2,"export"),(3,"save")):
                log(owner,-20,"list")
                log(owner,-10,"detail","A")
                log(owner,1,"list")
                if owner!=2:log(owner,2,"detail","B")
                log(owner,3,action,"missing" if owner==3 else "A")
            sunday = research_usage.weekly(db,"2026-11-15")["items"][1]
            self.assertEqual((sunday["first_starts"],sunday["within_300s"]),(3,2))
            current = research_usage.weekly(db,"2026-11-16")["items"][1]
            self.assertEqual((current["first_starts"],current["first_completed"]),(0,2))

    def test_distinct_decisions_mature_reviews_and_production_cost(self):
        start=int(datetime(2026,11,16,tzinfo=timezone.utc).timestamp())
        scope={"source":"pilot","market":"US","date":"2026-11-11","days":7}
        with closing(sqlite3.connect(":memory:")) as db:
            init(db)
            for owner in (1,2,3,4):
                research_usage.record(db,owner,scope,"list",moment=start)
                research_usage.record(db,owner,scope,"detail","A",start+5)
                research_usage.record(db,owner,scope,"save","A",start+10)
            # Prior favorites must neither count as decisions nor prevent recording a later one.
            research_usage.record(db,1,scope,"detail","B",start+30)
            research_usage.record(db,1,scope,"decision","B",start+300)
            research_usage.record(db,2,scope,"decision","A",start+301)
            research_usage.record(db,3,scope,"decision","B",start+120)
            research_usage.record(db,4,{**scope,"days":1},"decision","A",start+15)
            for owner,delta in ((1,86400),(2,604801),(3,None)):
                db.execute("""INSERT INTO research_decisions(owner,author,request_key,source,created,reason,evidence,reviewed)
                    VALUES(?,1,'key','pilot',?,'reason',?,?)""",(owner,start+300,
                    json.dumps({**scope,"product":"B"}),start+300+delta if delta else None))
            def job(key,owner,stamp,**changes):
                spec={**scope,"product":"B","kind":"still","provider":{"reserve":70},**changes}
                db.execute("""INSERT INTO content_jobs(id,owner,actor,quote,spec,state,output,created)
                    VALUES(?,?,1,'q',?,'done',?,?)""",(key,owner,json.dumps(spec),key,start+stamp))
            job("ok",1,310)
            job("early",2,10)
            job("wrong",3,370,market="CA")
            job("demo",1,311,source="demo",provider={"reserve":None})
            db.execute("""INSERT INTO content_assets VALUES(
                'ok',1,1,'hash','image/png','ok','US','item','export','','approved','{}','[]',?,?)""",(start+320,start+325))
            for i,(key,owner,charge) in enumerate([("ok",1,10),("ok",1,40),("early",2,20),("wrong",3,20)],1):
                db.execute("INSERT INTO cost_attempts VALUES(?,?,'still',0,?,NULL)",(i,key,"failed" if i==1 else "succeeded"))
                db.execute("""INSERT INTO model_calls(owner,month,model,endpoint,charged,reserved,state,attempt_id)
                    VALUES(?,'2026-11','model','test',?,70,'metered',?)""",(owner,charge,i))
            for i,reason in enumerate(("mismatch","unverified","mismatch",None)):
                db.execute("""INSERT INTO content_reviews(id,asset,owner,actor,reviewed,action,reason,checks,note,digest)
                          VALUES(?,'ok',1,1,?,?,?,'{}','','hash')""",(str(i),start+321+i,
                          "rejected" if reason else "adopted",reason))
            def week(seconds):
                with patch("research_usage.time.time",return_value=start+seconds):
                    return research_usage.weekly(db,"2026-11-16",billing_enabled=True)
            with patch("research_usage.time.time",return_value=start+301):
                research_usage.preview(db,1,1,"same",False,scope,"B")
                research_usage.preview(db,1,1,"same",False,scope,"B")
                research_usage.preview(db,2,2,"two",False,scope,"B")
            db.execute("INSERT INTO billing_events VALUES ('later',1,?,1)",(start+330,))
            db.execute("INSERT INTO billing_events VALUES ('prior',2,?,1)",(start+290,))
            self.assertEqual(week(604800)["outcomes"][1]["mature"],0)
            report=week(604800+301)
            self.assertEqual(report["outcomes"][1],dict(cohort="imported",starts=4,decided=1,median_seconds=300.5,owners=3,mature=3,reviewed=1,submitted=1))
            self.assertEqual(report["items"][1]["within_300s"],4)
            self.assertEqual(report["creation"][1],dict(cohort="imported",guests=0,resumed=0,previews=2,
                             submitted=1,approved=1,exported=1,upgraded=1))
            reviewed=next(r for r in report["quality"] if r["cohort"]=="other")
            self.assertEqual((reviewed["mismatch"],reviewed["unverified"],reviewed["adopted"]),(1,1,1))
            demo,imported=report["production"]
            self.assertIsNone(demo["unit_micros"])
            self.assertEqual(imported,dict(cohort="imported",jobs=3,charged_micros=90,unsettled=0,approved=1,exported=1,qualified=1,unit_micros=90))
            quality=next(r for r in report["quality"] if r["cohort"]=="imported")
            self.assertEqual((quality["mature"],quality["delivered"],quality["delivery_cost"]),(3,1,90))
            db.execute("UPDATE model_calls SET state='reserved' WHERE attempt_id=1")
            result=week(604800+301)["production"][1]
            self.assertEqual((result["charged_micros"],result["unsettled"],result["unit_micros"]),(80,1,None))
