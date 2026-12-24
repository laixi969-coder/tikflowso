import json
import os
from pathlib import Path
import sqlite3
import stat
import tempfile
import threading
import time
import unittest
from datetime import date
from unittest.mock import patch

import account_security
import analytics
import control_settings
import admin_dashboard
import customer_operations
import platform_admin as admin
import research_usage
import prompts
import studio
import vision
import workspace


class PlatformAdministrationTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path=Path(temp.name)/"test.sqlite3"
        cfg=patch.object(control_settings,"FILE",self.path.with_suffix(".providers.json"))
        cfg.start()
        self.addCleanup(cfg.stop)
        env=patch.dict(os.environ,{"TIKFLOWSO_TRUST_LOCAL_MODEL":"1","TIKFLOWSO_MODEL_URL":"http://127.0.0.1:9123/test","TIKFLOWSO_VISION_PROVIDER":"bailian","DASHSCOPE_API_KEY":"env-fixture"},clear=True)
        env.start()
        self.addCleanup(env.stop)
        self.db=sqlite3.connect(self.path)
        self.db.row_factory=sqlite3.Row
        self.addCleanup(self.db.close)
        with self.db:
            workspace.init(self.db)
            admin.init(self.db,self.path)
            self.db.execute("INSERT INTO users(id,email,name) VALUES(1,'a@example.invalid','test')")
        self.user=workspace.get_user(self.db,1)

    def test_customer_activity_movement_and_cost_drilldown(self):
        db = self.db
        research_usage.init(db)
        db.execute("INSERT INTO platform_admins VALUES(1)")
        db.executemany("INSERT INTO users(id,name,email,plan,owner,registered_day) VALUES(?,?,?,?,?,?)",[
            (2,'Old','old@test.invalid','team',None,None),(3,'New','new@test.invalid','free',None,'2026-01-02'),
            (4,'Quiet','quiet@test.invalid','pro',None,None),(5,'Member','member@test.invalid','free',2,None),
            (6,'Guest',None,'free',None,None),(7,'Later','later@test.invalid','free',None,'2026-02-01'),
            (8,'New active','active@test.invalid','free',None,'2026-01-03')])
        db.executemany("INSERT INTO research_days VALUES(?,?,?)",[(2,'imported','2025-12-28'),(2,'demo','2026-01-02'),
            (4,'imported','2025-12-28'),(3,'demo','2026-01-02'),(5,'imported','2026-01-02'),(8,'imported','2026-01-04')])
        db.executemany("INSERT INTO cost_outputs(id,owner,kind,completed_month) VALUES(?,?,?,'2026-01')",
                       [('v1',2,'film'),('r1',2,'research')])
        db.executemany("""INSERT INTO model_calls(owner,month,model,endpoint,charged,reserved,state)
                       VALUES(?,?,?,'test',?,1000,?)""",[(2,'2025-12','A',20,'metered'),(2,'2026-01','A',70,'metered'),
                         (2,'2026-01','B',30,'reserved'),(1,'2026-01','admin',900,'metered')])
        attempt=db.execute("""INSERT INTO cost_attempts(output,stage,retry,state,finished_month)
                           VALUES('v1','render',0,'succeeded','2026-01')""").lastrowid
        db.execute("UPDATE model_calls SET attempt_id=? WHERE owner=2 AND model='A'",(attempt,))
        today=date(2026,1,12)
        report=lambda **params: customer_operations.report(db,params,today=today)
        result=report()
        sums=lambda k:sum(r[k] for r in result['groups'])
        self.assertEqual((sums('customers'),sums('registered'),sums('activated'),sums('active')), (4,2,1,2))
        self.assertEqual((sums('retained'),sums('prior_active'),sums('metered'),sums('pending')), (1,2,70,30))
        for segment,ids in [('open',[2,3,4]),('not_returned',[4]),('onboarding',[3]),('increased',[2]),('pending',[2])]:
            self.assertEqual([r['id'] for r in report(segment=segment)['customers']],ids)
        self.assertEqual(report(q='#2',plan='team')['matched'],1)
        self.assertEqual(report(q='Old',plan='free')['matched'],0)
        profile=report(owner=2)
        self.assertEqual((profile['customer']['days'],profile['customer']['films'],profile['customer']['answers']),(0,1,1))
        self.assertEqual([(m['model'],m['metered'],m['previous'],m['pending']) for m in profile['models']],
                         [('A',70,20,0),('B',0,0,30)])
        self.assertEqual(profile['budget'],25_000_000)
        self.assertEqual([(u['kind'],u['settled'],u['average']) for u in profile['units']],[('film',1,90)])
        self.assertEqual(report(owner=8)['units'],[])
        self.assertIsNone(report(owner=2,month='2025-12')['budget'])
        pricing = self.path.with_suffix('.rates.json')
        with patch.dict(os.environ,{'TIKFLOWSO_MODEL_PRICING':str(pricing)}):
            for limit,flag in [('0.000125',1),('0.000126',0),('0',1),('bad',0)]:
                pricing.write_text(json.dumps({'workspace_month_usd':25,'workspace_limits':{'2':limit}}))
                self.assertEqual(report(segment='budget')['matched'],flag)
            self.assertEqual(report(month='2025-12',segment='budget')['matched'],0)
        for owner in (1,5,6,7):
            with self.assertRaises(LookupError):report(owner=owner)
        with self.assertRaises(ValueError):report(segment='unknown')
        log=dict(owner=2,month='2026-01',handled=True,note='Reviewed',revision=0)
        with patch.object(customer_operations,'reporting_dates',return_value=('2026-01','2026-01',date(2026,1,1),today)):
            customer_operations.save_followup(db,self.user,log)
            with self.assertRaises(workspace.RequestError):customer_operations.save_followup(db,self.user,log)
            customer_operations.save_followup(db,self.user,{**log,'revision':1,'note':'Resolved'})
        self.assertEqual(report(owner=2)['followup']['note'],'Resolved')
        self.assertEqual(report(segment='open')['matched'],2)
        self.assertEqual(report(segment='handled')['matched'],1)
        self.assertIsNone(report(owner=2,month='2025-12')['followup'])

    def test_dashboard_ranks_metered_spend_separately_from_unsettled_reserves(self):
        research_usage.init(self.db)
        self.db.executemany("""INSERT INTO model_calls
            (owner,month,model,endpoint,charged,reserved,input_tokens,output_tokens,state)
            VALUES (?,?,?,'private-endpoint',?,?,?,?,?)""", [
            (1,'2026-01','frequent',4,250,6,2,'metered'),
            (1,'2026-01','frequent',5,250,7,3,'metered'),
            (2,'2026-01','expensive',20,250,8,1,'metered'),
            (2,'2026-01','pending',400,400,None,None,'reserved'),
            (2,'2025-07','outside trend',100,250,8,1,'metered'),
            (2,'2025-12','historical',33,250,9,2,'metered')])
        self.db.executemany("INSERT INTO research_days VALUES(?,?,?)", [
            (1,'demo','2026-01-01'),(1,'imported','2026-01-01'),(2,'demo','2026-01-02')])
        self.db.executemany("""INSERT INTO cloud_jobs(kind,provider,model,revision,actor,created,status)
            VALUES('probe','atlas','test',1,1,unixepoch(?),'passed')""",
            [('2025-12-31',),('2026-01-01',),('2026-02-01',)])
        today = date(2026,1,15)
        report = admin_dashboard.report(self.db,today=today)
        self.assertEqual([r['month'] for r in report['trend']], [
            '2025-08','2025-09','2025-10','2025-11','2025-12','2026-01'])
        self.assertEqual(report['trend'][0]['metered'],0)
        self.assertEqual(report['trend'][-1], dict(month='2026-01',calls=4,metered_calls=3,
                         metered=29,pending=400,input_tokens=21,output_tokens=6))
        self.assertEqual(report['budget'],100_000_000)
        self.assertEqual(report['active'],2)
        self.assertEqual(len(report['activity']),15)
        self.assertEqual(report['activity'][0],dict(day='2026-01-01',demo=1,imported=1))
        self.assertEqual(report['jobs'],{'passed':1})
        self.assertNotIn('private-endpoint',json.dumps(report))
        for metric,top in [('metered','expensive'),('pending','pending'),('calls','frequent'),('tokens','frequent')]:
            self.assertEqual(admin_dashboard.report(self.db,rank_by=metric,today=today)['models'][0]['name'],top)
        self.assertEqual(report['workspaces'][0]['name'],2)
        historical = admin_dashboard.report(self.db,'2025-12',today=today)
        self.assertIsNone(historical['budget'])
        self.assertEqual(historical['trend'][-1]['metered'],33)
        with self.assertRaises(ValueError):admin_dashboard.report(self.db,'2026-02',today=today)
        with self.assertRaises(ValueError):admin_dashboard.report(self.db,rank_by='unknown',today=today)

    def test_output_costs_count_outputs_once_and_exclude_partial_samples_from_means(self):
        db = self.db
        for output in ('complete','partial'):
            db.execute("INSERT INTO cost_outputs(id,kind,completed_month) VALUES(?,'film','2026-02')",(output,))
        db.executemany("""INSERT INTO cost_attempts(id,output,stage,retry,state,finished_month)
                       VALUES(?,?,'render',?,?,?)""", [
            (1,'complete',0,'failed','2026-01'),(2,'complete',1,'succeeded','2026-02'),
            (3,'partial',0,'succeeded','2026-02')])
        db.executemany("""INSERT INTO model_calls(owner,month,model,endpoint,charged,reserved,state,attempt_id)
                       VALUES(1,?,?,'fixture',?,1000,?,?)""", [
            ('2026-01','video',20,'metered',1),('2026-02','video',80,'metered',2),
            ('2026-02','audio',40,'metered',2),('2026-02','audio',60,'metered',3),
            ('2026-02','video',1000,'reserved',3),('2026-02','legacy',95,'metered',None)])
        report = admin_dashboard.output_costs(db,'2026-02')
        units = {r['model']:r for r in report['units']}
        self.assertEqual(set(units), {None,'video','audio'})
        self.assertEqual((units[None]['outputs'],units[None]['settled'],units[None]['average']), (2,1,140))
        self.assertEqual((units[None]['metered'],units[None]['pending']),(200,1000))
        self.assertEqual((units['video']['settled'],units['video']['average']),(1,100))
        self.assertEqual((units['audio']['settled'],units['audio']['average']),(2,50))
        total = next(r for r in report['attempts'] if r['model'] is None)
        self.assertEqual((total['attempts'],total['state'],total['metered']),(1,'succeeded',120))
        self.assertEqual(admin_dashboard.output_costs(db,'2026-01')['units'],[])

    def test_secret_precedence_snapshot_replacement_and_restart(self):
        old=control_settings.read()
        admin.save({"provider":"bailian","model":"vision-v2","key":"new-fixture","activate":True,"revision":0},self.path)
        self.assertEqual(vision.credential(),"new-fixture")
        self.assertEqual(stat.S_IMODE(control_settings.FILE.stat().st_mode),0o600)
        self.assertNotIn("new-fixture",json.dumps(admin.state(self.path)))
        with control_settings.pin(old):
            self.assertEqual(vision.credential(),"env-fixture")
        admin.save({"provider":"bailian","model":"vision-v3","key":"","revision":1},self.path)
        self.assertEqual(vision.credential(),"new-fixture")
        admin.save({"provider":"bailian","model":"vision-v3","clear_key":True,"revision":2},self.path)
        self.assertEqual(vision.credential(),"")
        with self.assertRaises(workspace.RequestError):
            admin.launch(self.db,None,self.path,self.user,{"provider":"bailian","revision":3,"kind":"acceptance"})

    def test_simultaneous_edit_has_one_winner_and_prompt_can_reset(self):
        barrier=threading.Barrier(2)
        statuses=[]
        def save(text):
            barrier.wait()
            try:
                admin.save_prompt({"revision":0,"name":"ideas","text":text})
                statuses.append(200)
            except workspace.RequestError as exc:statuses.append(exc.status)
        threads=[threading.Thread(target=save,args=(name,)) for name in ("first","second")]
        for thread in threads:thread.start()
        for thread in threads:thread.join()
        self.assertEqual(sorted(statuses),[200,409])
        self.assertIn(prompts.instruction("ideas"),("first","second"))
        admin.save_prompt({"revision":1,"name":"ideas","reset":True})
        self.assertEqual(prompts.instruction("ideas"),prompts.LIBRARY["ideas"][1])

    def test_bootstrap_and_interrupted_job_recovery(self):
        token=admin.setup_path(self.path)
        self.assertEqual(stat.S_IMODE(token.stat().st_mode),0o600)
        with self.assertRaises(workspace.RequestError):admin.require(self.db,self.user)
        code=token.read_text()
        with self.db:
            session = workspace.issue_session(self.db, 1, audience="operations")
        admin.claim(self.db,self.user,self.path,code,session_token=session)
        admin.require(self.db,self.user)
        self.assertFalse(token.exists())
        with self.db:
            verified = workspace.issue_session(self.db, 1, audience="operations", assured=True)
        with self.assertRaises(workspace.RequestError), self.db:
            admin.claim(self.db,self.user,self.path,code,session_token=verified)
        with self.db:
            self.db.execute("INSERT INTO cloud_jobs(kind,provider,model,revision,actor,created,status,worker_pid) VALUES('probe','atlas','test',0,1,0,'running',?)",(os.getpid(),))
            admin.init(self.db,self.path)
        self.assertEqual(admin.jobs(self.db)[0]["status"],"interrupted")
        self.assertFalse(token.exists())

    def test_admin_commands_require_current_verified_operations_session(self):
        with self.db:
            enrollment = workspace.issue_session(self.db, 1, audience="operations")
            product = workspace.issue_session(self.db, 1)
            no_role = workspace.issue_session(self.db, 1, audience="operations", assured=True)
        with self.assertRaises(workspace.RequestError):
            admin.require_session(self.db, self.user, no_role)
        code = admin.setup_path(self.path).read_text()
        with self.assertRaises(workspace.RequestError), self.db:
            admin.claim(self.db, self.user, self.path, code, session_token=product)
        admin.claim(self.db, self.user, self.path, code, session_token=enrollment)
        with self.db:
            unverified = workspace.issue_session(self.db, 1, audience="operations")
            product = workspace.issue_session(self.db, 1, assured=True)
            verified = workspace.issue_session(self.db, 1, audience="operations", assured=True)
        for token in (enrollment, unverified, product):
            with self.assertRaises(workspace.RequestError):
                admin.require_session(self.db, self.user, token)
        admin.require_session(self.db, self.user, verified)
        with self.db:
            account_security.revoke_sessions(self.db, 1)
        with self.assertRaises(workspace.RequestError):
            admin.require_session(self.db, self.user, verified)

    def test_directory_rejects_text_only_and_accepts_private_deployment(self):
        directory=admin.directory(self.path)
        directory.mkdir()
        (directory/"openrouter.json").write_text(json.dumps({"base_url":vision.profile("openrouter")["base"],
                        "entries":[{"id":"text-model","inputs":["text"]}]}))
        with self.assertRaises(ValueError):
            admin.save({"provider":"openrouter","model":"text-model","revision":0},self.path)
        admin.save({"provider":"volcengine","model":"ep-private","revision":0,"activate":True},self.path)
        self.assertEqual(vision.model(),"ep-private")

    def test_each_text_tool_uses_its_own_saved_instruction(self):
        analytics.init(self.db)
        tasks=("agent","ideas","promotion","title","product_title","outreach","extract")
        with patch.dict(os.environ,{"TIKFLOWSO_MODEL":"fixture-text"}), patch.object(studio,"model_configured",return_value=True), \
             patch.object(studio,"research",return_value=("查询记录",[])), \
             patch.object(studio,"infer",return_value="生成结果") as infer:
            for revision,task in enumerate(tasks):
                with self.subTest(task=task):
                    instruction="该任务专用指令 "+task
                    admin.save_prompt({"revision":revision,"name":task,"text":instruction})
                    result=studio.generate(self.db,{"tool":task,"text":"商品素材"})
                    system,brief,images=infer.call_args.args
                    self.assertIn(instruction,system)
                    self.assertIn("商品素材",brief)
                    self.assertEqual(images,[])
                    self.assertEqual(result["result"],"生成结果")
                    if task=="agent":
                        self.assertIn("查询记录",brief)

    def test_failed_sample_keeps_remaining_results_and_expected_outcome(self):
        def run_sample(case):
            if case=="zh":
                raise ValueError("接口拒绝样例")
            return case!="en",{"result":"样例输出"}

        with patch.object(admin,"sample",side_effect=run_sample):
            admin.launch(self.db,lambda:sqlite3.connect(self.path),self.path,self.user,
                         {"kind":"acceptance","revision":0,"provider":"bailian"})
            deadline=time.monotonic()+5
            while time.monotonic()<deadline:
                report=admin.jobs(self.db)[0]
                if report["status"]!="running":
                    break
                time.sleep(.01)
        self.assertEqual(report["status"],"failed")
        en,zh,empty,video=report["results"]
        self.assertFalse(en["passed"])
        self.assertEqual(en["expected"],admin.SAMPLE_EXPECTATIONS["en"])
        self.assertEqual(zh["error"],"接口拒绝样例")
        self.assertTrue(empty["passed"] and video["passed"])
