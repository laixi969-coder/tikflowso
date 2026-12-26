"""Bounded, bilingual research recipes over the selected workspace's snapshots."""
from dataclasses import dataclass, replace
import re
from urllib.parse import urlencode

import analytics
import inspiration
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
                      "围绕顾客关心的问题，为商品写四页图文的画面提示和页内文案。", "Write four product image briefs with separate shot directions and shopper-facing copy."),
    "community": ("content", "products", "sales", "社区推广短文", "Community promotion copy",
                  "撰写社区推广短文，包含互动问题、可核实的商品信息和行动提示。", "Write a short community post with a question, a verifiable product detail and a call to action."),
    "shop_plan": ("operations", "shops", "sales", "店铺全周期运营计划", "Full-cycle shop plan",
                  "根据店铺与商品记录，制定选品、发布、引流和转化复盘计划。", "Use shop and product records to plan assortment, publishing, traffic and conversion checks."),
    "channel_plan": ("operations", "videos", "views", "多平台引流方案", "Cross-platform traffic plan",
                     "从当前视频出发，为 TikTok、Instagram 与 Facebook 设计引流和归因试验。", "Design a TikTok, Instagram and Facebook traffic and attribution experiment starting from a recorded video."),
    "creator_matrix": ("operations", "creators", "sales", "达人营销组合", "Influencer marketing matrix",
                       "对比达人，分配试投职责，规划谈判、内容共创和成交追踪。", "Compare creators and plan pilot roles, negotiations, co-creation and sales tracking."),
}


COMMENT_SKILLS = {"interest", "opportunity", "community", "video_script", "image_prompts"}
DECISION_SKILLS = {"interest", "opportunity", "creator_fit", "trending", "shop_plan"}


@dataclass(frozen=True)
class Analysis:
    text: str
    references: list
    draft: str = ""
    uses_comments: bool = False
    needs_input: bool = False
    product_id: str = ""
    cues: tuple = ()


def pitch_script(pitch, brief, t):
    """Keep the board's original question, setup and visual payoff together."""
    i = inspiration
    endings = (
        (i.BAG[0], ("换个位置，还是这张卡。", "哪次不用换手？"), ("Same pass, different spot.", "Did I switch hands?")),
        (i.BAG[1], ("这本书，先放哪儿？", "你会留哪一样？"), ("Where would the book go?", "What would you keep?")),
        (i.BAG[2], ("把它拿出来，再走三步。", "这回还有声音吗？"), ("Take it out. Three more steps.", "Still hear it?")),
        (i.LIGHT[0], ("我把灯换到另一边。", "手影落在哪儿？"), ("Move the lamp across.", "Where does the shadow fall?")),
        (i.LIGHT[1], ("摊开书，再放水杯。", "还剩多少空位？"), ("Open the book. Add the glass.", "Any space left?")),
        (i.LIGHT[2], ("现在换到另一个枕头。", "这边还能看清吗？"), ("Now from the other pillow.", "Can you still read it?")),
        (i.BOTTLE[0], ("杯子和伞换个位置。", "哪边更好拿？"), ("Swap the bottle and umbrella.", "Which is easier to reach?")),
        (i.BOTTLE[1], ("最后这杯也算上。", "和你猜的差多少？"), ("Count that last partial cup too.", "How close was your guess?")),
        (i.BOTTLE[2], ("这圈能刷到头吗？", "你的刷子有多长？"), ("Can it turn all the way?", "How long is your brush?")),
        (i.HEADPHONES[0], ("耳机经过镜腿了。", "眼镜动了吗？"), ("Watch where the two touch.", "Did my glasses move?")),
        (i.HEADPHONES[1], ("听到拍手，我就举手。", "哪一步最费时间？"), ("Hand up when I hear the clap.", "Which step took longest?")),
        (i.SERUM[0], ("再看看外盒。", "你找到了吗？"), ("Check the carton too.", "Did you spot the directions?")),
        (i.SERUM[1], ("它停在哪一格？", "侧面再看一眼。"), ("Which square did it reach?", "Now look from the side.")),
        (i.PLANNER[0], ("周三这栏还够写吗？", "你会怎么挪？"), ("Any space left on Wednesday?", "What would you move?")),
        (i.LIP[0], ("同一抹，换一束光。", "你喜欢哪一边？"), ("Same swatch, different light.", "Which would you choose?")),
        (i.CUP[0], ("杯沿离出水口还多远？", "你的杯子多高？"), ("How much clearance is left?", "How tall is your cup?")),
        (i.THROW[0], ("换个人翻身试试。", "哪边先露出来？"), ("Your turn to roll over.", "Which side peeks out first?")),
        (i.ROLLER[0], ("看看接缝处。", "纸上有水印吗？"), ("Check the seam.", "Any moisture on the tissue?")),
        (i.STAND[0], ("坐回平常的位置。", "这次脸拍全了吗？"), ("Back to my usual seat.", "Is my whole face visible?")),
    )
    if re.search(r"纸巾|dry tissue", pitch.title, re.I):
        endings = (((pitch,), ("翻开纸巾，看杯口那圈。", "只看这一次的水迹。"), ("Look at the tissue under the rim.", "Just this test. Any moisture?")),)
    elif re.search(r"耳机还剩多少电|battery", pitch.title, re.I):
        endings = (((pitch,), ("两次读数差多少？", "你这趟路要多久？"), ("Compare the readings.", "How long is your commute?")),)
    elif re.search(r"断网|offline", pitch.title, re.I):
        endings = (((pitch,), ("按一下，看纸面。", "亮度变了吗？"), ("Press once. Watch the page.", "Did the brightness change?")),)
    for pair, zh, en in endings:
        if pitch not in pair:
            continue
        payoff, close = t(zh, en)
        hook = re.split(r"(?<=[。！？.!?，,])\s*", pitch.hook, maxsplit=1)
        if len(hook) < 2 or not hook[1]:
            hook = [t("收起来之前，", "Before putting this away,"), pitch.hook]
        lines = (*hook, payoff, purchase.Publication.parse(brief).close(t, close))
        shots = (pitch.first, pitch.action, pitch.reveal,
                 t("停在实拍结果上。动作超时就延长，不用加速或生成图代替证据。",
                   "Hold on the observed result. Extend for longer actions. Never speed up a test."))
        draft = "\n".join(t(f"{a}–{b} 秒｜{shot}｜「{line}」", f"{a}–{b} s | {shot} | “{line}”")
                          for a, b, shot, line in zip((0, 3, 9, 12), (3, 9, 12, 15), shots, lines))
        return draft if purchase.script_timeline(draft) else ""
    return ""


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


def explicit_ids(brief):
    # Numbered demo products and IDs explicitly marked by the caller. Never read a price as a SKU.
    return {a or b for a,b in re.findall(r"(?<![a-z0-9_-])(p[0-9]+)(?![a-z0-9_-])"
                          r"|(?:商品\s*id|产品\s*id|product\s+id|sku)(?:\s*[:：#=]\s*|\s+)([a-z0-9_-]+)",
                          brief.casefold())}


def mentioned_rows(rows, brief):
    text = brief.casefold()
    def named(label):
        label = label.casefold()
        if len(label) < 2 or label not in text:
            return False
        return not label.isascii() or bool(re.search(r"(?<![a-z0-9_-])"+re.escape(label)+r"(?![a-z0-9_-])",text))
    explicit = explicit_ids(brief)
    ids = [r for r in rows if named(r["id"]) or r["id"].casefold() in explicit]
    return ids or [r for r in rows if named(r["name"])]


def creator_candidates(db, scope, candidates, product):
    # Link by the observed day, including creators recorded only on the product video.
    rows = db.execute("""SELECT id FROM analytics_daily WHERE source=:source AND market=:market
        AND kind='creators' AND date BETWEEN :start_date AND :date
        GROUP BY id HAVING COUNT(views)=COUNT(*) AND SUM(views)>0""",scope)
    measured = {row[0] for row in rows}
    videos = {}
    direct = set()
    for kind,creator,ident,days in db.execute("""SELECT kind,creator_id,id,COUNT(DISTINCT date) FROM analytics_daily
        WHERE source=:source AND market=:market AND date BETWEEN :start_date AND :date
        AND creator_id!='' AND ((kind='videos' AND (:item='' OR product_id=:item))
                            OR (kind='products' AND id=:item)) GROUP BY kind,creator_id,id ORDER BY 4 DESC,id""",dict(scope,item=product)):
        if kind == "videos":
            videos.setdefault(creator,[]).append((ident,days))
        else:
            direct.add(creator)
    def reliable(r):
        # Below 1,000 views the displayed per-thousand rate extrapolates from a smaller sample.
        return r["covered_days"] == scope["days"] and r["views"] >= 1000 and r["id"] in videos
    eligible = [r for r in candidates if r["id"] in measured
                and (not product or r["id"] in direct or r["id"] in videos)]
    eligible.sort(key=lambda r:(not reliable(r),r["id"] not in videos,
                                -r["sales"]/r["views"],-r["views"],r["id"]))
    return eligible[:3], videos, reliable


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
        mentioned = mentioned_rows(candidates, data["text"])
        if mentioned or require_product:
            matches = mentioned
    if kind=="products" and data["text"] not in (default_zh,default_en):
        explicit = explicit_ids(data["text"])
        unknown = explicit - {row["id"].casefold() for row in matches}
        # An explicit comparison may name several IDs. A shared name cannot disambiguate them.
        names = [row["name"].casefold() for row in matches if row["name"].casefold() in data["text"].casefold()]
        if unknown or (not focus and not explicit and len(names)!=len(set(names))):
            return Analysis(t("请核对当前窗口的唯一商品 ID。", "Confirm the unique product ID for this window."), [], needs_input=True)
    if require_product and len(matches) != 1:
        return Analysis(t("想了解哪款商品？请在问题中写出完整商品名或 ID。也可以在「评论反馈与购买兴趣」粘贴已授权的原话。销量无法解释个人选择。",
                          "Which product? Include its full name or ID, or paste authorized comments in Comment feedback and purchase interest. Sales alone cannot explain a choice."),
                        [], needs_input=True)
    target = None
    if key == "creator_fit":
        requested_id = option(data, "product_id", 160)
        products = [r for r in rows if r["kind"] == "products"]
        named_products = ([p for p in products if p["id"] == requested_id] if requested_id else
                          mentioned_rows(products,data["text"]) if data["text"] not in (default_zh,default_en) else [])
        if len(named_products)>1 or ((requested_id or explicit_ids(data["text"])) and not named_products):
            return Analysis(t("请指定当前窗口内唯一的商品 ID。","Specify one product ID in this window."),[],needs_input=True)
        target = named_products[0] if named_products else None
        shortlist, video_ids, reliable = creator_candidates(db,resolved,matches,target["id"] if target else "")
    else:
        shortlist = analytics.leaderboard(matches,kind,{"sort":sort},limit=3)
        shortlist = [r for r in shortlist if r[sort] is not None and
                     (key not in ("growth","creator_growth") or r[sort] > 0)]
    head = f"{t(zh,en)} · {resolved['source']} · {resolved['market']} · {resolved['start_date']} – {resolved['date']}"
    if shared["source"] == "demo":
        head += t(" · 合成演示数据"," · synthetic demo data")
    if not shortlist:
        if target:
            return Analysis(head+"\n"+target["name"]+t(" · 未找到有可核对观看数据的关联达人。请补充同款视频与达人记录。",
                          " · No linked creator with comparable views. Add videos and creator records for this product."),[],needs_input=True)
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
    if target:
        lines.append(t("所选商品 · ","Selected product · ")+cite(target))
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
            if not reliable(row):
                columns.append((t("待补样","Exploratory"),t("核对覆盖、观看基数和视频","check coverage, views and links")))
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
    cues = ()
    items = []
    if key in COMMENT_SKILLS:
        products = linked("products") if key == "interest" else [lead]
        items, count = feedback(db, resolved, products, comments, t)
        if data.get("_cue_source") and items:
            items[0] = replace(items[0],source=data["_cue_source"])
        chosen, check = purchase.select_check(items, t, name if kind == "products" else "")
        brief = data["text"].removeprefix(default_zh).removeprefix(default_en).strip()
        requested = purchase.topic(purchase.subject_text(brief))
        if key == "interest":
            if not comments:
                for product in products:
                    cite(product)
            lines.append(purchase.report(items, count, bool(comments), t))
        if items and all(x.choice == "refusal" for x in items):
            lines.append(purchase.verification(chosen, check, t, items))
            return Analysis("\n".join(lines), list(refs.values()), uses_comments=True, needs_input=True)
        if key == "video_script":
            pitch = inspiration.selected_pitch(name, brief, english)
            if pitch and (script := pitch_script(pitch, brief, t)):
                lines.append(t(f"沿用选题 · {pitch.title}。仅按同款实拍作判断。",
                               f"Selected story · {pitch.title}. Judge only the actual demonstration."))
                return Analysis("\n".join(lines), list(refs.values()), script, bool(items), product_id=lead["id"])
        if key == "interest":
            lines.append(purchase.verification(chosen, check, t, items))
        else:
            if chosen:
                if key == "opportunity":
                    cues = tuple({"text":x.text, "source":x.source} for x in purchase.candidates(items)[:8])
                lines.append(t(f"样本线索 · {chosen.source} · {chosen.label(t)} · {check.topic}。不能据此承诺效果。",
                               f"Sample signal · {chosen.source} · {chosen.label(t)} · {check.topic}. This does not establish performance."))
                if key == "opportunity":
                    lines.append(t("摘录 · ", "Excerpt · ") + chosen.text[:180])
            if key in ("video_script", "community", "image_prompts"):
                if comments and not chosen and requested=="detail" and any(x.question for x in items):
                    lines.append(t("未能确定这条问题对应的实物特征。请在要求里写明要演示的动作或要查的说明，再起草。",
                                   "Which feature should be checked? Specify the action or instructions to verify before drafting."))
                    return Analysis("\n".join(lines), list(refs.values()), uses_comments=True, needs_input=True)
                if requested != "detail":
                    if chosen and requested != chosen.topic:
                        lines.append(t("以下按你的选题制作，样本未直接支持该卖点。", "The brief sets the topic. This sample does not establish that claim."))
                    check = purchase.check_for(requested, name, t)
                if purchase.mismatched(check, name, lead["category"], chosen.text if chosen and requested == "detail" else brief):
                    lines.append(t(f"请先核对{check.topic}是否与{name}相关。确认商品或替换评论后再起草。",
                                   f"Check whether {check.topic} applies to {name}. Confirm the product or change the comments before drafting."))
                    return Analysis("\n".join(lines), list(refs.values()), uses_comments=bool(items), needs_input=True)
                lines.append(t(f"制作说明 · {name} · 发布前核对{check.proof}，确认适用于同款、同地区和当期条件。",
                               f"Production note · {name} · Check {check.proof} for this variant, market and date before publishing."))
                if key != "image_prompts":
                    draft = purchase.draft(check, t, name=name, community=key == "community", brief=brief)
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
        lines.append(t(f"{name} 的关联达人 · {creators}\n关联内容 · {videos}",f"Creators linked to {name} · {creators}\nLinked videos · {videos}"))
        lines.append(t("核对同款达人与视频后，再用独立链接对照试投。","Verify the creator and video first, then use a separate tracking link."))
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
        by_id = {r["id"]:r for r in rows if r["kind"]=="videos"}
        for creator in shortlist:
            videos = "、".join(cite(by_id[i])+t(f"（关联 {days} 天）",f" ({days} linked days)")
                               for i,days in video_ids.get(creator["id"],[])[:2]) or t("未记录","unrecorded")
            lines.append(t(f"{creator['name']} 的关联内容 · {videos}",f"Linked videos for {creator['name']} · {videos}"))
        lines.append(t("销量和观看为达人全窗口数据，不能归给单品。缺日、少于千次观看或无关联视频时先补样。演示应保留不适用的情形。",
                       "Totals cover the creator, not individual items. Check missing days, fewer than 1,000 views or missing videos before outreach. Include limitations."))
        if reliable(lead):
            lines.append(t(f"询价单 · 向 {name} 索取固定费、佣金率、样品及使用权报价。用专属链接核对订单与退货。",
                           f"Quote request · Ask {name} for fees, commission, sample and usage rights. Track orders and returns by link."))
    elif key == "image_prompts":
        lines.append("")
        lines.append(purchase.gallery(check, name, t))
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
    return Analysis("\n".join(lines), list(refs.values()), draft, bool(items),
                    product_id=lead["id"] if kind=="products" else "", cues=cues)
