"""Personal, versioned script handoff from a deliberately selected research cue."""
import json
import sqlite3
import unittest
from unittest.mock import patch

import analytics
import assistant_chats as chats
import research_decisions
import research_skills
import source_policy
import server
import studio
import workspace as ws


class ScriptHandoff(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db = sqlite3.connect(":memory:")
        cls.db.row_factory = sqlite3.Row
        cls.db.execute("PRAGMA foreign_keys=ON")
        for init in (analytics.init,ws.init,chats.init,research_decisions.init):
            init(cls.db)
        cls.db.execute("INSERT INTO users(id,name,email) VALUES(1,'Writer','writer@example.test')")
        cls.db.execute("INSERT INTO users(id,name,email,owner) VALUES(2,'Peer','peer@example.test',1)")
        cls.writer, cls.peer = (ws.get_user(cls.db,i) for i in (1,2))
        cls.scope = dict(source="handoff",market="GB",date="2026-11-15",days=7)
        product = dict(kind="products",id="bag",name="通勤背包",market="GB",date=cls.scope["date"],
                       sales=100,gmv=1000,profile={"reviews":[{"text":"希望单手拿门卡，早上还得拎早餐。"}]})
        analytics.import_rows(cls.db,[product],cls.scope["source"],owner=1)
        cls.db.commit()

    @classmethod
    def tearDownClass(cls):
        cls.db.close()

    def setUp(self):
        self.addCleanup(self.db.rollback)
        self.enterContext(patch.object(studio,"model_configured",return_value=False))

    def ask(self, skill, **options):
        return chats.answer(self.db,self.writer,{**self.scope,"skill":skill,"focus":"bag","exact":True,
                            "text":research_skills.SKILLS[skill][-2],**options})

    def cue(self, **options):
        answer = self.ask("opportunity",comments="希望周五前收到，明天发货能送到吗？内部留言",**options)
        self.assertIn("周五",answer["cue"]["text"])
        return {"chat":answer["chat"], "cue_turn":answer["turn"]}

    def test_chosen_cue_survives_reopen_without_leaking_the_private_comment(self):
        link = self.cue()
        self.assertIn("门卡",self.ask("video_script",chat=link["chat"])["draft"])
        prior = chats.history(self.db,self.writer,link["chat"])["turns"][0]
        self.assertEqual(prior["turn"],link["cue_turn"])
        script = self.ask("video_script",**link)
        self.assertIn("预计送达",script["draft"])
        self.assertNotIn("内部留言",script["draft"])
        self.assertNotIn("门卡",script["draft"])
        self.assertEqual(self.ask("video_script",language="en-US",**link)["locale"],"en-US")
        for bad in ({"focus":"x"},{"days":1},{"date":"2026-11-14"}):
            with self.assertRaises(ws.RequestError):
                self.ask("video_script",**link,**bad)
        with self.assertRaises(ValueError):
            self.ask("video_script",**link,comments="换一条")
        with self.assertRaises(LookupError):
            self.ask("video_script",chat=self.cue()["chat"],cue_turn=link["cue_turn"])

    def test_only_saved_contiguous_dialogue_can_be_shared_as_captions(self):
        script = self.ask("video_script", **self.cue())
        target = dict(chat=script["chat"], turn=script["turn"])
        original = "0–3 秒｜内部机位说明｜「到得了吗？」\n3–7 秒｜显示日期｜「先看看预计送达日。」"
        chats.save_draft(self.db,self.writer,{**target,"revision":0,"draft":original})
        draft = chats.draft(self.db,self.writer,{**target,"revision":1})
        cues = draft["timeline"]
        self.assertEqual(cues,[dict(start=0,end=3,text="到得了吗？"),dict(start=3,end=7,text="先看看预计送达日。")])
        item = dict(**self.scope, kind="sequence", product="bag", language="zh-CN", timeline=cues,
                    script_chat=target["chat"], script_turn=target["turn"], script_revision=1)
        server.validate_content_links(self.db,self.writer,"quotes",{"items":[item]})
        for bad in (dict(item, timeline=cues[::-1]), dict(item, kind="still"), {"timeline":cues}):
            with self.assertRaises((ValueError,ws.RequestError)):
                server.validate_content_links(self.db,self.writer,"quotes",{"items":[bad]})
        with self.assertRaises(LookupError):
            server.validate_content_links(self.db,self.peer,"quotes",{"items":[item]})
        for revision, edited in enumerate((original.replace("3–7","4–7"),original.replace("3–7","2–7"),
                                           original.replace("到得了吗", "超长口播"*10), "私密自由稿"), 1):
            chats.save_draft(self.db,self.writer,{**target,"revision":revision,"draft":edited})
            self.assertEqual(chats.draft(self.db,self.writer,{**target,"revision":revision+1})["timeline"],[])

    def test_reusing_a_private_cue_requires_both_grants_to_call_the_model(self):
        link = self.cue()
        for comments,history in ((False,True),(True,False),(False,False)):
            with patch.object(studio,"model_configured",return_value=True), \
                 patch.object(studio,"destination",return_value="mock"), \
                 patch.object(studio.model_spend,"policy",return_value=dict(comments=comments,history=history)), \
                 patch.object(studio,"infer") as infer:
                self.assertIn("预计送达",self.ask("video_script",**link)["draft"])
                infer.assert_not_called()

    def test_save_is_retryable_private_versioned_and_deleted_with_chat(self):
        script = self.ask("video_script",**self.cue())
        target = dict(chat=script["chat"],turn=script["turn"])
        first = dict(**target,revision=0,draft="配送地区和预计送达日期同框。",shootable=False)
        one = chats.save_draft(self.db,self.writer,first)
        self.assertEqual(chats.save_draft(self.db,self.writer,first),one)
        two = chats.save_draft(self.db,self.writer,{**first,"draft":"改为固定机位。","revision":1})
        self.assertEqual(two["revision"],2)
        stored = chats.history(self.db,self.writer,script["chat"])["turns"][-1]
        self.assertEqual((stored["draft"],stored["shootable"]),(two["draft"],False))
        handoff = chats.draft(self.db,self.writer,{**target,"revision":"1"})
        self.assertEqual(handoff["draft"],first["draft"])
        self.assertEqual(handoff["scope"],self.scope)
        self.assertNotIn("内部留言",json.dumps(handoff,ensure_ascii=False))
        with self.assertRaises(ws.RequestError):
            chats.save_draft(self.db,self.writer,first)
        with self.assertRaises(ws.RequestError):
            chats.save_draft(self.db,self.writer,{**first,"revision":2,"shootable":True})
        with self.assertRaises(ws.RequestError):
            chats.draft(self.db,self.writer,{**one,"product_id":"another-bag"})
        with self.assertRaises(LookupError):
            chats.draft(self.db,self.peer,one)
        with self.assertRaises(LookupError):
            chats.save_draft(self.db,self.peer,first)
        chats.remove(self.db,self.writer,target["chat"])
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM assistant_drafts").fetchone()[0],0)
        self.ask("video_script")
        with self.assertRaises(LookupError):
            chats.draft(self.db,self.writer,one)

    def test_original_decision_is_validated_then_bound_through_script_and_handoff(self):
        evidence = {**self.scope,"product":"bag","version":"original"}
        self.db.execute("""INSERT INTO research_decisions(owner,author,request_key,source,created,reason,evidence)
            VALUES(1,1,'demo','handoff',0,'private',?)""",(json.dumps(evidence),))
        decision = {"decision_id":1, "decision_version":"original"}
        with self.assertRaises(ws.RequestError):
            self.cue(**{**decision,"decision_version":"stale"})
        script = self.ask("video_script",**self.cue(**decision))
        saved = chats.save_draft(self.db,self.writer,dict(chat=script["chat"],turn=script["turn"],
                                                       draft="核验时间",revision=0))
        handoff = chats.draft(self.db,self.writer,saved)
        self.assertEqual({k:handoff[k] for k in decision},decision)
        source_policy.set_access(self.db,self.scope["source"])
        with self.assertRaises(LookupError):
            chats.draft(self.db,self.writer,saved)
        with self.assertRaises(LookupError):
            chats.save_draft(self.db,self.writer,{**saved,"draft":"late edit"})
