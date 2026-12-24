"""Deterministic checks for supplied text. No OCR or inferred product claims."""

from decimal import Decimal
import re
import unicodedata


# Match explicit prices and quantities only. A model number alone isn't a price.
NUMBER = r"\d{1,12}(?:,\d{3}){0,3}(?:\.\d{1,6})?"
AMOUNT = re.compile(
    rf"(?P<currency>us\$|[$£¥]|usd|cny|rmb|gbp|rm|idr|rp)\s*(?P<price>{NUMBER})"
    rf"|(?<![\d.])(?P<number>{NUMBER})\s*(?P<unit>美元|美金|元|英镑|毫升|升|千克|公斤|毫克|克|"
    r"盎司|厘米|毫米|英寸|件|片|瓶|支|袋|盒|包|%|(?:usd|cny|rmb|gbp|ml|l|mg|kg|g|"
    r"fl\.?\s*oz|oz|mm|cm|inches|pcs|packs?)(?![a-z]))", re.I
)
UNITS = {
    "价格": (("usd", "$", "us$", "美元", "美金"), ("cny", "rmb", "¥", "元"),
           ("gbp", "£", "英镑"), ("idr", "rp"), ("rm",)),
    "容量": (("ml", "毫升"), ("l", "升"), ("fl oz", "fl. oz", "floz", "fl.oz")),
    "重量": (("mg", "毫克"), ("g", "克"), ("kg", "千克", "公斤"), ("oz", "盎司")),
    "尺寸": (("cm", "厘米"), ("mm", "毫米"), ("inches", "英寸")),
    "数量": (("件", "pcs"), ("片",), ("瓶",), ("支",), ("袋",), ("盒",), ("包", "pack", "packs")),
    "百分比": (("%",),),
}
UNIT = {alias: (kind, names[0]) for kind, groups in UNITS.items() for names in groups for alias in names}


def consistent(fields):
    """Compare named fields, allowing shared lists of variants and equivalent metric units."""
    seen = {}
    for label, text in fields:
        facts = {}
        for m in AMOUNT.finditer(unicodedata.normalize("NFKC", text).lower()):
            kind, unit = UNIT[" ".join((m["unit"] or m["currency"]).split())]
            value = Decimal((m["number"] or m["price"]).replace(",", ""))
            base, multiple = {"l": ("ml", 1000), "kg": ("mg", 1_000_000),
                              "g": ("mg", 1000), "cm": ("mm", 10)}.get(unit, (unit, 1))
            facts.setdefault(kind, {})[base, value * multiple] = m[0]
        for kind, values in facts.items():
            if kind in seen:
                previous, other = seen[kind]
                if values.keys().isdisjoint(other):
                    raise ValueError(f"{label}与{previous}的{kind}不符（{next(iter(values.values()))} / "
                                     f"{next(iter(other.values()))}），请核对后再交付")
            if kind not in seen or len(values) < len(seen[kind][1]):
                seen[kind] = (label, values)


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
    consistent([("口播", dialogue), (label, text)])
    # Reject changes of polarity in an otherwise identical sentence. Short,
    # unrelated captions and translations still need the editor's judgement.
    negate = r"\b(?:no|not|never|without)\b|n't|不|未|无|没"
    def words(value):
        return re.sub(r"[\W_]", "", re.sub(negate, "", value.lower()))
    if (bool(re.search(negate, dialogue, re.I)) != bool(re.search(negate, text, re.I))
            and words(dialogue) == words(text)):
        raise ValueError(f"{label}与口播的否定词不一致，请核对后再交付")
