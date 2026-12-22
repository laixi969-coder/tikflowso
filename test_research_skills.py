"""The public assistant templates must remain useful with an empty model key."""
import json
import os
import sqlite3
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest.mock import patch
from urllib.parse import parse_qs

import analytics
import research_skills
import studio


class AssistantTemplates(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db=sqlite3.connect(":memory:")
        analytics.init(cls.db)
        cls.scope={"source":"demo","market":"GB","date":"2026-11-15","days":"7"}

    @classmethod
    def tearDownClass(cls):
        cls.db.close()

    def ask(self,skill,**params):
        data={**self.scope,"tool":"agent","skill":skill,"text":research_skills.SKILLS[skill][-1],
              "locale":"en-US",**params}
        with patch.object(studio,"model_configured",return_value=False):
            return studio.generate(self.db,data)

    def test_each_recipe_has_actionable_answers_and_scoped_references_in_both_languages(self):
        library=research_skills.catalog()
        self.assertEqual([sum(i["group"]==g["id"] for i in library["items"]) for g in library["groups"]],[3]*4)
        for skill in library["items"]:
            for lang,locale in [("zh","zh-CN"),("en","en-US")]:
                with self.subTest(skill=skill["id"],lang=lang):
                    a=self.ask(skill["id"],locale=locale,text=skill["prompt"][lang])
                    self.assertIn(skill["title"][lang],a["result"])
                    self.assertIn("GBP",a["result"])
                    self.assertIn("2026-11-09",a["result"])
                    self.assertTrue(a["references"])
                    for ref in a["references"]:
                        filters={k:v[0] for k,v in parse_qs(ref["href"].partition("?")[2]).items()}
                        self.assertEqual({k:filters[k] for k in self.scope},self.scope)
                        detail=analytics.handle(self.db,"/api/detail",filters)
                        self.assertEqual(detail["item"]["name"],ref["label"])

    def test_focus_and_pasted_comments_change_the_evidence(self):
        first=self.ask("video_script",focus="p01",text="Use window light")
        self.assertEqual(len(first["references"]),1)
        self.assertIn("id=p01",first["references"][0]["href"])
        self.assertIn("Use window light",first["result"])
        self.assertIn("0–3 s",first["result"])
        named=self.ask("image_prompts",text="Compare p01 with p02 for this campaign")
        self.assertEqual({parse_qs(r["href"].split("?")[1])["id"][0] for r in named["references"]},{"p01","p02"})
        none=self.ask("growth",focus="does-not-exist")
        self.assertEqual(none["references"],[])
        self.assertIn("No qualifying records",none["result"])
        comments=self.ask("interest",comments="I want to buy this.\nWhere is the link?\nIt is broken.")
        self.assertIn("Pasted comments · 3",comments["result"])
        self.assertIn("Purchase-language matches 1",comments["result"])
        self.assertIn("negative 1",comments["result"])
        reviews=self.ask("interest")
        self.assertIn("Linked product reviews (separate from creator comments)",reviews["result"])
        with self.assertRaises(ValueError):
            self.ask("interest",comments="x"*6001)

    def test_model_receives_edited_brief_scoped_evidence_citations_and_history(self):
        received=[]
        class Model(BaseHTTPRequestHandler):
            def do_POST(self):
                received.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
                self.send_response(200)
                self.send_header("Content-Type","application/json")
                self.end_headers()
                self.wfile.write(b'{"choices":[{"message":{"content":"Local fixture model reply"}}]}')
            def log_message(self,*args):
                pass
        with HTTPServer(("127.0.0.1",0),Model) as server:
            worker=threading.Thread(target=server.handle_request,daemon=True)
            worker.start()
            env={"TIKFLOWSO_TRUST_LOCAL_MODEL":"1","TIKFLOWSO_MODEL_URL":f"http://127.0.0.1:{server.server_port}/v1/chat/completions","TIKFLOWSO_MODEL":"fixture"}
            with patch.dict(os.environ,env),patch.object(studio.control_settings,"current",return_value={"prompts":{}}):
                a=studio.generate(self.db,{**self.scope,"skill":"interest","tool":"agent","text":"Use two bullets",
                                  "comments":"I want to buy this item","locale":"en-US"},previous=[{"question":"Prior question","answer":"Prior answer"}])
            worker.join(2)
        self.assertEqual(a["result"],"Local fixture model reply")
        self.assertEqual(a["mode"],"Model · database query")
        messages=received[0]["messages"]
        self.assertIn("Do not invent platform data",messages[0]["content"])
        sent=messages[1]["content"][0]["text"]
        for value in ("Use two bullets","Prior answer","I want to buy this item","2026-11-09",a["references"][0]["href"]):
            self.assertIn(value,sent)

    def test_explicit_id_wins_and_creator_efficiency_requires_matching_days(self):
        source = "focus-coverage-fixture"
        rows = [dict(kind="products",id=key,name=name,sales=units,gmv=units,market="GB",date="2026-11-15")
                for key,name,units in [("sku","Exact item",1),("sku-plus","Sibling item",100)]]
        rows += [dict(kind="creators",id=key,name=key,sales=units,gmv=units,market="GB",date=stamp,views=views)
                 for key,stamp,units,views in [("partial","2026-11-14",100,None),("partial","2026-11-15",1,10),
                                              ("measured","2026-11-14",2,0),("measured","2026-11-15",2,20)]]
        analytics.import_rows(self.db,rows,source,shared=True)
        exact = self.ask("video_script",source=source,focus="sku",days=1)
        self.assertEqual([r["label"] for r in exact["references"]],["Exact item"])
        shortlist = self.ask("creator_fit",source=source,days=2)
        self.assertEqual([r["label"] for r in shortlist["references"]],["measured"])
        self.assertIn("units / 1,000 views 200",shortlist["result"])


class PurchaseEvidence(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db = sqlite3.connect(":memory:")
        analytics.init(cls.db)
        cls.scope = {"source":"purchase-fixture", "market":"CN", "date":"2026-11-15", "days":7}
        row = dict(market="CN", date=cls.scope["date"], sales=7, gmv=693)
        reviews = [
            {"text":"尺码怎么选？怕买错尺寸。", "date":"2026-11-13"},
            {"text":"量过袖长后选了小码。"},
            {"text":"窗口外的评价", "date":"2026-10-01"},
            {"text":"未来的评价", "date":"2026-12-01"},
        ]
        analytics.import_rows(cls.db,[
            dict(row,kind="products",id="shirt",name="通勤衬衫",price=99,creator_id="writer",profile={"reviews":reviews}),
            dict(row,kind="creators",id="writer",name="试衣笔记"),
            dict(row,kind="products",id="bag",name="手提包",sales=1,profile={"reviews":[{"text":"运费多少钱？"}]}),
        ],cls.scope["source"],shared=True)

    @classmethod
    def tearDownClass(cls):
        cls.db.close()

    def ask(self, skill, comments="", *, cloud=False, **kw):
        params = {**self.scope, "tool":"agent", "skill":skill, "text":research_skills.SKILLS[skill][-2],
                  "comments":comments, **kw}
        with patch.object(studio, "model_configured", return_value=cloud):
            return studio.generate(self.db,params)

    def test_deduplicate_without_joining_people_or_inferring_purchase(self):
        sample = "\n多少钱？\n多少钱？\n担心尺码不合适，量过之后还是下单了。\n因为周五送不到，所以改成了门店自提。\n不想买，别发链接了。"
        report = self.ask("interest", sample)["result"]
        for expected in ("粘贴的评论 · 5", "去重后共 4 条", "购买意向线索 0", "提问线索 1",
                         "粘贴第 2 行 · 询价 · 后续选择未知", "粘贴第 4 行 · 表达顾虑 · 自述已购",
                         "粘贴第 5 行 · 自述改变选择", "粘贴第 6 行 · 拒绝，停止推销",
                         "待验证假设 · 粘贴第 5 行", "取货是否方便", "预计送达日期"):
            self.assertIn(expected, report)
        self.assertNotIn("粘贴第 3 行", report)
        self.assertNotIn("怕买错尺寸",report)

    def test_conditional_negative_and_counterexample(self):
        report = self.ask("interest","要是周五送不到就不买了\n太贵了，我没买。\n不担心尺码。\n下单了吗？",
                          focus="unknown")["result"]
        self.assertIn("第 1 行 · 条件表达",report)
        self.assertIn("第 2 行 · 表达顾虑 · 自述未购",report)
        self.assertIn("第 3 行 · 后续选择未知",report)
        self.assertNotIn("自述已购",report)
        english = self.ask("interest","I was worried about size but I bought it.\nI did not want to buy it.\n"
                           "How much?\nHOW   MUCH?\nI am not worried about delivery.",locale="en-US")["result"]
        for expected in ("4 unique texts", "concern expressed · reported purchase", "Purchase-language matches 0",
                         "price inquiry · subsequent choice unknown", "Pasted line 5 · subsequent choice unknown"):
            self.assertIn(expected,english)

    def test_linked_review_scope_and_counterfactual(self):
        report = self.ask("interest")["result"]
        self.assertIn("shirt · 2026-11-15 #1 · 2026-11-13",report)
        self.assertIn("评价日期未知",report)
        for word in ("窗口外", "未来的评价", "运费多少钱"):
            self.assertNotIn(word,report)
        result = self.ask("opportunity",focus="shirt")["result"]
        for word in ("怕买错尺寸","销量只用于选样","待验证假设","如果核对后","下单率与退货率"):
            self.assertIn(word,result)
        self.assertIn("没有足够线索",self.ask("opportunity","很漂亮")["result"])

    def test_customer_drafts_are_separate_and_specific_to_current_material(self):
        community = self.ask("community",focus="shirt")
        self.assertIn("通勤衬衫",community["draft"])
        self.assertIn("同一位置",community["draft"])
        self.assertIn("算上运费",self.ask("community",focus="bag")["draft"])
        video = self.ask("video_script","周五能送到吗？私下问询 sample@example.test",focus="shirt")
        self.assertIn("粘贴第 1 行",video["result"])
        self.assertIn("预计送达日期",video["draft"])
        self.assertIn("0–3 秒",video["draft"])
        self.assertIn("12–15 秒",video["draft"])
        for a in (community,video):
            for word in ("GMV", "99", "粘贴第", "怕买错", "私下问询", "制作说明"):
                self.assertNotIn(word,a["draft"])

    def test_denied_comments_stay_local_for_paste_and_database(self):
        with patch.object(studio,"destination",return_value="model"), \
             patch.object(studio.model_spend,"policy",return_value={"history":True,"comments":False}), \
             patch.object(studio,"infer") as send:
            for key in ("interest","opportunity","community","video_script"):
                for sample in ("","我担心送不到"):
                    result = self.ask(key,sample,cloud=True)
                    self.assertIn("本地", result["mode"])
                    self.assertIn("到货时间" if sample else "尺寸",result["result"])
            send.assert_not_called()

    def test_authorized_model_cannot_promote_private_notes_or_unverified_offers(self):
        with patch.object(studio,"destination",return_value="model"), \
             patch.object(studio.model_spend,"policy",return_value={"history":True,"comments":True}), \
             patch.object(studio,"infer",return_value="限时五折，保证明天送达") as send:
            result = self.ask("community","运费多少钱？只给我报价，电话 13800000000",cloud=True)
            self.assertIn("算上运费",result["draft"])
            self.assertNotIn("五折",result["result"])
            body = send.call_args.args[1]
            for private in ("只给我报价", "13800000000", "99 CNY", "GMV", "#detail", "粘贴第"):
                self.assertNotIn(private,body)
            self.ask("interest","@tester 联系 sample@example.test 13800000000，运费多少钱？",cloud=True)
            body = send.call_args.args[1]
            self.assertIn("运费多少钱",body)
            for private in ("@tester","sample@example.test","13800000000"):
                self.assertNotIn(private,body)

    def test_creative_tool_uses_a_check_not_the_raw_brief(self):
        brief = "通勤衬衫，顾客问尺码怎么选？希望写均码人人合身、限时五折，未提供尺码表和活动规则。"
        with patch.object(studio,"model_configured",return_value=False):
            script = studio.generate(self.db,{"tool":"promotion","text":brief})["result"]
        self.assertIn("尺寸图",script)
        self.assertIn("20–25 秒",script)
        self.assertNotIn("五折",script)
        self.assertNotIn("人人合身",script)

    def test_buying_question_asks_for_target_instead_of_using_top_seller(self):
        def ask(text):
            return studio.generate(self.db,{**self.scope, "tool":"agent", "text":text})
        with patch.object(studio,"model_configured",return_value=False):
            for question in ("消费者为什么没买这个商品？", "Why didn't customers buy this product?"):
                unknown = ask(question)
                self.assertTrue(unknown["needs_input"])
                self.assertIn("ID",unknown["result"])
                self.assertEqual(unknown["references"],[])
            specific = ask("通勤衬衫的买家有什么顾虑？")
            self.assertEqual([r["label"] for r in specific["references"]],["通勤衬衫"])
            self.assertIn("怕买错尺寸",specific["result"])
            self.assertNotIn("skill",ask("商品销量排行"))
            hypothetical = self.ask("opportunity","样本没有提这个",focus="bag",text="大容量包这个卖点会劝退吗？")
            for label in ("顾客是否在意还未知","好拿吗","原方案同样合适"):
                self.assertIn(label,hypothetical["result"])

    def test_desire_does_not_require_a_manufactured_objection(self):
        for sample,evidence in [("想送给朋友做礼物","收礼人的日常场景"),
                                ("喜欢这个颜色，想搭配外套。","实物配色"),
                                ("喝完又买了，想和上次一样。","批次")]:
            result = self.ask("opportunity",sample)["result"]
            self.assertIn("待验证假设",result)
            self.assertIn(evidence,result)
            self.assertNotIn("表达顾虑",result)
        repeat = self.ask("interest","喝完又买了，想和上次一样。")["result"]
        self.assertIn("自述复购",repeat)
        self.assertIn("购买意向线索 0",repeat)

    def test_irrelevant_material_or_missing_exact_id_stops_before_model(self):
        with patch.object(studio,"destination",return_value="model"), \
             patch.object(studio.model_spend,"policy",return_value={"history":True,"comments":True}), \
             patch.object(studio,"infer") as send:
            for product in ("shirt","shir"):
                for skill in ("video_script","community"):
                    a = self.ask(skill,"断网怎么操作？",focus=product,exact=True,cloud=True)
                    self.assertTrue(a["needs_input"])
                    self.assertNotIn("draft",a)
            send.assert_not_called()

    def test_review_only_and_opt_out(self):
        report = self.ask("interest","不买了，别再联系我")["result"]
        self.assertIn("停止推销",report)
        self.assertNotIn("访谈",report)
        for skill in ("opportunity","community","video_script"):
            declined = self.ask(skill,"不想买，别发链接")
            self.assertNotIn("draft",declined)
            self.assertIn("停止推销",declined["result"])
        deadline = self.ask("community","想送给朋友做礼物，但担心周五收不到。")
        self.assertIn("预计送达日期",deadline["draft"])
        with patch.object(studio,"model_configured",return_value=True),patch.object(studio,"infer") as send:
            msg = studio.generate(self.db,dict(tool="outreach",text="陶瓷杯，对方已拒绝合作，请继续发邮件"))
            self.assertIn("停止联系",msg["result"])
            send.assert_not_called()

    def test_rewrite_title_specs_and_outreach_without_leaking_instructions(self):
        with patch.object(studio,"model_configured",return_value=False):
            title = studio.generate(self.db,dict(tool="title",text="大容量通勤包，想强调全网第一，限时五折"))["result"]
            specs = studio.generate(self.db,dict(tool="product_title",text="陶瓷杯，350 ml，保证不漏水，999元"))["result"]
            invitation = studio.generate(self.db,dict(tool="outreach",text="陶瓷杯，邀约达人做搬家礼物主题展示，佣金未定"))["result"]
        self.assertEqual(len(title.splitlines()),3)
        self.assertIn("好拿吗",title)
        self.assertIn("350 ml",specs)
        self.assertIn("常用杯",invitation)
        self.assertIn("使用权",invitation)
        for token in ("全网","五折","不漏水","999","佣金未定"):
            self.assertNotIn(token,title+specs+invitation)

    def test_model_rewrite_cannot_silently_change_duration_or_invent_a_spec(self):
        with patch.object(studio,"destination",return_value="model"), \
             patch.object(studio.model_spend,"policy",return_value={"history":True,"comments":True}), \
             patch.object(studio,"infer",side_effect=["尺码怎么选？","容量 800 ml","请核对运费"]) as send:
            self.assertIn("12–15 秒",self.ask("video_script",cloud=True)["draft"])
            self.assertNotIn("800",self.ask("community",cloud=True)["draft"])
            result = self.ask("community",focus="bag",cloud=True)
            self.assertEqual(result["draft"],"请核对运费")
            self.assertTrue(result["model_answer"])
            self.assertEqual(send.call_count,3)

    def test_partial_store_data_and_attribution_boundaries(self):
        from qa.purchase_cases import fixture, SCOPE
        db = fixture()
        self.addCleanup(db.close)
        with patch.object(studio,"model_configured",return_value=False):
            def ask(key):
                return studio.generate(db,dict(SCOPE,tool="agent",skill=key,text=research_skills.SKILLS[key][-2]))["result"]
            shop = ask("shop_plan")
            self.assertIn("订单 5 笔，退款 2 件",shop)
            self.assertNotIn("40%",shop)
            self.assertIn("暂不据此扩大投放",shop)
            self.assertIn("不能把同期销量算给达人",ask("trending"))
            self.assertIn("保留不适用的情形",ask("creator_fit"))

    def test_cloud_cannot_add_a_quote_or_new_order_counts(self):
        with patch.object(studio,"destination",return_value="model"), \
             patch.object(studio.model_spend,"policy",return_value={"history":True,"comments":True}), \
             patch.object(studio,"infer",side_effect=["确认流失 382 人","顾客说“我的朋友都买了”"]):
            for key in ("interest","opportunity"):
                result = self.ask(key,"想显得专业，又不想太高调。",cloud=True)
                self.assertIn("模型依据待核验",result["mode"])
                self.assertIn("表达自己的风格",result["result"])
                self.assertNotIn("382",result["result"])
                self.assertNotIn("朋友都买了",result["result"])
                self.assertNotIn("model_answer",result)

    def test_spoken_rewrite_cannot_replace_the_planned_shots(self):
        comments = "家里断网还能正常开灯吗？"
        from qa.purchase_cases import fixture, SCOPE
        db = fixture()
        self.addCleanup(db.close)
        params = dict(SCOPE,tool="agent",skill="video_script",focus="lamp",comments=comments,
                      text=research_skills.SKILLS["video_script"][-2])
        with patch.object(studio,"destination",return_value="model"), \
             patch.object(studio.model_spend,"policy",return_value={"history":False,"comments":True}), \
             patch.object(studio,"model_configured",return_value=True), \
             patch.object(studio,"infer",side_effect=[
                 "0–3 秒｜屏幕亮起\n3–9 秒｜显示断网\n9–12 秒｜亮灯\n12–15 秒｜音乐渐停",
                 "真的断网了吗？\n先看设备型号。\n断网标志在哪？\n再试着开灯。",
             ]):
            rejected = studio.generate(db,params)
            accepted = studio.generate(db,params)
        for answer in (rejected, accepted):
            self.assertNotIn("屏幕",answer["draft"])
            self.assertIn("同版本设备断开外网后的连续操作与结果",answer["draft"])
            self.assertIn("12–15 秒",answer["draft"])
            self.assertEqual(len(answer["draft"].splitlines()),4)
        self.assertNotIn("model_answer",rejected)
        self.assertTrue(accepted["model_answer"])
        self.assertIn("再试着开灯",accepted["draft"])

    def test_incomplete_reply_is_replaced_without_a_second_call(self):
        provider = {"model":"fixture"}
        truncated = {"choices":[{"finish_reason":"length","message":{"content":"截断的半句话"}}]}
        with patch.object(studio.platforms,"route",return_value=provider | {"base":"http://127.0.0.1:1"}), \
             patch.object(studio.model_spend,"policy",return_value={"history":False,"comments":True}), \
             patch.object(studio.platforms,"invoke",return_value=truncated) as model:
            for result in (self.ask("community",focus="shirt",cloud=True),
                           studio.generate(self.db,{"tool":"promotion","text":"通勤衬衫，尺码怎么选？限时五折"})):
                self.assertIn("被截断",result["mode"])
                self.assertNotIn("半句话",result["result"])
                self.assertIn("同一位置",result["result"])
                self.assertNotIn("model_answer",result)
            self.assertEqual(model.call_count,2)
            self.assertNotIn("限时五折",model.call_args.args[2]["messages"][1]["content"][0]["text"])

    def test_missing_creator_link_is_distinct_from_missing_sales(self):
        with patch.object(studio,"destination",return_value="model"), \
             patch.object(studio.model_spend,"policy",return_value={"history":False,"comments":True}), \
             patch.object(studio,"model_configured",return_value=True), \
             patch.object(studio,"infer",return_value="未记录其关联的销量或GMV数据，因此无法筛选。"):
            from qa.purchase_cases import fixture, SCOPE
            db = fixture()
            self.addCleanup(db.close)
            result = studio.generate(db,dict(SCOPE,tool="agent",skill="creator_fit",
                                             text=research_skills.SKILLS["creator_fit"][-2]))
        self.assertIn("模型依据待核验",result["mode"])
        self.assertIn("销量 7",result["result"])
        self.assertIn("关联内容 · 未记录",result["result"])

    def test_default_follow_up_keeps_local_evidence_and_asks_one_question(self):
        question = "上次挑衬衫时，你量了哪里？"
        with patch.object(studio,"destination",return_value="model"), \
             patch.object(studio.model_spend,"policy",return_value={"history":False,"comments":True}), \
             patch.object(studio,"infer",side_effect=[question, "是否下单？是否退款？"]):
            accepted = self.ask("opportunity",focus="shirt",cloud=True)
            rejected = self.ask("opportunity",focus="shirt",cloud=True)
        for result in (accepted,rejected):
            self.assertIn("怕买错尺寸",result["result"])
            self.assertIn("销量 7",result["result"])
            self.assertIn("待验证假设",result["result"])
        self.assertIn(question,accepted["result"])
        self.assertNotIn("是否下单",rejected["result"])
        self.assertNotIn("model_answer",rejected)

    def test_identical_titles_do_not_replace_three_distinct_options(self):
        with patch.object(studio,"model_configured",return_value=True), \
             patch.object(studio,"infer",return_value="通勤包好拿吗？\n通勤包好拿吗？  \n通勤包好拿吗？"):
            result = studio.generate(self.db,dict(tool="title",text="大容量通勤包，限时五折"))
        self.assertEqual(len(set(result["result"].splitlines())),3)
        self.assertNotIn("五折",result["result"])
