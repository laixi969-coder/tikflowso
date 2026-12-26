"""Public outputs across the creative tools and the scoped shopping assistant."""
import unittest
from unittest.mock import patch

import purchase
import research_skills
import studio
import test_output_quality as fixtures
from remake.quality import script_timeline


class CopyIntegrity(unittest.TestCase):
    # Use the same dated products and authorization seam as the quality audit.
    scope = fixtures.OutputQuality.scope
    setUpClass = classmethod(fixtures.OutputQuality.setUpClass.__func__)
    setUp = fixtures.OutputQuality.setUp
    ask = fixtures.OutputQuality.ask

    def test_care_labels_reach_the_title_each_shot_post_and_gallery(self):
        for lang, comment, term, wrong in (
            ("zh-CN", "这款背包可以机洗吗？", "洗标", r"杯|洗碗机"),
            ("en-US", "Can I machine-wash this backpack?", "label", r"cup|dishwasher"),
        ):
            for tool in ("title", "promotion", "community", "video_script", "image_prompts"):
                with self.subTest(tool=tool, lang=lang):
                    if tool in ("promotion", "title"):
                        name = "通勤背包" if lang == "zh-CN" else "Backpack"
                        output = self.ask(name + ", " + comment, tool=tool, locale=lang)
                    else:
                        output = self.ask("写稿", skill=tool, focus="bag", comments=comment, locale=lang)
                    body = output.get("draft") or output["result"]
                    self.assertNotRegex(body.lower(), wrong)
                    self.assertIn(term, body.lower())
                    if tool in ("promotion", "video_script"):
                        self.assertEqual(len(script_timeline(body)), 4)

    def test_use_a_relevant_comment_or_ask_before_assuming_a_different_product(self):
        for focus, comment in (("lamp", "可以机洗吗？"), ("bag", "能进洗碗机吗？"),
                               ("mug", "背包的运费多少钱？"), ("mug", "续航怎么样？"),
                               ("lamp", "这款喝着太甜吗？"), ("bag", "会留茶渍吗？")):
            with self.subTest(focus=focus, comment=comment):
                result = self.ask("写脚本", focus=focus, comments=comment, skill="video_script")
                self.assertTrue(result.get("needs_input"))
                self.assertNotIn("draft", result)
        chosen = self.ask("写脚本", focus="bag", comments="担心杯身温度太高。\n能机洗吗？", skill="video_script")
        self.assertIn("洗标", chosen["draft"])
        self.assertNotIn("杯", chosen["draft"])

    def test_price_inquiry_survives_materials_and_scene_instructions(self):
        for material in ("Water bottle", "Stainless steel water bottle", "Large capacity water bottle"):
            result = self.ask(material + ", how much does it cost?", tool="title", locale="en-US")
            titles = result["result"].splitlines()
            self.assertEqual(len(set(titles)), 3)
            self.assertIn("actually pay", titles[0])
            self.assertNotIn("tea", result["result"])
        title = self.ask("不要讲耳机，主角是保温杯，单测密封性", tool="title")["result"]
        self.assertIn("漏水", title)
        self.assertNotIn("耳机", title)

    def test_channel_audience_and_call_to_action_affect_the_content(self):
        for language, fields, expected in (
            ("zh-CN", "渠道：小红书。受众：地铁通勤的上班族。目标：收藏。", ("早高峰", "①", "早餐", "收藏")),
            ("zh-CN", "渠道：抖音直播。受众：宝妈。目标：商品点击。", ("童车", "帮我选", "商品页")),
            ("zh-CN", "渠道：短视频。受众：学生。目标：评论。", ("早课", "评论")),
            ("en-US", "Channel: Xiaohongshu. Audience: Commuters. Goal: Saves.", ("commute", "1.", "Save")),
            ("en-US", "Channel: Douyin Live. Audience: Parents. Goal: Product clicks.", ("stroller", "Pick", "listing")),
            ("en-US", "Channel: Short video. Audience: Students. Goal: Comments.", ("class", "below")),
        ):
            with self.subTest(fields=fields):
                for skill in ("community", "video_script"):
                    text = research_skills.SKILLS[skill][-1 if language == "en-US" else -2] + "\n" + fields
                    post = self.ask(text, skill=skill, focus="bag", language=language,
                                    comments="一只手能拿到门卡吗？")["draft"]
                    if skill == "community":
                        for term in expected:
                            self.assertIn(term, post)
                    else:
                        shots = script_timeline(post)
                        self.assertEqual((len(shots), shots[-1]["end"]), (4, 15))
                        self.assertIn(expected[-1], shots[-1]["text"])

    def test_selected_story_survives_an_unrelated_comment(self):
        brief = "主角 · 通勤背包\n选题 · 下班多买一本书，包里哪样得拿出来？\n第一镜 · 保证五折"
        for language, expected in (("zh-CN", "一本书"), ("en-US", "book")):
            result = self.ask(brief, skill="video_script", focus="bag", language=language,
                              comments="单手能拿到门卡吗？")
            self.assertIn(expected, result["draft"])
            self.assertNotRegex(result["draft"], r"门卡|pass|五折")
            self.assertEqual(script_timeline(result["draft"])[-1]["end"], 15)

    def test_desk_scene_for_a_commuter_checking_a_stand(self):
        result = self.ask("渠道：小红书。受众：地铁通勤的上班族。目标：收藏。",
                          skill="community", focus="p08", comments="带壳能放稳吗？",
                          source="demo", market="CN", date="2026-11-19")
        for word in ("到了工位", "托槽", "收藏"):
            self.assertIn(word, result["draft"])
        self.assertNotIn("早高峰赶地铁", result["draft"])

    def test_negated_purchase_language_is_not_a_lead(self):
        for sentence in ("不要再联系，我不想买。", "我并不准备下单。", "I don't want to buy this.",
                         "Please don't message me. Where can I buy it?", "如果包邮我才会买，求链接。"):
            with self.subTest(sentence=sentence):
                self.assertFalse(purchase.observe("review", sentence).intent)
        self.assertTrue(purchase.observe("review", "Where can I buy this?").intent)

    def test_unsafe_provider_responses_never_replace_the_draft(self):
        samples = [
            ("promotion", "陶瓷杯，写15秒带货脚本", "一款杯子，处处出彩。"),
            ("promotion", "通勤背包，15秒机洗脚本", "先看洗标。\n洗标在哪儿？\n整包直接机洗。\n放心使用。"),
            ("title", "保温杯，不保温", "保温杯，保温一整天\n保温杯全天保温\n保温杯保温效果好"),
            ("title", "通勤背包，机洗", "通勤背包的杯盖能进洗碗机吗？\n杯底怎么洗？\n杯壁留茶渍吗？"),
            ("title", "通勤背包，机洗", "通勤背包能机洗吗？\n通勤背包能机洗吗!\n通勤背包能机洗吗"),
            ("product_title", "背包，不防水", "防水背包\n轻便防水背包"),
            ("product_title", "Backpack, not waterproof", "Waterproof backpack\nBackpack | waterproof"),
            ("ideas", "背包，不防水", "实测防水，限时五折！"),
            ("ideas", "Backpack", "Opening shot\nBackpack\nHalf price, free shipping!"),
        ]
        with patch.object(studio, "model_configured", return_value=True), \
             patch.object(studio, "destination", return_value="fixture"), \
             patch.object(studio.model_spend, "policy", return_value={"history": True, "comments": True}):
            for tool, brief, bad in samples:
                with self.subTest(tool=tool, bad=bad), patch.object(studio, "infer", return_value=bad):
                    output = self.ask(brief, tool=tool)
                    self.assertIn("待核验", output["mode"])
                    self.assertNotIn(bad, output["result"])
                    if tool == "promotion":
                        self.assertEqual(script_timeline(output["result"])[-1]["end"], 15)

    def test_model_can_improve_speech_without_replacing_the_timeline(self):
        lines = "能机洗吗？\n把洗标摊开，看清货号。\n只限手洗吗？\n不确定就先问。"
        with patch.object(studio, "model_configured", return_value=True), \
             patch.object(studio, "infer", return_value=lines):
            result = self.ask("背包，机洗，20秒脚本", tool="promotion")
        self.assertEqual(result["mode"], "模型生成")
        shots = script_timeline(result["result"])
        self.assertEqual(shots[-1]["end"], 20)
        self.assertEqual([shot["text"] for shot in shots], lines.splitlines())
