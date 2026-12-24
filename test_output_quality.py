"""Behavioral regressions from the product selection and production audit."""
import sqlite3
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs

import analytics
import assistant_chats
import purchase
import research_decisions
import research_skills
import research_usage
import server
import studio
import workspace as ws
from remake.quality import script_timeline


class OutputQuality(unittest.TestCase):
    scope = dict(source="quality", market="US", date="2026-11-15", days=7)

    @classmethod
    def setUpClass(cls):
        cls.db = sqlite3.connect(":memory:")
        cls.addClassCleanup(cls.db.close)
        cls.db.row_factory = sqlite3.Row
        for module in (analytics,ws,assistant_chats,research_usage,research_decisions):
            module.init(cls.db)
        cls.user = ws.guest(cls.db)
        rows = []
        for day in range(9,16):
            base = dict(market="US",date=f"2026-11-{day:02}",sales=100,gmv=1000)
            rows.extend([
                dict(base,kind="products",id="mug",name="陶瓷杯"),
                dict(base,kind="products",id="cup",name="陶瓷杯"),
                dict(base,kind="products",id="lamp",name="阅读灯"),
                dict(base,kind="products",id="bag",name="通勤背包"),
                dict(base,kind="creators",id="active",name="通勤实拍",views=10000),
                dict(base,kind="videos",id="clip",name="背包取物",views=10000,product_id="bag",creator_id="active"),
            ])
        rows.append(dict(base,kind="creators",id="tiny",name="稀疏样本",views=1,sales=1,gmv=10))
        analytics.import_rows(cls.db,rows,"quality",shared=True)
        cls.db.commit()

    def setUp(self):
        self.addCleanup(self.db.rollback)
        self.enterContext(patch.object(studio,"model_configured",return_value=False))
        self.enterContext(patch.object(studio,"destination",return_value=None))

    def ask(self, text, **kw):
        return studio.generate(self.db,{**self.scope,"text":text,"tool":"agent",**kw})

    def test_free_question_returns_two_exact_periods_with_reopenable_references(self):
        facts = self.ask("商品 p02 的销量为什么增长？",source="demo",date="2026-11-19")
        for value in ("3598","3950","49.00 USD","+17248.00 USD"):
            self.assertIn(value,facts["result"])
        self.assertNotIn("47812",facts["result"])
        query = parse_qs(facts["references"][0]["href"].split("?")[1])
        item = analytics.handle(self.db,"/api/detail",{k:v[0] for k,v in query.items()})["item"]
        self.assertEqual((item["id"],item["sales"]),("p02",3950))
        for text in ("陶瓷杯销量","商品 ID: absent 销量","p02 和 p99 的销量"):
            self.assertTrue(self.ask(text)["needs_input"])
        self.assertEqual(len(self.ask("mug 和 lamp 销量")["references"]),2)

    def test_changing_customer_question_changes_shots_and_visual_evidence(self):
        prompts = {"能装下多少水？":"量杯","能放进洗碗机吗？":"洗碗机","拿着会烫手吗？":"温度","会留茶渍吗？":"茶"}
        for skill in ("video_script","community","image_prompts"):
            bodies = set()
            for question,word in prompts.items():
                answer = self.ask(research_skills.SKILLS[skill][-2],skill=skill,comments=question,focus="mug")
                body = answer.get("draft") or answer["result"].split("\n\n")[-1]
                self.assertIn(word,body)
                self.assertNotIn("两款看着像",body)
                bodies.add(body)
            self.assertEqual(len(bodies),len(prompts))
        for question in ("陶瓷杯可以离线使用吗？","这款有配套的托架吗？"):
            self.assertTrue(self.ask("生成脚本",skill="video_script",focus="mug",comments=question)["needs_input"])

    def test_spoken_copy_fits_each_shot_without_camera_directions(self):
        for key, checks in purchase.CHECKS.items():
            for language, check in enumerate(checks):
                with self.subTest(key=key, language=language):
                    def t(zh, en):
                        return (zh, en)[language]
                    shots = script_timeline(purchase.draft(check,t))
                    self.assertEqual([len(shots), shots[-1]["end"]], [4,15])
                    copy = purchase.draft(check,t,community=True)
                    spoken = " ".join(row["text"] for row in shots)
                    self.assertNotRegex(copy + spoken, r"拍清|机位|放进画面|固定曝光|Film the|Frame the|in view")
        check = purchase.CHECKS["case"][0]
        cn = lambda zh,en: zh
        self.assertIn("卡在槽口", purchase.draft(check,cn,community=True))
        self.assertIn("真机", purchase.draft(check,cn))
        self.assertTrue(self.ask("帮我写脚本",skill="video_script",focus="mug",comments="套上手机壳放得稳吗？")["needs_input"])

    def test_refusal_followup_and_explicit_prior_choice(self):
        for text in ("我不打算买了。","I never want to buy this again."):
            result = purchase.observe("sample",text)
            self.assertEqual(result.choice,"refusal")
            self.assertFalse(result.intent)
        for text in ("已经买了，尺码能换吗？","I bought it, can I return it?"):
            result = purchase.observe("sample",text)
            self.assertEqual((result.choice,result.question),("bought",True))
        self.assertEqual(purchase.observe("sample","之前没买，昨天已经下单了。").choice,"bought")

    def test_relevant_creator_scope_beats_one_impression(self):
        a = self.ask("为通勤背包选合作达人",skill="creator_fit")
        self.assertIn("通勤实拍",a["result"])
        self.assertNotIn("稀疏样本",a["result"])
        self.assertIn("关联 7 天",a["result"])
        self.assertIn("背包取物",[ref["label"] for ref in a["references"]])
        b = self.ask("为阅读灯选合作达人",skill="creator_fit")
        self.assertTrue(b["needs_input"])
        self.assertNotIn("询价单",b["result"])
        self.assertIn("待补样",self.ask("选达人",skill="creator_fit",focus="tiny")["result"])

    def test_new_claims_attribute_swaps_and_oversized_voiceovers_fall_back(self):
        cases = [
            (dict(tool="product_title",text="保温杯，500 mL，净重 320 g"), "保温杯 320 mL 净重 500 g"),
            (dict(tool="product_title",text="保温杯，500 mL，不支持洗碗机"), "保温杯 500 mL 可放入洗碗机清洗"),
            (dict(tool="extract",script_mode="rewrite",text="这款不可机洗。"), "这款可以机洗。"),
            (dict(tool="product_title",text="保温杯，不支持机洗"), "支持机洗"),
            (dict(tool="agent",skill="opportunity",text="陶瓷杯购买原因",focus="mug"),"销量 7000 件，GMV 700 USD"),
            (dict(tool="agent",skill="video_script",text="写脚本",focus="lamp",comments="断网能开灯吗？"),
             "真的断网了吗？\n不连网络也可以开灯。\n一按就亮。\n放心使用。"),
            (dict(tool="agent",skill="video_script",text="写脚本",focus="lamp",comments="断网能开灯吗？"),
             "确认断网以后再来操作按下这个开关试试看？\n先看型号。\n断网了吗？\n再试一次。"),
        ]
        with patch.object(studio,"model_configured",return_value=True),patch.object(studio,"destination",return_value="fixture"), \
             patch.object(studio.model_spend,"policy",return_value={"history":True,"comments":True}):
            for params,reply in cases:
                with self.subTest(reply=reply),patch.object(studio,"infer",return_value=reply):
                    a = studio.generate(self.db,{**self.scope,**params})
                    self.assertIn("待核验",a["mode"])
                    self.assertNotIn(reply,a["result"])

    def test_choose_second_cue_without_pasting_or_billing_for_input_checks(self):
        handler = server.Handler.__new__(server.Handler)
        def send(**params):
            with self.db:
                return handler.write(self.db,self.user,"/api/assistant/ask",{**self.scope,**params})
        def used():
            return self.db.execute("SELECT coalesce(sum(amount),0) FROM usage WHERE uid=? AND feature='generation'",
                                   (self.user["id"],)).fetchone()[0]
        before = used()
        self.assertTrue(send(text="顾客为什么不买？")["needs_input"])
        self.assertTrue(send(skill="video_script",focus="mug",text="写脚本",comments="不想买，别联系了。")["needs_input"])
        self.assertEqual(used(),before)
        result = send(text="分析需求",skill="opportunity",focus="mug",comments="能放洗碗机吗？\n这只杯子拿着会烫手吗？")
        link = dict(chat=result["chat"],cue_turn=result["turn"],focus="mug",skill="video_script",text="写脚本")
        with self.assertRaises(ValueError):
            send(cue_index=-1,**link)
        selected = send(cue_index=1,**link)
        self.assertIn("温度",selected["draft"])
        self.assertNotIn("洗碗机",selected["draft"])
        self.assertEqual(used(),before+2)
        target = dict(chat=result["chat"],turn=selected["turn"],revision=0,draft=selected["draft"])
        saved = assistant_chats.save_draft(self.db,self.user,target)
        spec = {**self.scope,"product":"mug","script_chat":target["chat"],"script_turn":target["turn"],
                "language":"zh-CN","script_revision":saved["revision"]}
        server.validate_content_links(self.db,self.user,"quotes",{"items":[spec]})
        for field,value in [("product","cup"),("days",1),("language","en-US"),("script_revision",42)]:
            with self.assertRaises((ws.RequestError,LookupError)):
                server.validate_content_links(self.db,self.user,"quotes",{"items":[{**spec,field:value}]})
