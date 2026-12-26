"""Interpret authorized comments as text evidence, never as transaction records."""
from dataclasses import dataclass, replace
import re

from insights import review_samples, sentiment
import privacy
from remake.quality import check_length, consistent, script_timeline


@dataclass(frozen=True)
class Check:
    topic: str
    question: str
    action: str
    compare: str
    next_step: str
    alternative: str
    proof: str


# One question per draft. These are checks a customer can make, not merchant promises.
CHECKS = {
    "pump": (
        Check("一次取用量", "按一下，出来多少？", "先把泵头按到底，看这一次的量。",
              "同样按到底，再看一次。", "你一次通常按几下？", "泵头结构或按压力度", "同款泵头连续按压与实际取量，不据此推断功效"),
        Check("amount per pump", "How much in one pump?", "Press all the way down and check the amount.",
              "Repeat the same full press.", "How many presses do you use?", "pump design or pressure", "the actual dispenser and amount released on each full press")),
    "swatch": (
        Check("薄涂与叠涂的色差", "多涂一层，颜色怎么变？", "靠窗先薄涂一层。",
              "旁边涂两层，同一束光下比一比。", "哪种深浅适合你？", "光源或底色", "同款在日光下的两次试色和包装色号"),
        Check("color by layer", "What changes with another coat?", "Apply a light layer in daylight.",
              "Layer beside it without filters.", "Which depth suits you?", "lighting or base color", "the shade label and both swatches in matching daylight")),
    "resistance": (
        Check("阻力档位", "这几条，阻力怎么分？", "先看每条的标记。",
              "对上同款说明里的档位。", "别只凭颜色猜。", "不同系列的标注", "每条弹力带标记与同款说明的对应关系"),
        Check("resistance levels", "Which band is which?", "Line up the printed markings.",
              "Match each to the product guide.", "Check more than color.", "series-specific labeling", "band markings alongside the matching resistance guide")),
    "week": (
        Check("一周计划版面", "一周安排，要翻几页？", "摊开内页，写一周日程。",
              "周末两天，各有几行？", "最忙那天，够写吗？", "字迹大小或每日任务量", "俯拍周计划内页和同笔迹填写的示例，使用虚构日程"),
        Check("weekly layout", "A week on one page?", "Fill a sample week on the spread.",
              "How many lines for each weekend day?", "Room for your busiest day?", "handwriting or task count", "the weekly spread with a fictional example in consistent handwriting")),
    "volume": (
        Check("日常饮用量", "早上这杯，换杯装得下吗？", "把常喝的量倒进量杯，看看刻度。",
              "倒进新杯，看杯沿和剩余量。", "你习惯留多少空？", "杯口宽度或留空习惯",
              "常用杯的水位、透明量杯刻度和倒入目标杯的连续实拍，标称容量另核对包装"),
        Check("room for a usual drink", "Will your morning coffee fit?", "Measure your usual pour with water.",
              "Watch the rim and what remains.", "How much room do you leave?", "rim width or headroom",
              "the usual fill level, measuring jug and continuous pour into the actual cup. Verify rated capacity separately")),
    "finish": (
        Check("防水等级和适用条件", "小雨和大雨，能一样算吗？", "先对款号，看材质说明写的是防泼水还是防水。",
              "再看接缝处有没有说明。", "没注明，先问清楚。", "面料和接缝的要求不同",
              "同款面料、防水等级及接缝说明，不以水珠照片证明整件防水"),
        Check("water resistance", "Drizzle or downpour?", "Check the model and read the exact water resistance rating.",
              "Does it cover the seams too?", "If unclear, ask first.", "different seam and fabric ratings",
              "model-specific fabric and seam ratings. A droplet photo cannot verify the whole item")),
    "warmth": (
        Check("保温条件", "早上装的水，午休还热吗？", "先找同款温度记录，核对起始水温和水量。",
              "再对照室温和放置时间。", "条件不同，别直接比。", "装水量和环境温度不同",
              "同款且可查的起始水温、环境温度、装水量和测温时间，缺资料不展示结果"),
        Check("heat retention", "Still warm by lunch?", "Find a test for this model. Check starting temperature and fill level.",
              "Compare room temperature and elapsed time.", "Match conditions before comparing.", "differences in room temperature or fill",
              "verified temperatures, fill, ambient conditions and timing. Do not infer performance without a record")),
    "wash": (
        Check("机洗限制", "能机洗吗？先找洗标。", "对上同款货号，找洗标上的水洗说明。",
              "手洗和机洗，别看混了。", "没写清，先问再洗。", "配件和主体的洗护要求不同",
              "同款货号、洗标全貌及说明书的机洗限制。缺洗标时先向商家索取同款洗标，不下水演示"),
        Check("machine washing", "Machine wash or hand wash?", "Match the model to its care label.",
              "Look for any hand-wash restriction.", "No label? Ask before washing.", "different care needs for the parts",
              "the model code, whole care label and machine-washing instructions. Request a photo of the label if missing. Do not demonstrate washing")),
    "dishwasher": (
        Check("洗碗机适用范围", "这只杯子能进洗碗机吗？", "先找杯底标记，再对说明书。",
              "杯盖和杯身，分开看。", "没写清，先问再洗。", "配件的清洁要求",
              "同款杯底标识和说明书的洗碗机适用条件，缺说明不演示清洗"),
        Check("dishwasher instructions", "Can this cup go in the dishwasher?", "Match the base mark to the care guide.",
              "Check each part separately.", "If unclear, ask before washing.", "accessory care",
              "the base marking and dishwasher instructions for this model. Do not demonstrate washing without confirmation")),
    "heat": (
        Check("杯身温度", "这只杯子拿着烫手吗？", "先看材质和适用温度。",
              "再看同条件的测温记录。", "只看手握，判断不了。", "水温和握持位置",
              "同款材质说明、测温位置与可靠记录，避免用手试温"),
        Check("surface temperature", "Does the cup feel hot?", "Check the material and rated temperature.",
              "Compare readings under matching conditions.", "A grip alone tells little.", "liquid temperature or grip",
              "the material, measurement point and verified readings. Do not test by touch")),
    "stain": (
        Check("杯壁茶渍", "喝完茶，杯壁会留印吗？", "同一种茶，记下浸泡时间。",
              "洗前洗后，同光线看杯壁。", "这次只看这一杯。", "茶种和清洁方式",
              "同款杯壁在相同光线下清洗前后的近照及浸泡时长"),
        Check("tea stains", "Does tea leave a mark?", "Use one tea and record the steep time.",
              "Compare before and after washing.", "This shows one trial.", "tea or cleaning method",
              "matching close-ups of the inside before and after washing under equal light, with steep time")),
    "leak": (
        Check("密封条件", "拧紧杯盖，还会漏水吗？", "先对准型号，看看密封圈。",
              "按说明检查杯口有没有水迹。", "看清适用条件再选。", "装配或摆放方式",
              "同款带盖实物、密封圈与说明允许的常温水检查全过程，无盖款不演示密封"),
        Check("lid seal", "Does the lid leak?", "Check the model and seal first.",
              "Check the rim for drips as directed.", "Check the limits before choosing.", "assembly or orientation",
              "the fitted lid and seal during a permitted room-temperature water check. Skip for lidless cups")),
    "battery": (
        Check("续航条件", "通勤一趟，要用多少电？", "记下起始电量和使用模式。",
              "到站对照时间和剩余电量。", "你的设置一样吗？", "音量、模式或电池状态",
              "同一设备同模式下起止时间与电量的实拍记录，不外推整机续航"),
        Check("battery use", "How much charge for one commute?", "Note the starting charge and settings.",
              "Check time and charge on arrival.", "Same settings as yours?", "volume, mode or battery condition",
              "start and end times and charge on the same device and settings, without inferring full battery life")),
    "case": (
        Check("带壳适配", "套上厚壳，手机还能放稳吗？", "先量手机底边，记得把壳算上。",
              "再比托槽内宽，卡住就换宽些的。", "放到底后，轻点真机屏幕看晃不晃。", "手机宽度与支架角度", "同型号手机带壳放上支架时的侧面接触点"),
        Check("case clearance", "Will it fit with the case on?", "Measure the bottom edge with the case on.",
              "If the edge catches, try a wider slot.", "Tap your screen. Does the phone wobble?", "phone width or stand angle", "a side view of the phone and case resting on the stand")),
    "identity": (
        Check("在重要场合表达自己的风格", "第一次见面，想给人什么印象？", "把它和你常用的那一件轮流搭上。",
              "让朋友各说一个印象。", "选更像自己的。", "场合要求或熟悉感", "同一场合下新旧搭配的全身对照"),
        Check("expressing personal style", "What impression feels right?", "Try this and your usual piece in the same setting.",
              "Ask a friend for one word each.", "Which feels like you?", "dress codes or familiarity", "two looks in the same setting")),
    "taste": (
        Check("找到合口味的甜度", "吃到最后，还合口味吗？", "如果能试吃，先尝原味，再搭常喝的饮品。",
              "比一比第一口和最后一口。", "按自己的口味选。", "份量或搭配的饮品", "同款试吃条件与配料说明，配料表不能代替口感"),
        Check("a preferred sweetness", "How does the last bite taste?", "If sampling is available, try it alone and with a usual drink.",
              "Compare first and last bites.", "Choose to taste.", "portion or beverage", "sample availability and ingredients, which alone cannot establish taste")),
    "gift": (
        Check("礼物能融入日常", "拆完礼物，明天还会用吗？", "想想收礼的人明早会在哪儿用它。",
              "放到那儿，试试顺不顺手。", "按对方的习惯挑。", "送礼预算或交付时间", "收礼人的日常场景和实物大小"),
        Check("a gift that fits daily life", "What happens after unwrapping?", "Picture where they would use it tomorrow.",
              "Try it there and check the fit.", "Choose for their routine.", "gift budget or timing", "actual scale in a daily setting")),
    "style": (
        Check("搭配效果", "喜欢这个颜色，怎么搭？", "找一件平时常穿的，放在旁边。",
              "同一束光下，退一步看整体。", "选你还想再搭一次的颜色。", "光线、拍摄滤镜或可选款色", "同一光线下的实物配色对照"),
        Check("styling", "Does this color go with yours?", "Put it next to a favorite outfit.",
              "Step back and compare in the same light.", "Pick the pairing you would wear again.", "lighting or color availability", "the real colors under matching light")),
    "repeat": (
        Check("再买到上次喜欢的那款", "上次喜欢的是哪一款？", "翻出上次的包装，对一下品名和规格。",
              "再看这次的版本和批次。", "有变化，先问清差别再补货。", "补货方便或当期促销", "新旧包装的规格与批次"),
        Check("finding the same variant again", "Which one did you like last time?", "Check the name and size on the old pack.",
              "Compare versions and batches.", "Ask what changed.", "availability or a promotion", "old and new packaging and batch details")),
    "hands": (
        Check("腾不出手时也能取用", "手里有东西，还好拿吗？", "照平时的放法，用一只手试一次。",
              "换回老办法，哪步要换手？", "看看哪种更顺手。", "摆放位置或熟练程度", "同一人用新旧两种方法单手操作的连续画面"),
        Check("one-handed use", "Only one hand free?", "Try it with your usual setup and one hand.",
              "Which way needs two hands?", "Pick the easier sequence.", "placement or practice", "one-handed trials with the old and new setup")),
    "capacity": (
        Check("装下随身物品又方便取出", "都装下了，好拿吗？", "把常带的东西装好，先别调换顺序。",
              "从底部取一件，看要先拿出几件。", "再用旧包试一次。", "收纳习惯或携带重量", "同一组物品在新旧包里的装取过程"),
        Check("packing and access", "It fits, but can you reach it?", "Pack your usual things in the usual order.",
              "Count what comes out to reach the bottom.", "Try it with your old bag too.", "packing habits or weight", "the same items in both bags")),
    "offline": (
        Check("断网时的操作方式", "怎么看是不是真断网？", "先核对型号、版本和断开的网络。",
              "断网标志和操作，要同框。", "再看能不能用。", "设备版本或本地连接方式", "同版本设备断开外网后的连续操作与结果"),
        Check("offline use", "How do you verify offline use?", "Check the model, version and network that was disconnected.",
              "Watch the network icon during the test.", "Check what still works.", "device version or local connection", "an uninterrupted test without internet access")),
    "size": (
        Check("尺寸", "大小合适吗？", "拿件大小合适的，量一下最在意的那一处。",
              "同一位置、同一单位，比一比。", "没标位置，先问清。", "款式偏好", "同款尺寸图和量尺起止点"),
        Check("size", "Will it fit?", "Measure the part that matters on one that fits.",
              "Match points and units.", "Ask for missing measurements.", "style preference", "the size chart and measurement points")),
    "delivery": (
        Check("到货时间", "赶得上要用的那天吗？", "按款式和地区查预计送达日期。",
              "要看送达，别只看发货日。", "时间没写清，先确认再订。", "取货是否方便", "对应地区的预计送达日期"),
        Check("arrival date", "Will it arrive in time?", "Select the variant and delivery area.",
              "Check arrival against your deadline.", "No estimate? Ask before ordering.", "pickup convenience", "the delivery estimate for that area")),
    "price": (
        Check("到手总价", "同一款，最后要付多少？", "选同一规格和数量，再看结算页。",
              "算上运费和必付费用，看总额。", "按这个总额和预算比一比。", "规格或运费不同", "同规格、同数量的结算明细"),
        Check("total cost", "What will you actually pay?", "Match the variant and quantity at checkout.",
              "Check the total including shipping and required fees.", "Check your budget.", "different variants or shipping fees", "an itemized checkout for that variant and quantity")),
    "return": (
        Check("退换条件", "不合适，退换要花多少？", "找到这款的退换说明，先看哪些情况能退。",
              "再对照申请期限和运费由谁承担。", "缺一项，先问清再决定。", "申请步骤太多", "适用款的退换条款和期限"),
        Check("returns", "What would a return cost?", "Look up which returns are eligible for this item.",
              "Check deadlines and shipping fees.", "Ask about missing terms before ordering.", "too many steps", "the applicable return terms and deadline")),
    "use": (
        Check("实际使用", "这一步，怎么看效果？", "找同款在相同条件下的完整演示。",
              "看中途有没有换条件。", "条件不同，先问清再判断。", "使用环境不同", "同型号连续操作前后的画面"),
        Check("use conditions", "How can you check the result?", "Find a full demo of this model in matching conditions.",
              "Watch for changes in setup.", "If conditions differ, ask first.", "different usage conditions", "an uninterrupted demo of the same model")),
    "detail": (
        Check("款式细节", "两款看着像，怎么选？", "挑一处你在意的细节，把两张实物图放在一起。",
              "对准同一位置放大看，核对款号。", "看不清，先要近照。", "预算限制", "相同角度的实物近照和款号"),
        Check("design details", "Which one should you choose?", "Compare a detail in two product photos.",
              "Zoom in. Check the variant.", "Ask for a close-up.", "budget constraints", "matching close-ups and variant codes")),
}
TOPICS = {
    "pump": r"按一次|泵头|one pump|per pump",
    "swatch": r"薄涂|叠涂|试色|one coat|swatch",
    "resistance": r"阻力|resistance",
    "week": r"周计划|一周安排|whole week|weekly layout",
    "volume": r"多少(?:毫升|水|咖啡)|饮用量|能装多少|咖啡装|\b(?:hold my usual|how much (?:water|coffee|tea|can it hold)|how many (?:ml|ounces)|capacity)\b",
    "dishwasher": r"洗碗机|\bdishwasher\b",
    "finish": r"防水|防泼水|\bwater[ -]?(?:proof|resistant|resistance)\b",
    "warmth": r"保温(?!杯|瓶|壶|袋|箱)|保冷|heat retention|stay (?:hot|warm)",
    "wash": r"机洗|洗衣机|洗标|水洗|手洗|\b(?:machine[- ]wash(?:able|ing|ed)?|washing machine|hand[- ]wash(?:ing)?)\b",
    "heat": r"烫手|隔热|[杯瓶]身温度|hot to (?:hold|touch)|too hot",
    "stain": r"茶[垢渍]|留[印渍]|\bstain(?:s|ing|ed)?\b",
    "leak": r"密封|漏水|漏液|防漏|first drip|lid seal|\bleak(?:s|ing|proof)?\b",
    "battery": r"续航|电量|\bbattery\b",
    "case": r"手机壳|带壳|phone case|case on",
    "identity": r"像我自己|显得专业|不想太高调|个人风格|有辨识度|personal style|look professional",
    "taste": r"怕腻|太甜|甜度|甜不甜|too sweet|sweetness",
    "gift": r"礼物|送礼|送给|纪念|乔迁|\bgift\b|housewarming",
    "style": r"搭配|配色|穿搭|喜欢.{0,8}(?:颜色|款式)|outfit|pair with|love this colou?r",
    "repeat": r"复购|回购|又买|再买|补货|buy again|bought .*again|restock",
    "hands": r"单手|一只手|一手拿|腾不出手|取卡|门卡|闸机|刷卡|\b(?:one[ -]hand(?:ed)?|transit pass|train pass|fare card|metro card|turnstile)\b",
    "capacity": r"大容量.{0,8}包|包.{0,8}容量|装得下|装不下|large.capacity bag",
    "offline": r"断网|离线|没网|offline|without (?:wi-?fi|internet)",
    "size": r"尺[码寸]|测量|量了|量过|量哪|大小|多大|合身|合不合适|袖长|腰围|\b(?:fit|fits|size|sizing|measurements?)\b",
    "delivery": r"送达|送到|到货|发货|收到|收不到|快递|物流|自提|送不[到达]|\b(?:delivery|deliver|arriv\w*|dispatch|pickup)\b",
    "return": r"退换|退货|退款|能退|\b(?:returns?|refunds?)\b",
    "price": r"多少钱|价格|价钱|报价|费用|运费|太贵|预算|\b(?:how much|price|cost|expensive|budget|shipping fee)\b",
    "use": r"效果|实测|性能|使用|怎么用|功能|承重|耐用|\b(?:durability|performance|work[s]?)\b",
}


def subject_text(text):
    # Audience descriptions and CTAs are instructions, not product claims.
    pitch = re.findall(r"^(?:选题|开场口播|开场字幕|Topic|Angle|Title|Opening line|Opening caption)\s*·\s*(.+)$", text, re.M | re.I)
    if pitch:
        return " ".join(pitch)
    return re.sub(r"(?:渠道|受众|目标|平台|\bchannel|\baudience|\bgoal)\s*[:：][^。./\n]*[。./]?", "", text, flags=re.I).strip()


def topic(text):
    # The question following a product description takes priority over its attributes.
    clauses = re.split(r"[,，。!！;；\n]", text)
    for clause in reversed(clauses) if len(clauses) > 1 else ():
        if QUESTION.search(clause):
            key = topic(clause)
            if key != "detail":
                return key
    matches = [(m.start(), key) for key, pattern in TOPICS.items() if (m := re.search(pattern, text, re.I))]
    # A named demonstration is more precise than a generic "how much" or "use".
    return min(matches, key=lambda x: (x[1] in {"use","price","style","size"}, x[0]))[1] if matches else "detail"


DESIRE = re.compile(r"喜欢|想要|想和|想送|想搭|希望|为了|想单手|想给|很爱|想再|想显得|想穿|想看起来|\b(?:i love|i want|i wish|i like|looking for)\b", re.I)
REPEAT = re.compile(r"又买了|回购了|复购了|再次下单|bought .*again|ordered .*again", re.I)
QUESTION = re.compile(r"[?？]|多少|怎么|能否|是否|吗|\b(?:how (?:much|many|do|can)|where can|can (?:i|this|it|you)|is (?:it|this)|does (?:it|this))\b", re.I)
WORRY = re.compile(r"担心|害怕|(?<!哪)怕|顾虑|太贵|超预算|\b(?:worried|afraid|concerned|too expensive)\b", re.I)
STOP = re.compile(r"别发|别联系|不要再联系|不想合作|拒绝合作|别再联系|不要联系|请勿打扰|别骚扰|取消订阅|\b(?:unsubscribe|stop (?:contacting|messaging|sending)|(?:don['’]t|do not|never) (?:contact|message|send|text)|no more messages)\b", re.I)
REFUSAL = re.compile(r"不(?:想|准备|打算|会|愿意)(?:再)?(?:买|购买|下单)|不要买|不买了|拒绝购买|暂时不买|\b(?:not interested|stop (?:messaging|sending)|(?:don['’]t|do not|never|did not) want to buy|never (?:buying|again)|won['’]t buy)\b", re.I)
SWITCH = re.compile(r"改成了|改买了|换成了|选了别|选了(?:门店)?自提|放弃了|取消了|\b(?:switched to|chose .*instead|cancelled|canceled)\b", re.I)
BOUGHT = re.compile(r"(?<![没未不])(?:下单了|买了|付款了)|已(?:经)?(?:下单|买|付款)|\b(?:i bought|i ordered|i paid|placed an order)\b", re.I)
NOT_BOUGHT = re.compile(r"没(?:有)?(?:买|下单|付款)|未(?:买|下单|付款)|\b(?:did not|didn['’]t) (?:buy|order|pay)\b", re.I)
INTENT = re.compile(r"哪里买|怎么买|想买|求链接|求购买|准备下单|where (?:can i |to )?buy|(?<!not )(?<!n't )want to buy|order link|link please", re.I)
CONDITION = re.compile(r"如果|要是|假如|除非|才会|否则|\b(?:if|unless|would)\b", re.I)
CONTACT = re.compile(r"(?<![\d-])(?!\d{4}-\d{2}-\d{2})\+?\d[\d ()-]{7,}\d(?!\d)|@[\w.-]+")


@dataclass(frozen=True)
class Observation:
    source: str
    text: str
    topic: str
    question: bool
    worry: bool
    choice: str
    intent: bool
    desire: bool

    def label(self, t):
        choices = {
            "switch": t("自述改变选择", "reported change of choice"),
            "not_bought": t("自述未购", "reported no purchase"),
            "repeat": t("自述复购", "reported repeat purchase"),
            "bought": t("自述已购", "reported purchase"),
            "refusal": t("拒绝，停止推销", "declined, stop outreach"),
            "conditional": t("条件表达", "conditional statement"),
            "": t("后续选择未知", "subsequent choice unknown"),
        }
        signals = []
        if self.question:
            signals.append(t("询价", "price inquiry") if self.topic == "price" else t("提问", "question"))
        if self.worry:
            signals.append(t("表达顾虑", "concern expressed"))
        if self.desire:
            signals.append(t("偏好或期望", "preference or goal"))
        if self.intent:
            signals.append(t("购买意向线索", "interest signal"))
        return " · ".join([*signals, choices[self.choice]])


def observe(source, text):
    question = bool(QUESTION.search(text))
    choice = ""
    if CONDITION.search(text) and not STOP.search(text):
        choice = "conditional"
    elif STOP.search(text) or REFUSAL.search(text):
        choice = "refusal"
    else:
        # A follow-up question need not cancel a prior statement in the same review.
        for clause in re.split(r"[，,。.!！;；\n]|但是|后来|然后|\b(?:but|then)\b", text, flags=re.I):
            if QUESTION.search(clause):
                continue
            if SWITCH.search(clause):
                choice = "switch"
            elif NOT_BOUGHT.search(clause):
                choice = "not_bought"
            elif REPEAT.search(clause):
                choice = "repeat"
            elif BOUGHT.search(clause):
                choice = "bought"
    # Quoted or negated requests and "if" clauses are not buying signals.
    positive = re.sub(r"(?:并不|不是|不|没(?:有)?|无意)(?:太|再|很|打算|准备)?(?:想买|准备下单|求链接|求购买|想要|喜欢|希望|想)|"
                      r"\b(?:don['’]t|do not|didn['’]t|did not|never|not)\s+(?:really\s+)?(?:want|like|love|wish|looking for)\b", "", text, flags=re.I)
    intent = not choice and bool(INTENT.search(positive))
    unnegated = re.sub(r"(?:不再|没有|不|没|无)(?:担心|怕|顾虑)|(?:not|never) (?:worried|afraid|concerned|too expensive)", "", text, flags=re.I)
    desire = choice != "refusal" and bool(DESIRE.search(positive))
    concern = WORRY.search(unnegated)
    # A stated constraint can follow the occasion ("a gift, but worried about delivery").
    focus = topic(unnegated[concern.start():]) if concern else "detail"
    return Observation(source, CONTACT.sub("[contact]", privacy.scrub(text)),
                       topic(text) if focus == "detail" else focus, question,
                       bool(concern), choice, intent, desire and not intent)


def review_rows(reviews, product, snapshot, scope, t):
    for index, review in review_samples(reviews, scope):
        day = review.get("date")
        source = f'{product} · {snapshot} #{index} · ' + (day or t("评价日期未知", "review date unknown"))
        yield source, review["text"]


def observations(rows):
    unique = {}
    for source, text in rows:
        normalized = " ".join(text.split()).casefold()
        if normalized and normalized not in unique:
            unique[normalized] = observe(source, text.strip())
    return list(unique.values())


def priority(item):
    # A reported choice or a counterexample is worth reading before a bare question.
    return (item.choice in ("switch", "not_bought"), item.choice in ("bought", "refusal", "repeat"), item.worry, item.desire, item.question, item.intent)


def report(items, raw_count, pasted, t):
    if not items:
        return t("没有可用评论样本。可粘贴一行一条的已授权评论。", "No comment samples are available. Paste authorized comments on separate lines.")
    counts = sentiment([{"text":s.text} for s in items])["counts"]
    buying = sum(s.intent for s in items)
    questions = sum(s.question for s in items)
    title = t("粘贴的评论", "Pasted comments") if pasted else t("关联商品评价（独立于达人评论）", "Linked product reviews (separate from creator comments)")
    lines = [f"{title} · {raw_count}",
             t(f"忽略空白差异和英文大小写，去重后共 {len(items)} 条，按文本统计，无法推算人数或订单。",
               f"{len(items)} unique texts after normalizing whitespace and case. People and orders cannot be counted from these texts."),
             t(f"购买意向线索 {buying}，提问线索 {questions}。词典情绪 · 正向 {counts.get('positive',0)}，负向 {counts.get('negative',0)}，混合 {counts.get('mixed',0)}，未识别 {counts.get('unknown',0)}。",
               f"Purchase-language matches {buying}, question signals {questions}. Lexicon sentiment · positive {counts.get('positive',0)}, negative {counts.get('negative',0)}, mixed {counts.get('mixed',0)}, unclassified {counts.get('unknown',0)}."),
             t("样本摘录 · 优先看自述选择、顾虑与偏好", "Excerpts · choices, concerns and preferences first")]
    for item in sorted(items, key=priority, reverse=True)[:5]:
        excerpt = item.text[:180] + ("…" if len(item.text) > 180 else "")
        lines.append(f"• {item.source} · {item.label(t)}\n  {excerpt}")
    if any(s.topic == "price" and s.question for s in items):
        lines.append(t("询价不能证明嫌贵。", "Asking the price alone does not establish an objection."))
    lines.append(t("自述需与同一笔授权记录核对，不能据此认定成交或流失原因。",
                   "Verify self-reports against the corresponding authorized records. Causes of purchase or loss remain unknown."))
    return "\n".join(lines)


DRINKWARE = re.compile(r"杯|水瓶|水壶|\b(?:mug|cup|bottle|flask|tumbler)s?\b", re.I)
BAG = re.compile(r"背包|单肩包|双肩包|托特包|帆布包|挎包|提包|书包|通勤包|腰包|旅行包|手袋|包包|^包$|\b(?:bag|backpack|rucksack|tote|handbag|satchel)s?\b", re.I)
FABRIC = re.compile(r"衫|衣|服|裙|裤|袜|巾|布|垫|鞋|帽|巾|毯|被|枕|床品|玩偶|\b(?:shirts?|coats?|dress|clothes|pants|shoes?|towels?|socks?|jeans|hoodie|jacket|bedding|blanket|mat|pillow)\b", re.I)


def check_for(key, name, t):
    if key == "detail" and DRINKWARE.search(name):
        key = "volume"
    elif key == "detail" and BAG.search(name):
        key = "capacity"
    elif key == "capacity" and DRINKWARE.search(name):
        key = "volume"
    elif key == "volume" and BAG.search(name):
        key = "capacity"
    check = t(*CHECKS[key])
    # A scene is a suggested demonstration, never a claim that it happened.
    if key == "hands" and BAG.search(name):
        return replace(check, question=t("到闸机了，卡好拿吗？", "At the gate. Where’s your pass?"),
                       action=t("一手提早餐，另一手从包里找门卡。", "Hold breakfast in one hand. Find the pass with the other."),
                       compare=t("换个口袋，再走一次。", "Switch pockets and repeat."),
                       next_step=t("哪次不用放下早餐？", "Which keeps breakfast in hand?"),
                       proof=t("同一只包里门卡放在两处的取卡过程", "two trials with the pass in different pockets"))
    if key == "gift" and re.search(r"杯|\b(?:mug|cup)\b", name, re.I):
        return replace(check, question=t("拆完礼物，明早会用吗？", "Will they use it tomorrow?"),
                       action=t("想想对方早晨喝什么，平时用多大的杯子。", "Think about their morning drink and usual cup size."),
                       compare=t("把两只杯子并排看。", "Put both cups side by side."),
                       next_step=t("按日常习惯挑。", "Choose for their routine."),
                       proof=t("礼品杯和常用杯的实物大小对照", "the gift cup next to an everyday cup"))
    return check


def candidates(items):
    return sorted((x for x in items if x.topic != "detail" and x.choice != "refusal"
                   and (x.worry or x.desire or x.question or x.choice in ("conditional", "switch", "not_bought", "repeat"))),
                  key=priority, reverse=True)


def select_check(items, t, name=""):
    choices = candidates(items)
    for item in choices:
        check = check_for(item.topic, name, t)
        if not name or not mismatched(check, name, "", item.text):
            return item, check
    chosen = choices[0] if choices else None
    return chosen, check_for(chosen.topic if chosen else "detail", name, t)


def mismatched(check, name, category, source=""):
    # Require the main product to match, but allow a second object as a prop.
    product = re.match(r"(?:请问|这个|这款|这件|这只|这台|这|the |this )*(.{1,30}?)(?:可以|能|可不可以|能不能|多少|的|适合|支持|\s+(?:is|can|does|cost))", source, re.I)
    if product and not (DRINKWARE.search(source) and BAG.search(source)):
        named = product[1]
        if ((BAG.search(named) and not BAG.search(name)) or
                (DRINKWARE.search(named) and not DRINKWARE.search(name))):
            return True
    specialized = {
        "pump": r"泵|精华|乳液|洗发|护发|洗手液|洁面|pump|serum|lotion|shampoo|cleanser",
        "swatch": r"口红|唇|粉底|眼影|腮红|指甲|彩妆|lip|makeup|foundation|swatch|blush|polish",
        "resistance": r"弹力带|阻力带|拉力带|resistance|exercise band",
        "week": r"手[账帐]|计划|日程|日历|本子|planner|journal|calendar",
        "taste": r"饮料|食品|零食|糖果|咖啡|茶叶|饼干|巧克力|果汁|food|drink|snack|chocolate|juice|coffee|tea\b",
    }
    for key, pattern in specialized.items():
        if check in CHECKS[key]:
            return not re.search(pattern, name + " " + (category or ""), re.I)
    # The case demonstration assumes a stand. A case alone does not imply one.
    if check in CHECKS["case"] and not re.search(r"支架|托架|手机座|stand|holder|dock|mount", name, re.I):
        return True
    if any(check in CHECKS[k] for k in ("dishwasher", "heat", "stain", "leak", "volume", "warmth")):
        return not DRINKWARE.search(name)
    if check in CHECKS["wash"]:
        return not (BAG.search(name) or FABRIC.search(name))
    if check in CHECKS["capacity"]:
        return not BAG.search(name)
    if check in CHECKS["battery"] or check in CHECKS["offline"]:
        if re.search(r"智能|带电|电子|电动|充电|smart|powered|electronic", name, re.I):
            return False
        if DRINKWARE.search(name) or BAG.search(name) or FABRIC.search(name):
            return True
        return bool(re.search(
            r"美妆个护|食品饮料|护肤|精华液|口红|咖啡|衬衫|陶瓷杯|马克杯|\b(?:serum|cosmetics|coffee|shirt|lipstick|mug|ceramic cup)\b",
            name + " " + (category or ""), re.I))
    return False


def shot_hint(reviews, product, snapshot, scope, english, name, category):
    def t(zh, en):
        return en if english else zh
    items = observations(review_rows(reviews, product, snapshot, scope, t))
    item, check = select_check(items, t, name)
    if not item or mismatched(check, name, category, item.text):
        return ""
    return t(f"评价线索 · {item.source}。建议拍{check.proof}。只把评价当选题，生成图不能代替实测。",
             f"Review cue · {item.source}. Film {check.proof}. Use reviews for ideas only. Generated images cannot verify performance.")


def verification(item, check, t, items):
    if items and all(x.choice == "refusal" for x in items):
        return t("样本明确拒绝。停止推销，不再向对方追问。拒绝原因未知。",
                 "The sample declined. Stop outreach. The reason is unknown.")
    if item is None:
        return t("没有足够线索判断购买阻力。访谈最近一次购买和放弃的人，分别问当时想做什么、还比较了什么、最后怎么选。",
                 "There is too little evidence to identify a barrier. Ask recent buyers and non-buyers what they needed, which alternatives they compared and what they chose.")
    if item.choice == "bought" and item.worry:
        return t(f"反例 · {item.source} 提过顾虑，仍自述已购。核对当时如何确认{check.topic}、谁做决定，再查对应的授权订单。",
                 f"Counterexample · {item.source} reported buying despite a concern. Ask how they checked {check.topic}, who decided and verify the matching order.")
    if (item.desire and not item.worry) or item.choice == "repeat":
        return t(f"待验证假设 · 顾客可能想要{check.topic}（依据 · {item.source}）。也要排查{check.alternative}。\n"
                 f"回访时问上次为什么选它、后来实际怎么用、还考虑过什么。如果换回旧款也能满足，就不能当成独有优势。\n"
                 f"试着展示{check.proof}，让顾客自己比较。",
                 f"Hypothesis · {item.source} may value {check.topic}. Check for {check.alternative} too. "
                 f"Ask how they used it and what else they considered. If their old option works as well, the benefit is not distinctive. Show {check.proof}.")
    return t(f"待验证假设 · {item.source}。顾客可能要先确认{check.topic}才会决定。也要排查{check.alternative}。\n"
             f"回访时问上次比较了哪些选项、看过什么、最后怎么选。如果核对后仍因其他条件换款，就要重新判断。\n"
             f"商家先核实{check.proof}。无法满足就明确说明。顾客核对方式 · {check.action}{check.compare}",
             f"Hypothesis · {item.source} mentions {check.topic}. A shopper comparing options might need to check it before choosing. Another explanation is {check.alternative}.\n"
             f"Reconstruct the last comparison. If other constraints still drove a switch, narrow the hypothesis.\n"
             f"Verify {check.proof} first. Customer check · {check.action} {check.compare}")


def gallery(check, name, t):
    """Keep audience copy separate from camera directions on every page."""
    if check in CHECKS["case"]:
        pages = t((("带壳，放得下吗？", "挑手机支架，先看手机底边。", "带壳手机与支架同框，留出托槽"),
                   ("先量带壳厚度", "手机和壳一起量，以底边最厚处为准。", "侧面近拍手机底边与壳边"),
                   ("再比托槽内宽", "底边卡在槽口，就换个更宽的。", "侧拍底边入槽，保留前挡和靠背"),
                   ("放得下，稳不稳？", "用真机试放，轻点屏幕看会不会晃。", "完整呈现手机、支架与底座")),
                  (("Case on. Will it fit?", "Start at the bottom edge.", "Show the phone above the stand"),
                   ("Measure with the case", "Find the thickest part of the bottom edge.", "Show the case in profile"),
                   ("Check the slot", "If the edge catches, try a wider slot.", "Show the slot and both points of contact"),
                   ("Does it wobble?", "Try your phone and tap the screen.", "Include the phone and base")))
    elif check in CHECKS["wash"]:
        pages = t((("这款能机洗吗？", "先把洗标找全。", "实物与标签同框，预留上方标题区"),
                   ("先对货号", "同系列也要核对款式。", "并排展示吊牌与实物货号，遮住订单信息"),
                   ("手洗还是机洗？", "同时看温度和程序限制。", "正对洗标拍全所有符号，禁用生成文字替换原标"),
                   ("没标清怎么办？", "索取同款洗标，问清再洗。", "实物平铺，配商家已确认的洗护说明，未核实不下水")),
                  (("Machine washable?", "Start with the whole care label.", "Keep the product and tag together"),
                   ("Match the code", "Check the exact variant.", "Show both labels without order details"),
                   ("Hand or machine?", "Check cycle and temperature limits.", "Photograph the real label. Never reconstruct the symbols"),
                   ("Missing a label?", "Request a photo before washing.", "Lay out the product with verified instructions. Skip any wash demo")))
    else:
        pages = zip((check.question, check.action, check.compare, check.next_step),
                    ("",) * 4, t(("白底主图，三分之四机位保留型号", check.proof, "场景图，固定机位呈现同条件下的对照", "比例图，保留同款实物与适用条件"),
                                  ("White packshot with the model visible", check.proof, "Show use under matched conditions", "Show the scale and limitations of this variant")))
    intro = t(f"系列图拍摄提示词 · 以 {name} 的授权实物图为参考，四图保持同款、颜色和标识。上方留白，标题另排。仅标注核实的实测值。生成图不得作为效果证据。",
              f"Image series · Use a licensed reference of {name}. Preserve the variant, color and marks. Leave space above for type. Add only verified measurements. Generated images do not prove performance.")
    return "\n".join([intro, *(f"{i}. {shot} ｜ " + " ｜ ".join(filter(None, (title, sub)))
                                  for i, (title, sub, shot) in enumerate(pages, 1))])


@dataclass(frozen=True)
class Publication:
    channel: str
    audience: str
    goal: str

    @classmethod
    def parse(cls, text):
        def match(field, options):
            value = re.search(rf"(?:{field})\s*[:：]\s*([^。./\n]+)", text, re.I)
            words = value[1] if value else text
            return next((key for key, pattern in options if re.search(pattern, words, re.I)), "")
        channel = match(r"渠道|平台|\bchannel", (("live", r"直播|\blive(?:stream)?\b"),
                         ("note", r"小红书|种草笔记|xiaohongshu|rednote"),
                         ("short", r"短视频|short video|抖音|tiktok|douyin|reels|\bshorts\b")))
        audience = match(r"受众|\baudience", (("parent", r"宝妈|宝爸|带娃|家长|\b(?:moms?|mums?|dads?|parents?)\b"),
                          ("commute", r"通勤|地铁|上班族|\b(?:commut\w*|subway|office workers?)\b"),
                          ("student", r"学生|校园|上课|\bstudents?\b")))
        goal = match(r"目标|\bgoal", (("save", r"收藏|\b(?:saves?|bookmark)\b"),
                      ("click", r"商品点击|点进商品|商品详情|点击商品|product (?:page|clicks?)"),
                      ("engage", r"评论互动|评论区|引导评论|^评论$|comments?|engagement")))
        return cls(channel, audience, goal)

    def close(self, t, default):
        if self.goal == "save":
            return t("收藏起来，下次照着试。", "Save this for your next try.")
        if self.goal == "click":
            return t("点开商品页，先对款号。", "Open the listing and match the model.")
        if self.goal == "engage":
            return t("评论里说说，你会怎么选？", "Which would you pick? Tell me below.")
        return default


def social_post(check, name, style, card, t):
    """Write for the viewer. Production directions stay in the evidence note."""
    live = style.channel == "live"
    note = style.channel == "note"
    if card:
        lead = {
            "parent": t("带娃出门前，", "Heading out with the kids? "),
            "commute": t("早高峰赶地铁，", "On the morning commute, "),
            "student": t("赶早课时，", "Running to class? "),
        }.get(style.audience, t("出门时，", "On your way out, "))
        if re.search(r"[\u3400-\u9fff]", name):
            name = t(name, "backpack" if "背包" in name else "bag")
        parent = style.audience == "parent"
        first = t("一只手扶着童车，" if parent else "一只手拎着早餐，",
                  "With one hand on the stroller, " if parent else ("With breakfast in one hand, " if style.audience == "student" else "with breakfast in one hand, "))
        title = t(f"{name}里的门卡，单手够得着吗？", f"Can you reach the pass in your {name} with one hand?")
        if live:
            return lead + t(f"{first}另一只手怎么拿门卡？帮我选一下，{name}先试哪个位置？"
                            "咱们从打开包那一步看起。摸到卡以后，再看能不能单手拿出来。",
                            f"{first}how do you get your pass out? Pick a spot in this {name} for me to try first. "
                            "Watch from the moment I open the bag. Can I pull the card out without switching hands? ") + style.close(
                                t, t("想看换哪边？", "Which side should I try next?"))
        intro = lead + first + t("另一只手还要刷卡。", "you still need to tap your pass. ")
        if note:
            return title + "\n\n" + intro + t(
                "挑包时，带上平时那张卡。\n① 照常背好包，先试最常放的位置。\n② 别急着换手，看看卡在哪一步。打开包，还是抽出卡？\n③ 换个能放卡的位置，再试一遍。\n",
                "Take your own pass when trying a bag.\n1. Wear the bag as usual and start with your regular spot.\n"
                "2. Notice when you need your other hand. Opening the bag or pulling the card out?\n3. Try another spot if it fits.\n") + style.close(
                    t, t("你习惯把门卡放哪儿？", "Where do you keep yours?"))
        return intro + title + t("照平时背好，从开包试到抽出卡。哪一步需要换手？",
                                " Try it from opening the bag to pulling out the card. When do you need both hands? ") + style.close(
                                    t, t("换个位置再试一次。", "Try a different spot."))
    question, step, contrast = check.question, check.action, check.compare
    if check in CHECKS["case"]:
        question = {
            "commute": t("上班路上用厚壳，到了工位还得拆吗？", "Do you have to take the case off when you get to your desk?"),
            "student": t("在书桌上看网课，手机带壳放得稳吗？", "Watching a class at your desk? Will the phone fit with its case on?"),
            "parent": t("给家里人打视频，手机套着厚壳能立稳吗？", "On a family video call, will your phone sit securely in its case?"),
        }.get(style.audience, question)
        step = t("套好手机壳，量底边最厚的地方。", "Measure the thickest part of the bottom edge with the case on.")
        contrast = t("再量支架托槽的内宽。底边卡在槽口，就试试宽一点的。", "Compare it with the slot width. If the edge catches, try a wider slot.")
        trial = t("能落到底，再轻点屏幕，看看底座跟不跟着晃。", "If it seats fully, tap the screen and check the base for wobble.")
        end = style.close(t, t("你的手机平时用厚壳还是薄壳？", "Do you use a thick or thin case?"))
        if note:
            return t(f"{name}｜带壳试放，先量两处\n\n{question}\n① {step}\n② {contrast}\n\n{trial}\n{end}",
                     f"{name} | Two measurements for a case-on fit\n\n{question}\n1. {step}\n2. {contrast}\n\n{trial}\n{end}")
        if live:
            return t(f"{question}用厚壳的帮我选一下，先试哪只手机？咱们把{name}转到侧面，"
                     f"看底边能不能落到托槽里。{trial}{end}",
                     f"{question} Pick a phone for me to try on this {name}. Let’s look at the slot from the side. {trial} {end}")
        return t(f"{question}把手机壳留着，量一下底边最厚的地方，再和{name}的托槽内宽比一比。{trial}{end}",
                 f"{question} Leave the case on. Compare the bottom edge with the slot in this {name}. {trial} {end}")
    if check in CHECKS["wash"] and BAG.search(name):
        question = {
            "commute": t("天天背去上班，包带脏了能机洗吗？", "Can you machine-wash your work bag when the straps get dirty?"),
            "student": t("书包背了一学期，能直接机洗吗？", "A term of classes later, can this bag go in the wash?"),
            "parent": t("带娃出门弄脏了包，能机洗吗？", "Can you machine-wash the bag after a messy day out with the kids?"),
        }.get(style.audience, question)
    end = style.close(t, check.next_step)
    if style.goal and check in CHECKS["wash"]:
        end = t("看不清洗标，先问再洗。", "No clear label? Ask before washing. ") + end
    if live:
        return t(f"{question}拿这款{name}给大家看。{step}{contrast}还有哪儿想看仔细点？{end}",
                        f"Let’s look at this {name} together. {question} {step} {contrast} What should I show up close? {end}")
    if note:
        return t(f"{name}｜{question}\n\n① {step}\n② {contrast}\n\n{end}",
                 f"{name} | {question}\n\n1. {step}\n2. {contrast}\n\n{end}")
    return t(f"{question}拿{name}举个例子。{step}{contrast}{end}",
             f"{question} Take this {name}. {step} {contrast} {end}")


def draft(check, t, *, name="", community=False, seconds=15, brief=""):
    name = name if len(name) <= 50 and usable_copy(name) and "\n" not in name else ""
    style = Publication.parse(brief)
    card = bool(BAG.search(name)) and check == check_for("hands", name, t)
    if community and (style.channel or style.audience or style.goal or card):
        return social_post(check, name or t("这款", "this item"), style, card, t)
    if community and check in CHECKS["wash"]:
        return t(f"{name or '这款'}能不能机洗？翻出洗标，先核对是不是同一个货号。看清手洗还是机洗，再看水温和程序。"
                 "找不到标签，就请商家发一张同款洗标的近照，确认后再洗。",
                 f"Can your {name or 'item'} go in the washing machine? Match the code on the label first. "
                 "Check for hand-wash restrictions, cycle and temperature. Missing the tag? Ask for a photo of the same model’s label before washing.")
    if community and check in CHECKS["case"]:
        return t(f"买{name or '手机支架'}前，别只看裸机厚度。手机套上壳，量一下底边最厚的地方，再跟支架托槽的内宽比一比。"
                 "如果底边卡在槽口，就换个更宽的。能落到底，再用自己的手机试试，轻点屏幕会不会晃？",
                 f"Shopping for {name or 'a phone stand'}? Measure the thickest part of the bottom edge with your case on. "
                 "Compare it with the inside width of the slot. If the edge catches, try a wider slot. "
                 "Once the phone sits flush, tap the screen and check for wobble.")
    if community:
        lead = t(f"挑{name}时，", f"Considering {name}? ") if name else ""
        return lead + t("", " ").join([check.question, check.action, check.compare, check.next_step])
    boundaries = (0, 3, 9, 12, 15) if seconds == 15 else (0, 3, 12, 20, 25)
    actions = t((f"让{name or '所选款'}和款号同框，聚焦{check.topic}",
                 f"展示{check.proof}", f"固定机位拍对照，{check.compare}", "保留实际结果和适用条件"),
                (f"Frame {name or 'the variant'} for {check.topic}",
                 f"Show {check.proof}", f"Hold the camera still. {check.compare}", "Hold on the actual result and conditions"))
    if check in CHECKS["case"]:
        if seconds == 15:
            boundaries = (0, 3, 7, 11, 15)
        actions = t((f"{name or '手机支架'}与带壳手机同框，底边悬在托槽上方", "转到侧面，近看壳边与手机叠在一起的厚度",
                     "沿靠背放下手机，侧拍底边与托槽的接触位置", "回到全景，保留底座和手机，示意画面不作稳定性结论"),
                    (f"Hold the phone in its case above {name or 'the stand'}", "Show the combined thickness at the bottom edge in profile",
                     "Lower the phone into the slot, keeping the contact point visible", "Pull back to include the base. An illustration cannot verify stability"))
    elif check in CHECKS["capacity"]:
        actions = t((f"俯拍{name or '背包'}，把日常物品逐件摆在旁边", "先放钥匙，再按平时顺序收好其他物品，保留开口和双手",
                     "尝试取出钥匙，旁边排好为此拿出的物品", "同一组物品换旧包试，俯拍并排的取物结果"),
                    (f"Lay everyday items beside the {name or 'bag'}", "Pack keys first. Keep both hands and the opening in frame",
                     "Retrieve the keys. Line up what came out first", "Repeat with the old bag and compare both sets of items"))
    elif check in CHECKS["volume"]:
        actions = t((f"常用杯和{name or '目标杯'}齐平侧拍", "常温水装到日常水位，倒入量杯，平视刻度",
                     "同一份水倒进目标杯，接近杯沿即停", "量杯和目标杯同框，保留实际余量"),
                    (f"Line up a familiar cup and {name or 'the target cup'}", "Measure a usual pour of water at eye level",
                     "Pour into the new cup, stopping below the rim", "Keep both vessels and the remainder in view"))
    elif card:
        parent = style.audience == "parent"
        occupied = t("扶着停稳的空童车", "hold a parked, empty stroller") if parent else t("拎着早餐", "hold breakfast")
        actions = t((f"侧拍{name}，一手{occupied}，另一手伸向包口，不露卡面信息",
                     "固定机位，从开包到取出门卡一镜到底。保留停顿，超时延长，不加速",
                     "回看取卡动作，停在换手或顺利抽出卡的瞬间",
                     "拉回全景，同时保留门卡和被占用的手，只说这次观察到的结果"),
                    (f"Show the {name}. With one hand, {occupied}. Keep pass details hidden",
                     "Keep both hands in one uncut take from opening the bag to retrieving the pass. Extend if needed",
                     "Replay and freeze at the grip change or the moment the pass comes out",
                     "Show both hands and the pass. Report only this attempt"))
    elif check in CHECKS["wash"]:
        actions = t((f"平铺{name}，手指沿内侧找到洗标，缺标时停在货号上",
                     "对齐货号和同款洗护说明，近拍整张洗标，避免折痕挡字",
                     "指向手洗或机洗限制，不用生成文字替换原标",
                     "定格清晰原标，缺失时示意索取同款洗标，不下水"),
                    (f"Lay out the {name} and locate the care tag or model code",
                     "Match the code to the instructions. Unfold the whole label in close-up",
                     "Point out any washing restrictions without recreating the tag",
                     "Hold on the label or request a photo. Do not demonstrate washing"))
    elif check in CHECKS["dishwasher"]:
        actions = t(("杯底朝镜头，灯光避开反光", "对准型号，近拍底标和说明书里的洗碗机符号",
                     "杯盖、杯身与对应的护理说明依次同框", "留住适用条件，缺依据时停在型号上"),
                    ("Tilt the base to avoid glare", "Match the model to its care guide and zoom in on the dishwasher symbol",
                     "Frame each component beside its own instructions", "Hold on the conditions or the model if unspecified"))
    elif check in CHECKS["heat"]:
        actions = t(("冷杯侧拍，圈出握持位置", "把杯底型号与材质、适用温度说明同框",
                     "有可靠测温记录才展示对应位置与条件", "回到空杯，不用手试温"),
                    ("Mark the grip on a cold cup", "Match the model, material and temperature guidance",
                     "Show verified readings with the measurement point if available", "Return to the empty cup without testing by touch"))
    elif check in CHECKS["stain"]:
        actions = t(("固定光线和机位，俯拍干净杯壁", "同款茶按同一时长浸泡，保留计时和清洗方法",
                     "分屏对齐洗前、洗后的同一块杯壁", "定格实拍结果，保留试验条件"),
                    ("Lock lighting and frame the inside of the cup", "Show the tea, timer and cleaning method",
                     "Align before and after views of the same spot", "Keep the result and test conditions in view"))
    question, step, contrast, end = check.question, check.action, check.compare, check.next_step
    if card:
        if parent:
            question = t("扶着童车，门卡怎么拿？", "One hand on the stroller. Where’s the pass?")
        step = t("先不换手，从打开包到拿出门卡。", "No switching hands. Open the bag and reach for the pass.")
        contrast = t("哪一步用上了另一只手？", "Where did the other hand come in?")
        end = t("你的卡平时放在哪儿？", "Where do you keep yours?")
    if check in CHECKS["case"]:
        if style.audience == "commute":
            question = t("到了工位，还得拆手机壳吗？", "Case off at your desk?")
        elif style.audience == "student":
            question = t("看网课，带壳能放稳吗？", "Case on for class. Will it fit?")
    if style.channel == "live":
        step = t("跟我一起试。" + step, "Try this with me. " + step)
    lines = (question, step, contrast, style.close(t, end))
    if seconds not in (15, 25):
        # Allocate whole seconds using the delivery reader's actual speech limits.
        lengths = []
        for line in lines:
            for duration in range(1, 16):
                try:
                    check_length(line, duration, "口播")
                except ValueError:
                    continue
                lengths.append(duration)
                break
        if len(lengths) != 4 or not sum(lengths) <= seconds <= 60:
            return t(f"这四句口播至少需要 {sum(lengths)} 秒。每镜最多 15 秒，请缩短台词或拆分脚本。",
                     f"These lines need at least {sum(lengths)} seconds. Allow up to 15 seconds per shot or split the script.")
        if lengths[0] < 3:
            lengths[0] += min(3 - lengths[0], seconds - sum(lengths))
        while sum(lengths) < seconds:
            for i in (1, 2, 3, 0) if min(lengths[1:]) == 15 else (1, 2, 3):
                if lengths[i] < 15 and sum(lengths) < seconds:
                    lengths[i] += 1
        boundaries = [sum(lengths[:i]) for i in range(5)]
    return "\n".join(t(f"{a}–{b} 秒｜{action}｜「{line}」", f"{a}–{b} s | {action} | “{line}”")
                     for a, b, action, line in zip(boundaries, boundaries[1:], actions, lines))


# Model output is a draft. Reject obvious internal notes, contact details and promises
# that a price snapshot or a customer comment cannot verify.
UNSUPPORTED = re.compile(
    r"\[(?:您的|你的|姓名|公司|品牌|your )|已收到您的|已确认合作|感谢您的回复|最近有位朋友|https?://|待填|待核实|占位|补充价格|制作说明|粘贴第|窗口内记录|#detail|GMV|\b(?:USD|CNY|GBP|EUR)\b|\[contact\]|\[email\]|\[credential\]|[￥¥$]|"
    r"限时|仅剩|最后.*名额|保证|承诺|必买|全网|销量第一|最畅销|好评如潮|零风险|最低价|绝对|百分百|包邮|免费退|必达|人人|百分之百|实测|亲测|亲身体验|销量破|客户都说|万人回购|包治|包退|包换|"
    r"[零一二三四五六七八九十\d]+\s*(?:元|折|%|块钱|[万千百][人件套]|星好评|天无理由|天见效)|"
    r"已售|卖出|售出|用户反馈|客户好评|好评率|无条件退|下单立减|立省|错过不再|包到|次日达|治愈|无副作用|"
    r"优惠券|半价|买[一二两三\d]送|打折|折扣|秒杀|优惠价|返现|内部价|赔付|赠品|必火|爆卖|疯抢|"
    r"guarantee|best.selling|sold out|five.star|limited[ -]time|only \d+ left|free (?:returns|shipping)|production note|pasted line|"
    r"\b(?:discount|half[ -]price|buy one get|sale ends|percent off|save \d+|cashback|free gift|verified by|clinically proven)\b",
    re.I,
)


def with_voiceover(draft, reply):
    """Only the four spoken lines can change. Keep the planned demonstration intact."""
    shots = draft.splitlines()
    lines = [line.strip().strip('「」“”"') for line in reply.splitlines() if line.strip()]
    if len(lines) != 4 or len(shots) != 4 or not usable_copy(reply, draft):
        return ""
    if not on_topic(reply, draft) or repeated_titles(reply):
        return ""
    spoken = []
    for shot, line in zip(shots, lines):
        if not line or re.search(r"^\d|[|｜:：]|画面|配乐|口播|镜头|拍清|机位|特写|voiceover|music|close.up|camera", line, re.I):
            return ""
        opening, closing = ("「","」") if shot.endswith("」") else ("“","”")
        prefix, _, original = shot.rpartition(opening)
        if len(line) > 2 * len(original):
            return ""
        spoken.append(prefix+opening+line+closing)
    script = "\n".join(spoken)
    return script if len(script_timeline(script)) == 4 else ""


def usable_copy(text, material=None):
    if not text.strip() or UNSUPPORTED.search(text) or CONTACT.search(text) or privacy.scrub(text) != text:
        return False
    if material is None:
        return True
    if not grounded_numbers(text, material):
        return False
    try:
        consistent([("原始素材", material), ("生成稿", text)], caption=True)
    except ValueError:
        return False
    # A question or a request for a test is not evidence of a positive result.
    # Compare complete clauses. “支持机洗” is a substring of “不支持机洗”.
    original = {s.strip() for s in re.split(r"[。.!！\n｜|]", material)}
    for sentence in re.split(r"[。.!！\n｜|]", text):
        if sentence.strip() in original or not CLAIM.search(sentence):
            continue
        # A real question can ask about the feature. A rhetorical tail cannot
        # turn "waterproof backpack" or "保温一整天" into verified attributes.
        if not re.search(r"(?:吗|能否|是否|可不可以|行不行)[?？][”」]?$|^[“「]?(?:is|does|can|will|how)\b.+\?[”」]?$", sentence.strip(), re.I):
            return False
        if re.search(r"防水背包|保温一整天|waterproof (?:back)?pack|waterproof bag", sentence, re.I):
            return False
    return True


def on_topic(reply, material):
    """Keep an observable action or object when a writer revises a planned demonstration."""
    cues = {
        r"机洗|洗标|machine[ -]wash|care label": r"洗标|机洗|水洗|洗护|care (?:label|tag)|machine[ -]wash",
        r"洗碗机|dishwasher": r"洗碗机|dishwasher",
        r"门卡|\bpass\b": r"门卡|取卡|刷卡|卡放|卡拿|\b(?:pass|card)\b",
        r"托槽|槽口|\bslot\b": r"托槽|槽口|带壳|手机壳|底边|\b(?:case|slot|bottom edge)\b",
        r"断网|离线|offline": r"断网|离线|网络|没网|offline|internet|network",
        r"运费|shipping": r"运费|总额|到手价|shipping|total|checkout",
        r"量杯|measuring jug": r"容量|水位|量杯|杯沿|装.{0,3}水|pour|jug|rim|water",
        r"点开商品页|open the listing": r"商品页|商品详情|listing|product page",
        r"收藏起来|save this": r"收藏|save|bookmark",
        r"评论里说说|tell me below": r"评论|comments?|below",
        r"童车|stroller": r"童车|推车|stroller",
        r"尺码|尺寸图|size chart": r"尺码|量|尺寸|衣长|袖长|measure|size|length",
    }
    for source, target in cues.items():
        if re.search(source, material, re.I) and not re.search(target, reply, re.I):
            return False
    if BAG.search(material) and not DRINKWARE.search(material) and DRINKWARE.search(reply):
        return False
    if DRINKWARE.search(material) and not BAG.search(material) and BAG.search(reply):
        return False
    return True


def usable_gallery(reply, material):
    pages = re.findall(r"^([1-4])[.、]\s*([^|｜\n]+)[|｜]\s*(.+)$", reply, re.M)
    if [page[0] for page in pages] != list("1234"):
        return False
    captions = "\n".join(page[2] for page in pages)
    if repeated_titles(captions) or re.search(r"近拍|机位|画面|特写|镜头|camera|close.up", captions, re.I):
        return False
    return usable_copy(reply, material) and on_topic(reply, material.rsplit("\n\n", 1)[-1])


def usable_model_result(tool, reply, material, strict):
    if not usable_copy(reply, material):
        return False
    if tool == "title" and repeated_titles(reply):
        return False
    if not strict:
        return True
    lines = [line.strip() for line in reply.splitlines() if line.strip()]
    if tool in ("title", "product_title", "ideas"):
        if not on_topic(reply, material):
            return False
        from inspiration import product_focus
        name = product_focus(material)
        if name and name.casefold() not in reply.casefold():
            return False
    if tool == "title":
        return len(lines) == 3 and all(len(line) <= 110 for line in lines)
    if tool == "ideas":
        return len(lines) >= 3 and bool(re.search(r"拍|镜|口播|画面|开场|shot|frame|opening", reply, re.I))
    if tool == "product_title":
        return len(lines) >= 2 and not repeated_titles("\n".join(lines[:2]))
    return True


def repeated_titles(text):
    titles = [re.sub(r"^\s*(?:[-•]|\d+[.、)])\s*", "", line).strip().casefold()
              for line in text.splitlines() if line.strip()]
    return len(titles) != len({re.sub(r"[\W_]+", "", title) for title in titles})


def specific_question(text, references, english):
    if len(text) > (160 if english else 45) or not re.fullmatch(r"[^?？\n]+[?？]", text):
        return False
    return (any(r["label"].casefold() in text.casefold() for r in references)
            or topic(text) != "detail"
            or bool(re.search(r"退款|订单|顾客|报价|达人|库存|样品|投放|退货|refund|order|creator|quote|stock|sample|campaign", text, re.I)))


CLAIM = re.compile(
    r"(?:可以?|(?<!智)能|支持|适合|适用|允许|随便|放心).{0,8}(?:洗碗机|机洗|断网|离线|开灯|远程|清洗|使用)|"
    r"(?:断网|没网|离线|不连网络).{0,12}(?:正常|照常|可|能|亮|不受影响)|"
    r"一按就亮|不受影响|放心使用|不会漏|不漏水|防漏|不烫手|不留渍|"
    r"防水|防泼水|防尘|防摔|防刮|防晒|保温(?!杯|瓶|壶|袋|箱)|保冷|全天续航|超长续航|速干|抗菌|无毒|食品级|纯棉|真皮|"
    r"\b(?:water[ -]?(?:proof|resistant)|spill[ -]?proof|keeps? .{0,20}(?:warm|hot|cold)|all[ -]day battery|genuine leather|antibacterial)\b|"
    r"(?:洗碗机|机洗).{0,6}(?:适用|可以|没问题|放心|支持)|(?:直接|放心|可|随便)(?:丢进洗衣机|机洗)|能放进|可放进|"
    r"dishwasher[ -]?safe|machine[ -]washable|leak[ -]?proof|works? (?:even )?(?:offline|without)|no internet required|"
    r"(?:can|safe to|suitable for).{0,25}(?:dishwasher|wash|offline)|does(?:n.t| not) leak", re.I)
FACT = re.compile(
    r"(?:(销量|销售额|成交额|gmv|净重|容量|标价|均价|订单|退款|观看|续航|units sold|net weight|capacity|views)\s*[:：为]?\s*)?"
    r"(\d+(?:[.,]\d+)*)\s*(毫升|升|千克|克|公斤|厘米|毫米|件|笔|次|天|小时|分钟|%|(?:ml|kg|oz|cm|mm|l|g|usd|cny|gbp|idr|myr|hours?|units?)(?![a-z]))?",re.I)


def grounded_numbers(text, material):
    facts = {(k.casefold(), n, u.casefold()) for k,n,u in FACT.findall(material)}
    for key, value, unit in FACT.findall(text):
        if not any(value==n and unit.casefold()==u and (not key or key.casefold()==k)
                   for k,n,u in facts):
            return False
    return True


def usable_analysis(text, evidence):
    if not grounded_numbers(text, evidence) or CONTACT.search(text) or privacy.scrub(text) != text:
        return False
    # Missing video links do not mean the recorded creator metrics are missing.
    for metric in ("GMV", "销量", "units sold"):
        if re.search(rf"{metric}\s+\d", evidence, re.I) and re.search(
                rf"(?:未记录|未提及|未提供|没有|缺少|missing|no recorded)[^。.!?\n]{{0,14}}{metric}", text, re.I):
            return False
    if re.search(r"确认流失|已证实成交|一定会买|保证成交|guaranteed sales|confirmed churn", text, re.I):
        return False
    return all(quote in evidence for quote in re.findall(r'[“「"]([^”」"\n]+)[”」"]', text))


BUYER_QUESTION = re.compile(
    r"为什么.{0,10}(?:没买|不买|放弃购买|会买|回购|复购|犹豫)|购买(?:动机|顾虑|阻力|理由)|卖点.{0,8}(?:劝退|顾虑|代价|取舍)|"
    r"(?:顾客|消费者|买家).{0,8}(?:顾虑|担心|想要)|(?:评论|评价).{0,10}(?:需求|意向|顾虑)|"
    r"why (?:did|do|would|didn't|don't) (?:people|customers|shoppers|buyers) .{0,20}(?:buy|choose|return)|purchase (?:barriers|motivation)",
    re.I,
)
COPY_TOOLS = {"promotion", "title", "product_title", "outreach"}


SCRIPT_DURATION = re.compile(r"(?<![\d.])(\d+)\s*[- ]?(?:秒|s(?:ec(?:ond)?s?)?\b)", re.I)


def brief_name(text):
    from inspiration import product_focus
    focus = product_focus(text)
    name = re.split(r"[，,。?？!！、；;\n｜|]", text, maxsplit=1)[0].strip()
    name = re.sub(r"^(?:品名|商品名?|产品名?|product)\s*[:：]\s*", "", name, flags=re.I)
    if focus and (focus not in name or re.search(r"不要|主角|只拍|里面?|请写|帮我|想要|主打|不支持|不能|不防|不保|脚本|标题|写一|给我|focus on|write |only |skip |script|title", name, re.I)):
        return focus
    if len(name) > 50 or re.search(r"想要|想强调|帮我|请写|主打|邀约|顾客|推广|希望|不确定|待定|未提供|限量|杀菌|无副作用|治愈|write |promote ", name, re.I):
        return ""
    return name.removeprefix("大容量") if usable_copy(name) and not CLAIM.search(name) else focus


def creative(tool, text, english):
    def t(zh, en):
        return en if english else zh
    subject = subject_text(text)
    name = brief_name(subject)
    check = check_for(topic(subject), name, t)
    if mismatched(check, name, ""):
        if check in CHECKS["case"]:
            return t("请核对商品是否为带托槽的手机支架，再描述带壳试放的要求。",
                     "Confirm this is a phone stand with a slot before planning a case fit check.")
        return t(f"请核对商品和「{check.topic}」是否对应。确认同款资料后再制作。", f"Confirm that {check.topic} applies to this product before drafting.")
    if tool == "promotion":
        duration = SCRIPT_DURATION.search(subject)
        seconds = int(duration[1][:3]) if duration else 25
        return draft(check, t, name=name, seconds=seconds, brief=text)
    if not name:
        return t("请把商品名放在第一行，再写已核对的规格或使用场景。", "Start with the product name on its own line, then add confirmed specifications or a use case.")
    if tool == "title":
        if check in CHECKS["wash"]:
            options = t(("能机洗吗？先看洗标", "手洗还是机洗？别漏掉这行字", "洗标看不清，怎么问才准？"),
                        ("Machine washable? Check the tag", "Hand wash or machine wash?", "What if the care label is missing?"))
        elif check in CHECKS["price"]:
            options = t(("结算时，到底要付多少？", "同款不同价，差在运费吗？", "比价之前，先把规格和件数对齐"),
                        ("What will you actually pay?", "How much does shipping add?", "Same price, same quantity?"))
        elif check in CHECKS["case"]:
            options = t(("带上厚壳，还放得稳吗？", "别只量裸机，看看底边", "托槽够不够宽？带壳试一次"),
                        ("Will it fit with a thick case?", "Measure the bottom edge first", "How wide is the slot?"))
        elif BAG.search(name) and check == check_for("hands", name, t):
            options = t(("一手拎早餐，门卡怎么拿？", "摸得到卡，抽得出来吗？", "门卡放哪儿，过闸不用换手？"),
                        ("Breakfast in hand. Where’s the pass?", "Can you pull the card out?", "Which spot saves a hand at the gate?"))
        else:
            options = (check.question, check.action, check.compare)
        return "\n".join(f"{name} · {option.rstrip('。.')}" for option in options)
    if tool == "product_title":
        # Only carry whole, unqualified dimensions or counts into the title.
        specs = [s.strip() for s in re.split(r"[，,。\n、；;｜|]", text)[1:]
                 if re.fullmatch(r"\d+(?:\.\d+)?\s*(?:ml|l|kg|g|cm|mm|oz|毫升|升|千克|克|厘米|毫米|件装|只装)", s.strip(), re.I)]
        if not specs:
            return name + t("\n\n请核对包装上的型号或规格，确认后再加到标题。", "\n\nConfirm the model or size on the package before adding it.")
        return f"{name} {' '.join(specs)}\n{' '.join(specs)} · {name}"
    return t(f"合作邀请｜{name} · {check.question}\n\n你好，想邀请你围绕这个问题拍一段短视频。能否展示{check.proof}？"
             "请按实际体验说明哪些情况不适合。\n\n如果适合你的受众，方便分享相关作品、档期和报价吗？样品、交付、使用权和结算方式双方确认后再安排。谢谢！",
             f"Collaboration idea | {name} · {check.question}\n\nHello, would you be open to filming {check.proof}? "
             "Please include any limitations you observe. If this fits your audience, could you share a related example, availability and rates? "
             "Let's agree on samples, deliverables, usage rights and payment before proceeding.")
