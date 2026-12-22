"""Bounded, bilingual research recipes over the selected workspace's snapshots."""
from dataclasses import dataclass
import re
from urllib.parse import urlencode

import analytics
import purchase


GROUPS = {
    "market": ("市场研究", "Market research"),
    "creator": ("达人分析", "Creator analysis"),
    "content": ("内容营销", "Content marketing"),
    "operations": ("运营策略", "Operations strategy"),
}

# group, source object, ranking metric, display names, editable starting questions
SKILLS = {
    "opportunity": ("market", "products", "sales", "需求与新品机会", "Unmet needs and product opportunities",
                    "比较热销商品的价格与销量，提出一个可以用访谈检验的新品假设。", "Compare product prices and units sold, then propose a new product hypothesis to test in interviews."),
    "trending": ("market", "products", "sales", "热门商品与带货潜力", "Trending products and creator sales",
                 "筛选热销商品，用关联达人和内容验证带货线索。", "Find bestsellers and examine linked creators and content for sales leads."),
    "growth": ("market", "products", "growth", "高增长商品与需求验证", "High-growth products and demand validation",
               "比较相邻周期的成交额，列出需要独立渠道复核的增长候选。", "Compare GMV across periods and shortlist growing products for independent demand validation."),
    "creator_growth": ("creator", "creators", "follower_growth", "涨粉达人与选品策略", "Fast-growing creators and product strategy",
                      "找出净增粉丝领先的达人，查看其关联商品和视频的内容形式。", "Find creators gaining followers and inspect the products and video formats they feature."),
    "creator_fit": ("creator", "creators", "sales", "新品合作达人筛选", "Creator selection for a launch",
                   "按每千次观看对应的销量筛选合作候选，列出询价和试投条件。", "Shortlist creators by units per thousand views and prepare a quote request and pilot."),
    "interest": ("creator", "creators", "sales", "评论反馈与购买兴趣", "Comment feedback and purchase interest",
                "区分提问、顾虑和自述选择，指出还要核对什么。未粘贴时查看关联商品评价。", "Distinguish questions, concerns and reported choices. Use linked product reviews when no comments are pasted."),
    "video_script": ("content", "products", "sales", "15 秒带货视频脚本", "15-second product video script",
                    "为候选商品写 15 秒脚本，包含开场三秒、分镜、口播和配乐提示。", "Draft a 15-second product video with a three-second hook, timed shots, voiceover and music cues."),
    "image_prompts": ("content", "products", "sales", "商品系列图提示词", "Product image series prompts",
                      "为商品写四组主图提示词，覆盖白底、细节、场景和尺寸展示。", "Write four image prompts covering a packshot, detail, use scene and scale reference."),
    "community": ("content", "products", "sales", "社区推广短文", "Community promotion copy",
                  "撰写社区推广短文，包含互动问题、可核实的商品信息和行动提示。", "Write a short community post with a question, a verifiable product detail and a call to action."),
    "shop_plan": ("operations", "shops", "sales", "店铺全周期运营计划", "Full-cycle shop plan",
                  "根据店铺与商品记录，制定选品、发布、引流和转化复盘计划。", "Use shop and product records to plan assortment, publishing, traffic and conversion checks."),
    "channel_plan": ("operations", "videos", "views", "多平台引流方案", "Cross-platform traffic plan",
                     "从当前视频出发，为 TikTok、Instagram 与 Facebook 设计引流和归因试验。", "Design a TikTok, Instagram and Facebook traffic and attribution experiment starting from a recorded video."),
    "creator_matrix": ("operations", "creators", "sales", "达人营销组合", "Influencer marketing matrix",
                       "对比达人，分配试投职责，规划谈判、内容共创和成交追踪。", "Compare creators and plan pilot roles, negotiations, co-creation and sales tracking."),
}


COMMENT_SKILLS = {"interest", "opportunity", "community", "video_script"}
DECISION_SKILLS = {"interest", "opportunity", "creator_fit", "trending", "shop_plan"}


@dataclass(frozen=True)
class Analysis:
    text: str
    references: list
    draft: str = ""
    uses_comments: bool = False
    needs_input: bool = False


def catalog():
    return {"groups":[{"id":k,"zh":v[0],"en":v[1]} for k,v in GROUPS.items()],
            "items":[{"id":k,"group":g,"kind":kind,"comments":k in COMMENT_SKILLS,"title":{"zh":zh,"en":en},
                      "prompt":{"zh":qzh,"en":qen}} for k,(g,kind,_,zh,en,qzh,qen) in SKILLS.items()]}


def option(data, key, limit):
    value = data.get(key, "")
    if not isinstance(value, str) or len(value) > limit:
        raise ValueError(f"Invalid {key} (max {limit})")
    return value.strip()


def number(value):
    if value is None:
        return "—"
    return format(value, ",.2f").rstrip("0").rstrip(".")


def feedback(db, scope, products, comments, t):
    """Read only the same snapshot as product detail. Keep review and snapshot dates distinct."""
    if comments:
        rows = [(t(f"粘贴第 {i} 行", f"Pasted line {i}"), line)
                for i, line in enumerate(comments.splitlines(), 1) if line.strip()]
    else:
        rows = []
        for product in products:
            profile = analytics.profile_for(db, scope, product)
            rows.extend(purchase.review_rows(profile.get("reviews", []), product["id"], product["updated_at"], scope, t))
    return purchase.observations(rows), len(rows)


def analyze(db, data, scope, english, *, require_product=False):
    t = lambda zh,en: en if english else zh
    key = data["skill"]
    if not isinstance(key,str) or key not in SKILLS:
        raise ValueError("未知研究模板 / Unknown research template")
    _, kind, sort, zh, en, default_zh, default_en = SKILLS[key]
    focus = option(data, "focus", 160)
    comments = option(data, "comments", 6000)
    if comments:
        comments = data["comments"]  # Keep line numbers after leading blank lines.
    resolved = analytics.scope_for(db,scope)
    shared = {key:resolved[key] for key in ("source","market","date","days")}
    rows = analytics.rows_for(db,resolved)
    candidates = [r for r in rows if r["kind"] == kind]
    matches = candidates
    if focus:
        by_id = [r for r in candidates if r["id"] == focus]
        matches = by_id if data.get("exact") is True else by_id or [r for r in candidates if any(focus.casefold() in str(r.get(k) or "").casefold()
                                                         for k in ("id","name","subtitle","category"))]
    elif data["text"] not in (default_zh,default_en):
        # An edited brief may name several records. Match complete IDs/names;
        # ordinary words in the rest of the brief are not a search filter.
        brief = data["text"].casefold()
        def named(label):
            label=label.casefold()
            if len(label)<2 or label not in brief:
                return False
            if label.isascii():
                return bool(re.search(r"(?<![a-z0-9_])"+re.escape(label)+r"(?![a-z0-9_])",brief))
            return True
        mentioned = [r for r in candidates if named(r["name"]) or named(r["id"])]
        if mentioned or require_product:
            matches = mentioned
    if require_product and len(matches) != 1:
        return Analysis(t("想了解哪款商品？请在问题中写出完整商品名或 ID。也可以在「评论反馈与购买兴趣」粘贴已授权的原话。销量无法解释个人选择。",
                          "Which product? Include its full name or ID, or paste authorized comments in Comment feedback and purchase interest. Sales alone cannot explain a choice."),
                        [], needs_input=True)
    if key == "creator_fit":
        complete_views = {row[0] for row in db.execute("""SELECT id FROM analytics_daily WHERE
            source=:source AND market=:market AND kind='creators' AND date BETWEEN :start_date AND :date
            GROUP BY id HAVING COUNT(views)=COUNT(*) AND SUM(views)>0""",resolved)}
        shortlist = sorted((r for r in matches if r["id"] in complete_views),
                           key=lambda r:(-r["sales"]/r["views"],-r["sales"],r["id"]))[:3]
    else:
        shortlist = analytics.leaderboard(matches,kind,{"sort":sort},limit=3)
        shortlist = [r for r in shortlist if r[sort] is not None and
                     (key not in ("growth","creator_growth") or r[sort] > 0)]
    head = f"{t(zh,en)} · {resolved['source']} · {resolved['market']} · {resolved['start_date']} – {resolved['date']}"
    if shared["source"] == "demo":
        head += t(" · 合成演示数据"," · synthetic demo data")
    if not shortlist:
        if key == "interest" and comments:
            items, count = feedback(db, resolved, [], comments, t)
            chosen, check = purchase.select_check(items, t)
            report = purchase.report(items, count, True, t)
            return Analysis("\n".join([head, "", report, purchase.verification(chosen, check, t, items)]), [],
                            uses_comments=True, needs_input=all(x.choice == "refusal" for x in items))
        return Analysis(head+"\n\n"+t("符合筛选且指标可比较的记录为零。请修改对象筛选、来源或时间。","No qualifying records with comparable measurements. Change the focus, source or dates."), [], needs_input=True)
    refs = {}
    def cite(row):
        label = row["name"]
        href = "#detail?"+urlencode({**shared,"kind":row["kind"],"id":row["id"]})
        refs[href] = {"label":label,"href":href}
        return label

    currency = resolved["currency"]
    lines = [head,"",t("窗口内记录","Window observations")]
    for row in shortlist:
        columns = [(t("销量","units sold"),number(row["sales"])),("GMV",number(row["gmv"])+" "+currency)]
        if row["gmv_estimated"]:
            columns[1] = (t("含估算 GMV","GMV incl. estimates"),columns[1][1])
        if key in ("growth","trending") and row["growth"] is not None:
            columns.append((t("GMV 环比","GMV change"),number(row["growth"])+"%"))
        if kind == "products" and row["price"] is not None:
            columns.append((t("期末标价","closing price"),number(row["price"])+" "+currency))
        if kind == "creators" and row["follower_growth"] is not None:
            columns.append((t("净增粉丝","net new followers"),number(row["follower_growth"])))
        if kind in ("videos","creators") and row["views"] is not None:
            columns.append((t("观看","views"),number(row["views"])))
        if key == "creator_fit":
            columns.append((t("每千次观看销量","units / 1,000 views"),number(1000*row["sales"]/row["views"])))
        lines.append(cite(row)+" · "+" · ".join(f"{k} {v}" for k,v in columns)+
                     f" · {row['covered_days']}/{resolved['days']} "+t("天有快照","days observed"))

    lead = shortlist[0]
    name = lead["name"]
    related = analytics.related_to(lead,rows,db,resolved)
    def linked(target, count=2):
        return sorted((r for r in related if r["kind"] == target),key=lambda r:(-r["sales"],r["id"]))[:count]
    def relation(target):
        selected = linked(target)
        return "、".join(cite(r) for r in selected) or t("未记录","unrecorded")
    lines.append("")
    draft = ""
    items = []
    if key in COMMENT_SKILLS:
        products = linked("products") if key == "interest" else [lead]
        items, count = feedback(db, resolved, products, comments, t)
        chosen, check = purchase.select_check(items, t, name if kind == "products" else "")
        requested = purchase.topic(data["text"]) if data["text"] not in (default_zh, default_en) else "detail"
        if key == "interest":
            if not comments:
                for product in products:
                    cite(product)
            lines.append(purchase.report(items, count, bool(comments), t))
        if items and all(x.choice == "refusal" for x in items):
            lines.append(purchase.verification(chosen, check, t, items))
            return Analysis("\n".join(lines), list(refs.values()), uses_comments=True, needs_input=True)
        if key == "interest":
            lines.append(purchase.verification(chosen, check, t, items))
        else:
            if chosen:
                lines.append(t(f"样本线索 · {chosen.source} · {chosen.label(t)} · {check.topic}。不能据此承诺效果。",
                               f"Sample signal · {chosen.source} · {chosen.label(t)} · {check.topic}. This does not establish performance."))
                if key == "opportunity":
                    lines.append(t("摘录 · ", "Excerpt · ") + chosen.text[:180])
            if key in ("video_script", "community"):
                if requested != "detail":
                    if chosen and requested != chosen.topic:
                        lines.append(t("以下按你的选题制作，样本未直接支持该卖点。", "The brief sets the topic. This sample does not establish that claim."))
                    check = purchase.check_for(requested, name, t)
                if purchase.mismatched(check, name, lead["category"]):
                    lines.append(t(f"请先核对{check.topic}是否与{name}相关。确认商品或替换评论后再起草。",
                                   f"Check whether {check.topic} applies to {name}. Confirm the product or change the comments before drafting."))
                    return Analysis("\n".join(lines), list(refs.values()), uses_comments=bool(items), needs_input=True)
                lines.append(t(f"制作说明 · {name} · 发布前核对{check.proof}，确认适用于同款、同地区和当期条件。",
                               f"Production note · {name} · Check {check.proof} for this variant, market and date before publishing."))
                draft = purchase.draft(check, t, name=name, community=key == "community")
    if key == "opportunity":
        priced=[r["price"] for r in shortlist if r["price"] is not None]
        if len(priced) > 1:
            span=f"{number(min(priced))}–{number(max(priced))} {currency}"
            lines.append(t(f"候选商品的期末标价范围 · {span}（{len(priced)} 款有标价）。",
                           f"Closing price range for the shortlist · {span} ({len(priced)} priced items)."))
        lines.append(t(f"以 {name} 为访谈参照。销量只用于选样。", f"Use {name} for interviews. Sales guide sampling only."))
        if requested != "detail" and not chosen and not any(x.choice == "refusal" for x in items):
            check = purchase.check_for(requested, name, t)
            lines.append(t(f"来自你的提问，顾客是否在意还未知。待验证的好处 · {check.topic}。反过来问 · {check.question}"
                           f"请比较{check.proof}，也问问{check.alternative}是否更重要。原方案同样合适，就不主张独有优势。",
                           f"From your brief, not a reported concern. Possible benefit · {check.topic}. Check the trade-off · {check.question} "
                           f"Compare {check.proof}. Ask whether {check.alternative} matters more. If the old solution works as well, avoid exclusivity claims."))
        else:
            lines.append(purchase.verification(chosen, check, t, items))
        lines.append(t("行动验证 · 同款同价，仅改变核对信息的展示方式，对照下单率与退货率。效果变化不能单独证明动机。",
                       "Action test · Hold the item and price constant. Vary only how the check is shown. Compare order and return rates. A change alone cannot establish motivation."))
    elif key == "trending":
        creators, videos = relation("creators"),relation("videos")
        lines.append(t("关联记录只能帮你选样。保持同款、价格和投放期一致，检查订单来源及退货，不能把同期销量算给达人。",
                       "Use links for sampling. Match the variant, price and window. Check attributed orders and returns before crediting the creator."))
        lines.append(t(f"{name} 的关联达人 · {creators}\n关联内容 · {videos}\n试投 · 联系关联达人，给新脚本分配独立链接，再与同商品原内容比较销量。",
                       f"Creators linked to {name} · {creators}\nLinked videos · {videos}\nPilot · Contact a linked creator and assign a unique link to a new script. Compare units sold against existing content for the same product."))
    elif key == "growth":
        lines.append(t(f"验证 {name} · 以等长前窗为基线，复查成交增长是否持续。补入独立渠道同款、同市场、同日期的销量后再验证外部需求。当前证据不含 Amazon 销量。",
                       f"Validate {name} · Recheck growth against the equal-length prior window in the next period. Match independent channel data by SKU, market and dates before drawing a cross-platform conclusion. No Amazon sales are present in these observations."))
    elif key == "creator_growth":
        products, videos = relation("products"), linked("videos")
        lines.append(t(f"{name} 的关联商品 · {products}",f"Products linked to {name} · {products}"))
        for video in videos:
            lines.append(cite(video)+" · "+(video["script"] or t("脚本类型未记录","script format unrecorded")))
        lines.append(t("复核 · 选一条关联视频复盘前三秒与商品出镜安排，再测试另一种开场；粉丝增长的具体来源待验证。",
                       "Review the first three seconds and product placement in one linked video, then test a different opening. Attribution of follower growth needs a separate test."))
    elif key == "creator_fit":
        videos = relation("videos")
        lines.append(t(f"先核对 {name} 的关联内容 · {videos}。请达人展示一次真实使用取舍，保留不适用的情形。试投用专属链接核对订单与退货。",
                       f"Check content linked to {name} · {videos}. Ask for a real use case including limitations. Track pilot orders and returns with a unique link."))
        lines.append(t(f"询价单 · 向 {name} 索取固定费、佣金率、样品及使用权报价。每千观看销量用于选取测试对象，实际获客成本须用谈妥费用与追踪订单计算。",
                       f"Quote request · Ask {name} for the fixed fee, commission, sample and usage rights. Units per thousand views guide the shortlist. Calculate actual acquisition cost from negotiated spend and tracked orders."))
    elif key == "image_prompts":
        lines.append(t(f"系列图拍摄提示词 · 以 {name} 的授权实物图为参考，四图保持同款、颜色和标识。\n1. 白底主图，正面三分之四机位，柔和阴影。\n2. 微距细节，侧光突出参考图确有的纹理。\n3. 使用场景，手部操作并留出文字区。\n4. 尺寸图，正侧双视图，用实测值后期标注。",
                       f"Image series · Use a licensed reference of {name}; preserve the exact item, color and marks in all four frames.\n1. White-background packshot, three-quarter front angle, soft shadow.\n2. Macro detail, raking light, texture visible in the reference.\n3. In-use context, hands operating the real item, room for copy.\n4. Size reference, front and side views, add measured dimensions in post."))
    elif key == "shop_plan":
        products=relation("products")
        orders, refunds = number(lead["orders"]), number(lead["refund_units"])
        lines.append(t(f"{name} 已观测日 · 订单 {orders} 笔，退款 {refunds} 件。件和笔不能相除当作退款率。",
                       f"{name} · observed days · orders {orders}, refunded units {refunds}. These use different units. No refund rate is implied."))
        if lead["covered_days"] < resolved["days"] or lead["orders"] is None or lead["refund_units"] is None:
            lines.append(t("先补齐日期、订单和退款记录。缺项不按零计算，暂不据此扩大投放。",
                           "Check missing days, orders and refunds before scaling. Missing values are unknown."))
        if lead["refund_units"]:
            lines.append(t("先按款式和批次核对退款原因与当时的展示。若到手规格与宣传不同，先改交付或说明。",
                           "Compare refund reasons by variant and batch with the original offer. Fix any mismatch in fulfillment or terms first."))
        lines.append(t(f"试投 · 核对关联商品（{products}）的库存与毛利。同款同价、相同受众和周期，只换开场，用独立链接核对支付订单、退款和扣除投放费后的贡献。",
                       f"Pilot · Check stock and margins for {products}. Hold variant, price, audience and period fixed. Change only the opening and track paid orders, refunds and contribution after ad spend by link."))
    elif key == "channel_plan":
        lines.append(t(f"渠道试验 · 以 {name} 为 TikTok 素材参照。剪一版 Instagram Reel，再把常见问题整理成 Facebook 社群帖。三个入口使用独立来源标记、同一落地页和商品；一周后按访问、复访和成交对账。其他平台的实际流量需另行接入。",
                       f"Channel pilot · Use {name} as the TikTok creative reference. Adapt a cut for Instagram Reels and a Q&A post for Facebook. Use distinct source tags and the same landing page and SKU. Reconcile visits, returning visitors and orders after one week. Traffic for the other platforms requires separate measurement."))
    elif key == "creator_matrix":
        roles=[t("首发演示","launch demo"),t("使用场景对照","use-case comparison"),t("答疑跟进","follow-up Q&A")]
        lines.extend(f"{cite(r)} · {role}" for r,role in zip(shortlist,roles))
        lines.append(t("谈判与复盘 · 分别协商样品、稿酬、佣金及素材使用期。每人交付一个开场和一条专属链接，按实际订单与费用对账，再决定续约。",
                       "Negotiation and review · Agree samples, fees, commission and usage term separately. Ask each creator for a hook and assign a unique link. Reconcile actual orders and fees before renewal."))
    return Analysis("\n".join(lines), list(refs.values()), draft, bool(items))
