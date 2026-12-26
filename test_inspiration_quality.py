"""Merchant-visible evidence, product focus, and bilingual transcript checks."""
import sqlite3
import unittest
from unittest.mock import patch

import analytics
import inspiration
import studio


class InspirationQuality(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db = sqlite3.connect(":memory:")
        cls.db.row_factory = sqlite3.Row
        cls.addClassCleanup(cls.db.close)
        analytics.init(cls.db)
        cls.db.commit()

    def setUp(self):
        self.addCleanup(self.db.rollback)
        self.enterContext(patch.object(studio,"model_configured",return_value=False))
        self.enterContext(patch.object(studio,"destination",return_value=None))

    def generate(self, text, tool="ideas", **kwargs):
        return studio.generate(self.db,dict(text=text,tool=tool,**kwargs))["result"]

    def test_hero_product_and_selected_test(self):
        for prompt in ("不要讲耳机，主角是保温杯","不要拍耳机，只拍保温杯","主角是保温杯，旁边放着耳机","跳过耳机仅讲保温杯"):
            draft = self.generate(prompt).split("\n\n",1)[1]
            self.assertNotIn("耳机",draft)
            self.assertIn("杯",draft)
        for prompt in ("通勤包里放的保温杯，单测密封性","主角是保温杯，只拍密封测试，别演示背包"):
            draft = self.generate(prompt).split("\n\n",1)[1]
            self.assertIn("密封",draft)
            self.assertNotRegex(draft,"门卡|闸机|侧袋|刷头|纸杯|一定不漏")
        self.assertNotRegex(self.generate("保温杯只看密封性，别拍背包"),"背包|通勤包")
        text = self.generate("Skip the headphones. Focus on the water bottle. Test only the lid for leaks.",locale="en-US")
        self.assertIn("seal",text.lower())
        self.assertNotIn("glasses",text)

    def test_recommendations_use_current_product_reviews_and_source(self):
        base = dict(kind="products",name="通勤背包",market="US",date="2026-10-09",sales=1,gmv=40)
        rows = [dict(base, id="a", profile={"reviews":[
            {"date":"2026-09-21","text":"想送礼，明天到货吗？"},
            {"text":"大容量够吗？"},
            {"date":"2026-10-08","text":"这款背包可以机洗吗？"}]}),
            dict(base,id="b",profile={"reviews":[{"text":"隔壁那款多少运费？"}]}),
            dict(base,kind="videos",date="2026-10-07",id="v",name="通勤背包机洗",product_id="a"),
            dict(base,kind="videos",id="v",name="隔壁商品运费",product_id="b")]
        analytics.import_rows(self.db,rows,"shop",shared=True)
        opts=dict(source="shop",market="US",date="2026-10-09",days=7)
        page=inspiration.board(self.db,{**opts,"product_id":"a"})
        first=page["cards"][0]
        self.assertIn("机洗",first["evidence"]["text"])
        self.assertIn("#3",first["evidence"]["source"])
        self.assertEqual(first["video"]["id"],"v")
        self.assertEqual(first["video"]["last_seen"],"2026-10-07")
        self.assertEqual(first["video"]["name"],"通勤背包机洗")
        self.assertNotRegex(str(first),"杯盖|洗碗机")
        self.assertNotRegex(str(page["cards"]),"隔壁|明天到货")
        self.assertFalse(any(c.get("evidence") for c in inspiration.board(self.db,{**opts,"subject":"通勤背包"})["cards"]))

    def test_unfamiliar_item_gets_a_single_test_not_three_unrelated_pitches(self):
        cards = inspiration.board(self.db, {"subject":"未知商品 QW-8"})["cards"]
        self.assertEqual(len(cards),1)
        self.assertFalse(cards[0]["evidence"])
        self.assertFalse(cards[0]["video"])

    def test_comparison_uses_complete_category_video_records(self):
        rows = []
        for d in ("2026-10-01", "2026-10-02"):
            base = dict(market="US", category="Bags", kind="videos", segment="video", date=d, sales=1)
            rows.append(dict(base, kind="products", id="bag", name="通勤背包", gmv=1))
            for n in range(1,6):
                rows.append(dict(base,id=str(n),name=f"test{n}",gmv=n))
            rows.append(dict(base, id="other", name="Other", category="Other", gmv=100))
            rows.append(dict(base, id="carousel", name="Images", segment="image", gmv=100))
            rows.append(dict(base, id="estimate", name="Estimated", gmv_estimated=True, gmv=100))
        rows.append(dict(base, id="gap", name="Partial", gmv=100))
        analytics.import_rows(self.db, rows, "samples", shared=True)
        opts=dict(source="samples",market="US",product_id="bag",date="2026-10-02",days=2)
        pair=inspiration.board(self.db, opts)["comparison"]
        self.assertEqual([(v["id"],v["gmv"],v["samples"]) for v in pair], [("5","10.00",5),("3","6.00",5)])
        self.assertEqual(inspiration.board(self.db, {**opts,"days":3})["comparison"], [])

    def test_board_handoff_keeps_the_selected_scene_and_checks_product(self):
        opts=dict(source="demo",market="CN",date="2026-11-19",days=7)
        for pid in ("p03", "p05"):
            cards = inspiration.board(self.db, {**opts,"product_id":pid})["cards"]
            for card in cards:
                name=card["subject"]
                brief=f"主角 · {name}\n选题 · {card['title']}\n自行添加的无依据承诺"
                pitch=inspiration.selected_pitch(name,brief,False)
                self.assertEqual((pitch.first,pitch.action,pitch.reveal),(card["first"],card["action"],card["reveal"]))
                self.assertIsNone(inspiration.selected_pitch("另一款商品",brief,False))
                self.assertNotIn("无依据承诺",str(pitch))
                script = studio.generate(self.db, dict(text=brief, tool="agent", skill="video_script", exact=True, focus=pid, **opts))["draft"]
                self.assertIn(card["action"], script)
                self.assertNotIn("无依据承诺", script)

    def test_english_punctuation_and_decimals(self):
        text = "Dr. Lin paid $19.90. Will the pass fit? I tried a side pocket."
        result = self.generate(text,tool="extract",locale="en-US")
        self.assertNotRegex(result,r"[\u3400-\u9fff]")
        self.assertIn("Dr. Lin paid $19.90.",result.splitlines()[0])
        self.assertNotIn("Will the pass",result.splitlines()[0])
        self.assertEqual(result.count("I tried a side pocket."),1)
        self.assertIn("?",result)
        self.assertIn("pocket",self.generate(text,tool="extract",locale="en-US",script_mode="rewrite"))

    def test_script_evidence_uses_source_timing_only(self):
        transcript="1\n00:00:00,000 --> 00:00:03,200\n门卡在哪？\n\n2\n00:00:03,200 --> 00:00:06,450\n换边，再试一次。"
        result=self.generate(transcript,tool="extract")
        for value in ("00:00:03,200","00:00:06,450","门卡在哪？","换边，再试一次。"):
            self.assertIn(value,result)
        self.assertNotIn("00:00",self.generate(transcript,tool="extract",script_mode="rewrite"))
        self.assertNotIn("00:00",self.generate("这里是布料。你选哪一面？",tool="extract"))


if __name__ == "__main__":
    unittest.main()
