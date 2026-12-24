"""Merchant reconciliation, review samples, explicit decision citations and observation windows."""
import json
import sqlite3
import unittest

import analytics
import research_decisions as decisions
import research_usage
import source_reconciliation as checks
import workspace as ws


class SelectionQualityTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.row_factory=sqlite3.Row
        self.db.executescript(analytics.SCHEMA)
        decisions.init(self.db)
        research_usage.init(self.db)
        checks.init(self.db)
        self.scope=dict(source="trial", market="US", date="2026-11-15", days=7)
        self.user={"owner":None,"id":1}

    @staticmethod
    def product(day,ident="cup",**values):
        return {"kind":"products","market":"US","id":ident,"name":ident,"date":f"2026-11-{day:02}",
                "sales":1,"gmv":10,**values}

    def add(self,rows):
        with self.db:
            analytics.import_rows(self.db,rows,self.scope["source"],shared=True)

    def detail(self):
        return analytics.handle(self.db,"/api/detail",{**self.scope,"id":"cup"})

    def test_report_flags_missing_sku_despite_full_day_count_and_recovers(self):
        self.add([self.product(i) for i in range(2,16)]+
                 [self.product(i,"large",sales=99,gmv=990) for i in range(2,15)])
        def overview():
            return analytics.handle(self.db,"/api/overview",self.scope)
        self.assertEqual(overview()["market_checks"]["previous"]["counts"]["unverified"],7)
        manifest=[",".join(checks.FIELDS)]+[f"trial,US,2026-11-{i:02},Shop,2,100,1000" for i in range(2,16)]
        checks.load_file(self.db,"\n".join(manifest).encode())
        result=overview()
        self.assertEqual(result["coverage"]["gmv"],7)
        self.assertEqual(result["previous_coverage"]["gmv"],7)
        self.assertEqual(result["changes"]["gmv"],-14.14)
        self.assertEqual(result["market_checks"]["current"]["exceptions"],[{"date":"2026-11-15","status":"mismatch"}])
        self.assertEqual(result["market_checks"]["previous"]["counts"]["matched"],7)
        self.add([self.product(15,"large",sales=99,gmv=990)])
        self.assertEqual(overview()["market_checks"]["current"]["exceptions"],[])
        self.assertEqual(overview()["changes"]["gmv"],0)

    def test_unrounded_breakout_boundary(self):
        self.add([self.product(i,name,kind="creators",sales=20,followers=150000,gmv=1000 if i<9 else amount)
                  for i in range(2,16) for name,amount in [("low","1149.99"),("edge","1150")]])
        ranking=analytics.handle(self.db,"/api/rankings",{**self.scope,"kind":"creators","segment":"breakout"})
        self.assertEqual([item["id"] for item in ranking["items"]],["edge"])

    def test_detail_keeps_raw_reviews_but_only_counts_selected_questions_and_reports(self):
        reviews=[{"date":"2026-10-01","text":"好用"},{"date":"2026-11-13","text":"会漏水吗？"},
                 {"date":"2026-12-01","text":"喜欢"},{"text":"Mine leaks. Can I return it?"},
                 {"text":"MINE   LEAKS. CAN I RETURN IT?"}]
        self.add([self.product(15,profile={"reviews":reviews})])
        item=self.detail()["item"]
        self.assertEqual(item["profile"]["reviews"],reviews)
        self.assertEqual([r["index"] for r in item["review_samples"]],[2,4])
        self.assertIn("提问",item["review_samples"][0]["zh"])
        self.assertEqual(item["review_sentiment"]["counts"],{"unknown":1,"negative":1})

    def test_explicit_references_revalidate_on_save_and_do_not_change_legacy_evidence(self):
        self.add([self.product(15,refund_units=0,profile={"reviews":[{"text":"会漏水吗？"},{"text":"其他"}]})])
        scope=analytics.scope_for(self.db,self.scope)
        fact=decisions.evidence(self.db,scope,"cup")
        body={**self.scope,"product":"cup","version":fact["version"],"request_key":"legacy","reason":"Follow up"}
        legacy=decisions.save(self.db,self.user,body)
        options=decisions.references(self.db,scope,"cup")
        selected={k:options[k]["version"] for k in ("review:1","refunds","market")}
        cited={**body,"request_key":"cited","references":selected,"plan":{"action":"hold","condition":"Verify returns",
               "demonstration":"lid lock","economics":{"cost":"10.00","other":"0.00"}}}
        record=decisions.save(self.db,self.user,cited)
        original=decisions.read(self.db,self.user,{**record,"saved":"1"})
        self.assertNotIn("会漏水",json.dumps(original,ensure_ascii=False))
        self.assertEqual(set(original["evidence"]["references"]),set(selected))
        self.assertEqual(original["evidence"]["plan"],cited["plan"])
        self.assertEqual(decisions.read(self.db,self.user,{**legacy,"saved":"1"})["evidence"],fact)
        self.add([self.product(15,refund_units=0,profile={"reviews":[{"text":"会漏水吗？"},{"text":"只改未引用"}]})])
        self.assertFalse(decisions.read(self.db,self.user,record)["changed"])
        self.add([self.product(15,refund_units=5,profile={"reviews":[{"text":"不想买"}]})])
        self.assertFalse(decisions.read(self.db,self.user,legacy)["changed"])
        result=decisions.read(self.db,self.user,record)
        self.assertTrue(result["changed"])
        self.assertFalse(result["facts_changed"])
        self.assertEqual({r["metric"] for r in result["changes"]},{"refunds","review:1"})
        refund=next(r for r in result["changes"] if r["metric"]=="refunds")
        self.assertEqual((refund["before"],refund["after"]),(0,5))
        self.assertEqual(decisions.save(self.db,self.user,cited),record)
        for updates in ({"references":{}},{"request_key":"stale"},{"plan":{**cited["plan"],"action":"follow"}}):
            with self.assertRaises(ws.RequestError) as conflict:
                decisions.save(self.db,self.user,{**cited,**updates})
            self.assertEqual(conflict.exception.status,409)
        self.db.commit()
        manifest=",".join(checks.FIELDS)+"\ntrial,US,2026-11-15,Shop,1,1,10"
        checks.load_file(self.db,manifest.encode())
        result=decisions.read(self.db,self.user,record)
        update=next(r for r in result["changes"] if r["metric"]=="market")
        self.assertEqual((update["before"],update["after"]),("unverified","matched"))
        self.assertEqual(decisions.read(self.db,self.user,{**record,"saved":"1"}),original)

    def test_future_and_historical_changes_remain_separate(self):
        self.add([self.product(14),self.product(15,sales=0,gmv=0)])
        body={**self.scope,"product":"cup","version":decisions.evidence(self.db,analytics.scope_for(self.db,self.scope),"cup")["version"],
              "request_key":"first","reason":"need more days"}
        key=decisions.save(self.db,self.user,body)
        self.db.execute("UPDATE research_decisions SET created=created-86400")
        self.add([self.product(16),self.product(22),self.product(23)])
        later=decisions.read(self.db,self.user,{**key,"observe":"1"})
        self.assertEqual((later["start_date"],later["date"],later["current"]["covered_days"]),("2026-11-16","2026-11-22",2))
        self.assertIsNone(self.db.execute("SELECT reviewed FROM research_decisions").fetchone()[0])
        self.assertFalse(decisions.read(self.db,self.user,key)["changed"])
        self.add([self.product(13,sales=0,gmv=0),self.product(15)])
        self.db.execute("DELETE FROM analytics_daily WHERE date='2026-11-14'")
        changes=decisions.read(self.db,self.user,key)["changes"]
        self.assertEqual([(r["date"],r["added"],r["removed"]) for r in changes],
                         [("2026-11-13",True,False),("2026-11-14",False,True),("2026-11-15",False,False)])
        self.assertEqual(changes[0]["after"]["sales"],0)
        self.assertEqual(decisions.read(self.db,self.user,{**key,"observe":"1"})["previous"],later["previous"])
        with self.assertRaises(LookupError):
            decisions.read(self.db,{"owner":None,"id":2},{**key,"observe":"1"})

    def test_publications_require_authorization_and_recheck_asset_and_source_rights(self):
        from remake import content_store
        self.db.execute("PRAGMA foreign_keys=ON")
        ws.init(self.db)
        self.db.executescript(content_store.SCHEMA)
        self.db.execute("INSERT INTO users(id,name,email) VALUES(1,'Owner','owner@example.test')")
        self.db.execute("INSERT INTO users(id,name,email,owner) VALUES(2,'Peer','peer@example.test',1)")
        self.user=ws.get_user(self.db,1)
        self.add([self.product(15)])
        version=decisions.evidence(self.db,analytics.scope_for(self.db,self.scope),"cup")["version"]
        body={**self.scope,"product":"cup","version":version,"request_key":"first","reason":"Review"}
        key=decisions.save(self.db,self.user,body)
        details={**self.scope,"product":"cup","decision_id":key["id"],"decision_version":version}
        self.db.execute("INSERT INTO content_blobs VALUES(1,'hash',x'00')")
        def asset(name,actor=1,market="US",rights="export",**updates):
            self.db.execute("""INSERT INTO content_assets VALUES(?,1,?,'hash','image/png','photo',?,'blue',
                ?,'','approved',?,'[]',1,NULL)""",(name,actor,market,rights,json.dumps({**details,**updates})))
        asset("valid")
        asset("peer",actor=2)
        asset("wrong-country",market="GB")
        asset("other-source",source="demo")
        asset("other-product",product="other")
        asset("wrong-days",days=14)
        asset("wrong-decision",decision_id=key["id"]+1)
        asset("wrong-version",decision_version="other")
        asset("not-for-export",rights="generate")
        options=decisions.publications(self.db,self.user,key)
        self.assertEqual([a["id"] for a in options["assets"]],["valid"])
        record={**key,"request_key":"pilot","authorized":True,"asset_id":"valid","decision_version":version,
                "platform":"Store","reference":"post-001","version":"v2","published":"2026-11-16","cost":"4.21","orders":0}
        def record_with(**changes):
            return decisions.publications(self.db,self.user,{**record,**changes},write=True)
        for changes in ({"authorized":False},{"cost":"2.001"},{"clicks":-1},{"asset_id":[]},{"published":"invalid"}):
            with self.assertRaises(ValueError):
                record_with(**changes)
        with self.assertRaises(ws.RequestError):
            record_with(asset_id="peer")
        first=record_with()
        self.assertEqual(record_with(),first)
        self.assertIsNone(first["items"][0]["clicks"])
        self.assertEqual(first["items"][0]["orders"],0)
        self.assertEqual(decisions.publications(self.db,ws.get_user(self.db,2),key)["items"],[])
        self.db.execute("UPDATE content_assets SET rights='revoked' WHERE id='valid'")
        self.assertEqual(decisions.publications(self.db,self.user,key)["items"],[])
        with self.assertRaises(ws.RequestError):
            record_with()
        analytics.source_policy.set_access(self.db,"trial")
        with self.assertRaises(LookupError):
            decisions.publications(self.db,self.user,key)
        self.db.execute("DELETE FROM research_decisions")
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM decision_publications").fetchone()[0],0)
