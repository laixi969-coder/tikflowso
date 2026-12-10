import os
import sqlite3
import unittest
from datetime import date, datetime, timezone
from unittest.mock import patch
from urllib.parse import urlparse, parse_qs

import billing
import profit_ledger as ledger
from backoffice.profit_report import summarize
import profit_stripe
import workspace as ws


class ProfitTests(unittest.TestCase):
    today = date(2025,3,15)

    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row
        self.addCleanup(self.db.close)
        ws.init(self.db)
        self.db.execute("CREATE TABLE platform_admins(uid INTEGER PRIMARY KEY)")
        billing.init(self.db)
        self.db.executemany("INSERT INTO users(id,email,name,plan) VALUES(?,?,?,?)",[
            (1,"a@example.invalid","Operator","free"),(2,"b@example.invalid","Buyer","pro"),
            (3,"c@example.invalid","Trial","pro"),(4,"d@example.invalid","Idle","team")])
        self.db.execute("INSERT INTO platform_admins VALUES(1)")
        self.db.execute("INSERT INTO billing_customers(user_id,create_key,customer_id) VALUES(2,'fixture','cus_b')")
        self.db.executemany("INSERT OR REPLACE INTO profit_plan_months VALUES(?,'2025-03',?)",[(2,'pro'),(3,'pro'),(4,'team')])
        self.db.commit()

    def read(self, **params):
        if "owner" in params:
            return ledger.detail(self.db,params,self.today)
        period=ledger.period(params.get("month"),self.today)
        return summarize(period,ledger.monthly_facts(self.db,period),params)

    def book(self, action, owner=2, **data):
        with self.db:
            return ledger.save(self.db,{"id":1},{"month":"2025-03","owner":owner,"action":action,**data},self.today)

    def add(self, kind, amount, reference, owner=2):
        return self.book("add",owner,day="2025-03-01",kind=kind,amount=amount,reference=reference)

    def call(self, owner, cost, state="metered"):
        self.db.execute("""INSERT INTO model_calls(owner,month,model,endpoint,charged,reserved,state)
            VALUES(?,'2025-03','m','e',?,?,?)""",(owner,cost,cost,state))
        self.db.commit()

    def test_workspace_and_weighted_plan_margins(self):
        self.add('receipt','100','wire-1')
        self.add('receipt','100','wire-1')  # replay from a lost response
        self.add('refund','20','return-1')
        self.add('labor','12.345678','timesheet')
        self.call(2,7_654_322)
        self.call(3,10_000_000)
        self.call(1,50_000_000)
        result=self.read()
        group=result['groups'][0]
        self.assertEqual((group["customers"],group["net"],group["gross"],group["margin"]),(2,80_000_000,50_000_000,62.5))
        buyer=self.read(owner=2)['customer']
        self.assertEqual((buyer["outcome"],buyer["gross"],buyer["margin"]),('profit',60_000_000,75))
        loss=self.read(outcome="loss")["customers"]
        self.assertEqual([(r["id"],r["gross"],r["margin"]) for r in loss],[(3,-10_000_000,None)])
        self.assertEqual(self.read(outcome="idle",plan='team')["total"],1)
        self.add('external_model','1.5','supplier-model')
        adjusted=self.read(owner=2)['customer']
        self.assertEqual((adjusted["model"],adjusted["direct"]),(9_154_322,12_345_678))
        self.add('refund','115','full-return')
        self.assertIsNone(self.read(owner=2)['customer']['margin'])
        self.assertEqual(self.read(owner=2)['customer']['gross'],-56_500_000)
        self.assertEqual(self.read(q='Buyer',outcome='loss')['total'],1)

    def test_review_stale_changes_void_and_unknown_history(self):
        self.add('receipt','2','off1')
        info=self.read(owner=2)
        self.book('review',through=info['end'],signature=info['customer']['signature'])
        self.assertTrue(self.read(owner=2)['customer']['verified'])
        self.add('storage','1','disk1')
        self.assertFalse(self.read(owner=2)['customer']['verified'])
        with self.assertRaises(ws.RequestError):
            self.book('review',through=info['end'],signature=info['customer']['signature'])
        current=self.read(owner=2)
        item=next(i for i in current["items"] if i["kind"]=="storage")
        with self.assertRaises(LookupError):
            self.book('void',owner=3,entry=item['id'])
        self.book('void',entry=item['id'])
        self.assertEqual(self.read(owner=2)['customer']['direct'],0)
        self.assertFalse(self.read(owner=2)['customer']['verified'])
        with self.assertRaises(ws.RequestError):
            self.add('storage','1','disk1')
        self.call(2,1_000_000,"reserved")
        current=self.read(owner=2)['customer']
        self.assertEqual(current["gross"],2_000_000)
        with self.assertRaises(ws.RequestError):
            self.book('review',through=info['end'],signature=current['signature'])
        for value in ('NaN','1e3','-1','0','0.0000001'):
            with self.assertRaises(ValueError):self.add('receipt',value,'ref')
        with self.assertRaises(ValueError):self.add('receipt','1','ch_x')
        self.assertEqual(self.read(owner=2,month='2025-02')['customer']['plan'],'unknown')
        with self.db:
            ledger.save(self.db,{'id':1},{'owner':2,'month':'2025-02','action':'plan','plan':'team','reference':'contract'},self.today)
        self.assertEqual(self.read(month='2025-02',plan='team')['total'],1)
        self.assertEqual(self.read(month='2025-01',plan='team')['total'],0)
        self.assertEqual(self.read(month='2025-03',plan='team')['total'],1)

    def test_nonreferral_capture_refund_first_replay_history_fx(self):
        def stamp(month):
            return int(datetime(2025,month,2,tzinfo=timezone.utc).timestamp())
        charge=dict(id="ch_b",customer="cus_b",livemode=True,paid=True,captured=True,amount_captured=3000,
                    amount_refunded=500,created=stamp(2),currency="eur",balance_transaction="txn_c")
        refund=dict(id="re_b",charge="ch_b",status="succeeded",amount=500,created=stamp(3),currency="eur")
        def stripe(path):
            url=urlparse(path)
            if url.path=="charges/ch_b": return charge
            if url.path=="balance_transactions/txn_c": return dict(currency="usd",amount=3200,source="ch_b",created=stamp(2))
            if url.path=="refunds": return dict(data=[refund],has_more=False)
            if url.path=="charges":
                self.assertEqual(parse_qs(url.query)['customer'],['cus_b'])
                return dict(data=[charge],has_more=False)
            self.fail(path)
        with patch.dict(os.environ,{'STRIPE_SECRET_KEY':'fixture'}), patch('billing._stripe',side_effect=stripe):
            # No referral or attributable invoice. The normal webhook dispatch must still populate the live ledger.
            e={"id":"evt_refund","type":"refund.created","data":{"object":{"charge":"ch_b"}},"livemode":True}
            billing.apply_event(self.db,{**e,"livemode":False})
            self.assertFalse(self.db.execute("SELECT 1 FROM profit_entries").fetchone())
            billing.apply_event(self.db,e)
            feb=self.read(owner=2,month="2025-02")["customer"]
            self.assertEqual((feb["receipts"],feb["gross"]),(32_000_000,32_000_000))
            mar=self.read(owner=2)
            self.assertEqual((mar["customer"]["outcome"],mar["customer"]["gross"]),('unpriced',None))
            self.book("fx",entry=mar["items"][0]["id"],amount='5.35',reference='statement-1')
            profit_stripe.history(self.db,2,billing._stripe)
            profit_stripe.history(self.db,2,billing._stripe)
            self.assertEqual(self.read(owner=2)['customer']['gross'],-5_350_000)
            self.assertEqual(self.db.execute("SELECT count(*) FROM profit_entries").fetchone()[0],2)
            self.assertTrue(self.read(owner=2)['cash_sync'])
            refund["status"]="pending"
            billing.apply_event(self.db,e)
            self.assertEqual((self.read(owner=2)['customer']['refunds'],self.read(owner=2)['customer']['open_refunds']),(0,1))
            refund["status"]="failed"; charge["amount_refunded"]=0
            billing.apply_event(self.db,e)
            self.assertEqual(self.read(owner=2)['customer']['open_refunds'],0)
            self.assertEqual(self.read(owner=2)['items'][0]['voided_by'],0)
            charge["customer"]="cus_foreign"
            with self.assertRaises(ValueError):profit_stripe.history(self.db,2,billing._stripe)
