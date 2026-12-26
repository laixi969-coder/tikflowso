"""Deterministic checks for supplied text. No OCR or inferred product claims."""

from decimal import Decimal
import re
import unicodedata


# Match explicit prices and quantities only. A model number alone isn't a price.
NUMBER = r"\d{1,12}(?:,\d{3}){0,3}(?:\.\d{1,6})?"
AMOUNT = re.compile(
    rf"(?P<currency>us\$|[$£¥€]|usd|cny|rmb|gbp|eur|rm|idr|rp)\s*(?P<price>{NUMBER})"
    rf"|(?<![a-z\d.])(?P<number>{NUMBER})\s*(?P<unit>美元|美金|元|英镑|欧元|毫升|升|千克|公斤|毫克|克|"
    r"盎司|厘米|毫米|英寸|件|片|瓶|支|袋|盒|包|个|套|双|%|(?:usd|cny|rmb|gbp|eur|ml|l|mg|kg|g|"
    r"fl\.?\s*oz|oz|mm|cm|inches|pcs?|pieces?|packs?|bottles?)(?![a-z]))", re.I
)
UNITS = {
    "价格": (("usd", "$", "us$", "美元", "美金"), ("cny", "rmb", "¥", "元"),
           ("gbp", "£", "英镑"), ("eur", "€", "欧元"), ("idr", "rp"), ("rm",)),
    "容量": (("ml", "毫升"), ("l", "升"), ("fl oz", "fl. oz", "floz", "fl.oz")),
    "重量": (("mg", "毫克"), ("g", "克"), ("kg", "千克", "公斤"), ("oz", "盎司")),
    "尺寸": (("cm", "厘米"), ("mm", "毫米"), ("inches", "英寸")),
    "数量": (("件", "pcs", "pc", "piece", "pieces"), ("片",), ("瓶", "bottle", "bottles"),
           ("支",), ("袋",), ("盒",), ("包", "pack", "packs"), ("个",), ("套",), ("双",)),
    "百分比": (("%",),),
}
UNIT = {alias: (kind, names[0]) for kind, groups in UNITS.items() for names in groups for alias in names}


# Keep the use of a number separate from its value. "Was $100" cannot validate
# "now $100". Unlabelled numbers can still be compared to a longer variant list.
PRICE_ROLES = {
    "原价": r"原价|划线价|标价|\b(?:was|before|original|list|regular)(?: price)?",
    "现价": r"现价|到手价|活动价|售价|优惠价|特价|现在|\b(?:now|today|sale|current)(?: price)?",
    "会员价": r"会员价|\bmember(?:s|'s)? price",
    "运费": r"运费|配送费|\b(?:shipping|delivery)(?: fee)?",
    "门槛": r"满|\bspend",
    "优惠": r"减|立减|节省|\bsave",
}
PRICE_PREFIX = re.compile("(" + "|".join(f"(?P<{k}>{v})" for k,v in PRICE_ROLES.items()) + r")[:\s]*$")
DIMENSION = re.compile(r"(衣长|袖长|肩宽|胸围|腰围|裤长|直径|高度|长度|宽度|height|width|length)[:\s]*$")
BARE_PRICE = re.compile(rf"((?:原价|现价|到手价|活动价|售价|优惠价|特价|会员价)[:\s]*{NUMBER})(?=\s*(?:[,。!;]|$))")
MODEL = re.compile(
    r"(?<![a-z0-9])(?:[a-z]{1,8}[-_]?\d{1,8}[a-z]?(?:-[a-z0-9]{1,8})?)(?![a-z0-9])"
    r"|(?:型号|\bmodel\b|\bsku\b)[:\s]*([a-z0-9][a-z0-9_-]{0,30})"
)
# Also keep ordinary, non-catalogue phrases comparable clause by clause.
NEGATIVE = re.compile(r"\b(?:no|not|never|without|cannot)\b|n['’]t|不|未|无|没|禁")
FEATURE = re.compile(
    r"机洗|手洗|干洗|防水|防漏|保温|包邮|退货|退款|退换|洗碗机|微波炉|"
    r"\b(?:waterproof|leakproof|(?:machine|hand)[ -]wash(?:able|ed|ing)?|dishwasher(?:[ -]safe)?|microwave(?:[ -]safe)?)\b"
)
FEATURE_ALIASES = {"machine": "机洗", "hand": "手洗", "dishwasher": "洗碗机", "microwave": "微波炉",
                   "waterproof": "防水", "leakproof": "防漏"}
METRIC = {"l": ("ml", 1000), "kg": ("mg", 1_000_000), "g": ("mg", 1000), "cm": ("mm", 10)}


def claims(text):
    """Group values by dimension, then by model, role and specification."""
    text = unicodedata.normalize("NFKC", text).lower()
    text = BARE_PRICE.sub(r"\1元", text)
    facts = {}

    def add(kind, model, role, value, raw, spec=None):
        group = (kind, role if kind == "否定词" else "")
        facts.setdefault(group, {}).setdefault((model, role, spec), {})[value] = raw

    amounts = list(AMOUNT.finditer(text))
    # Don't read currency prefixes such as USD49 or units as model numbers.
    occupied = {i for m in amounts for i in range(m.start(), m.end())}
    models = []
    for m in MODEL.finditer(text):
        if m.start() in occupied:
            continue
        name = m[1] or m[0]
        models.append((m.end(), name))
        add("型号", "", "", name, name)
    model = ""
    spec = None
    index = 0
    for m in amounts:
        while index < len(models) and models[index][0] <= m.start():
            model = models[index][1]
            spec = None
            index += 1
        kind, unit = UNIT[" ".join((m["unit"] or m["currency"]).split())]
        value = Decimal((m["number"] or m["price"]).replace(",", ""))
        base, multiple = METRIC.get(unit, (unit, 1))
        prefix = text[max(0,m.start()-32):m.start()]
        price = PRICE_PREFIX.search(prefix) if kind == "价格" else None
        dimension = DIMENSION.search(prefix) if kind == "尺寸" else None
        role = next((k for k,v in price.groupdict().items() if v), "") if price else ""
        value = (base, value * multiple)
        add(kind, model, dimension[1] if dimension else role, value, m[0], spec if kind == "价格" else None)
        if kind in ("容量","重量","尺寸","数量"):
            spec = value

    for clause in re.split(r"[,。.!;、\n]|(?<=\?)|但是|但|\b(?:but|and)\b", text):
        # Questions can introduce a negative answer without affirming a feature.
        if clause.rstrip().endswith(("?", "吗", "么")) or re.search("是否|能否|可不可以", clause):
            continue
        negated = bool(NEGATIVE.search(clause))
        phrase = re.sub(r"[\W_]", "", NEGATIVE.sub("", clause))
        if phrase:
            add("否定词", "", phrase, negated, clause.strip()[:56])
        previous = 0
        model = ""
        for feature in FEATURE.finditer(clause):
            prefix = clause[previous:feature.start()]
            for item in MODEL.finditer(prefix):
                model = item[1] or item[0]
            name = FEATURE_ALIASES.get(re.split("[ -]", feature[0])[0], feature[0])
            add("否定词", model, name, bool(NEGATIVE.search(prefix)), clause.strip()[:56])
            previous = feature.end()
    return facts


def conflict(current, reference, *, require_match):
    """A missing qualifier may match any SKU, price role or size, never a different explicit one."""
    for context, values in current.items():
        comparable = [other for scope, other in reference.items()
                      if all(not a or not b or a == b for a, b in zip(context, scope))]
        if not comparable and not require_match:
            continue
        allowed = {v: raw for group in comparable for v, raw in group.items()}
        for value, got in values.items():
            if value not in allowed:
                want = next((raw for v, raw in allowed.items() if v not in values), "未在口播中确认")
                return got, want


def consistent(fields, *, caption=False):
    """Captions may shorten speech. A gallery title or label may summarize a longer field."""
    seen = {}
    checked = set()
    for i, (label, text) in enumerate(fields):
        if text in checked:
            continue
        checked.add(text)
        for key, values in claims(text).items():
            kind, _ = key
            controls = seen.setdefault(key, [])
            strict = caption and i > 0 and kind != "否定词"
            for previous, other in controls or ([("口播", {})] if strict else []):
                mismatch = conflict(values, other, require_match=strict)
                if not mismatch:
                    continue
                # A short title like "69元" can precede a complete price breakdown.
                if not caption and not conflict(other, values, require_match=False):
                    continue
                got, want = mismatch
                detail = "否定词不一致" if kind == "否定词" else kind + "不符"
                raise ValueError(f"{label}与{previous}的{detail}（{got} / {want}），请核对后再交付")
            controls.append((label, values))


LANGUAGES = {"zh-CN": "自然普通话", "en-US": "自然美式英语"}


def language(value, dialogue=""):
    if not value:
        return "en-US" if re.search(r"[A-Za-z]", dialogue) and not re.search(r"[\u3400-\u9fff]", dialogue) else "zh-CN"
    if not isinstance(value, str) or value not in LANGUAGES:
        raise ValueError("请选择普通话或美式英语")
    return value


def check_length(text, seconds, label, *, caption=False):
    # Planning estimates only. Do not truncate a claim, unit or negation to make it fit.
    chars = len(re.findall(r"[\u3400-\u9fff]", text))
    words = len(re.findall(r"[a-z0-9]+(?:[’'.-][a-z0-9]+)*", text, re.I))
    needed = chars / (8 if caption else 5) + words / (4 if caption else 3)
    if needed > seconds + 0.001:
        raise ValueError(f"{label}预计需要 {needed:.2f} 秒，超出 {needed-seconds:.2f} 秒，请精简文字或延长时长")


def script_timeline(draft):
    """Read only continuous, quoted dialogue. Free-form edits remain private drafts."""
    rows = []
    elapsed = 0
    for line in draft.strip().splitlines():
        match = re.fullmatch(r'\s*(\d{1,3})\s*[-–]\s*(\d{1,3})\s*(?:秒|s)\s*[｜|][^｜|]+[｜|]\s*(.+?)\s*', line)
        if not match:
            return []
        start, end = map(int, match.groups()[:2])
        quoted = match[3]
        if (start != elapsed or not 1 <= end-start <= 15 or len(rows) >= 20
                or quoted[0]+quoted[-1] not in ("「」", "“”", '""')):
            return []
        text = quoted[1:-1].strip()
        if not text or len(text) > 150 or re.search(r"[｜|「」“”]", text):
            return []
        try:
            check_length(text, end-start, "口播")
        except ValueError:
            return []
        rows.append({"start":start, "end":end, "text":text})
        elapsed = end
    return rows


def check_caption(dialogue, text, label):
    consistent([("口播", dialogue), (label, text)], caption=True)
