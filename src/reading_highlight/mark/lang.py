"""語言偵測：繁體中文直接處理；簡體在內部轉成繁體分析，標示畫回簡體原文；
英文用另一套片語規則（實驗，nlp/phrases_en.py）；其他語言說不支援。

做法很單純：數「只有簡體會用」和「只有繁體會用」的常用字各出現幾次，
再看中文字和英文字母的比例。不需要額外套件。
"""

from __future__ import annotations

import re
from functools import lru_cache

from ..i18n import RhlError, t

SUPPORTED = ("zh-hant", "zh-hans", "en")

# 常用的簡繁對照字（兩邊一一對應、而且另一邊幾乎不會用的字）
SIMPLIFIED_ONLY = set("这们个为说时会来对国发经过还进动学实现点种关长问题应头车业东产从两间开与认给让么样网电话书见门马鸟鱼风飞龙边当")
TRADITIONAL_ONLY = set("這們個為說時會來對國發經過還進動學實現點種關長問題應頭車業東產從兩間開與認給讓麼樣網電話書見門馬鳥魚風飛龍邊當")

_CJK = re.compile(r"[㐀-鿿豈-﫿]")
_LATIN = re.compile(r"[A-Za-z]")


def detect(text: str) -> dict:
    """回傳 {"lang": "zh-hant" | "zh-hans" | "other", "cjk": 中文字數, "latin": 英文字母數, "simp": n, "trad": n}。"""
    cjk = len(_CJK.findall(text))
    latin = len(_LATIN.findall(text))
    simp = sum(1 for c in text if c in SIMPLIFIED_ONLY)
    trad = sum(1 for c in text if c in TRADITIONAL_ONLY)
    if cjk == 0 or cjk < 0.5 * latin:
        lang = "other"
    elif simp > trad:
        lang = "zh-hans"
    else:
        lang = "zh-hant"
    return {"lang": lang, "cjk": cjk, "latin": latin, "simp": simp, "trad": trad}


_KANA = re.compile(r"[\u3041-\u30fa\uac00-\ud7a3]")       # 日文假名、韓文：漢字再多也不是中文
_EN_WORDS = re.compile(r"\b(the|of|and|to|in|is|that|it|for|was|with|as|are|be|this|not|you|have)\b", re.I)


def document_language(text: str) -> str:
    """這份文件用哪一套規則：zh-hant、zh-hans、en、other。中英混排照字數多的那種。"""
    info = detect(text)
    if info["cjk"] and len(_KANA.findall(text)) > 0.15 * info["cjk"]:
        return "other"
    if info["lang"] != "other":
        return info["lang"]
    words = len(re.findall(r"[A-Za-z]+", text))
    # 西班牙文、法文也是英文字母：看英文虛詞的比例。很短的文字放寬
    if words and len(_EN_WORDS.findall(text)) >= (0.08 if words >= 30 else 0.04) * words:
        return "en"
    return "other"


def to_traditional(text: str) -> str:
    """簡轉繁，給斷詞和模型看的；長度一定和原文一樣，位置才對得回去。"""
    conv = _converter()
    out = conv.convert(text)
    if len(out) != len(text):
        out = "".join(c if len(x := conv.convert(c)) != 1 else x for c in text)
    return out


@lru_cache(maxsize=1)
def _converter():
    from opencc import OpenCC

    return OpenCC("s2tw")


def simplified_supported() -> bool:
    try:
        _converter()
        return True
    except ImportError:
        return False


def for_analysis(unit: dict, lang: str) -> dict:
    """簡體的 text.json → 內部分析用的繁體版。每個區塊、全文都等長，算出來的位置直接適用原文。"""
    if lang != "zh-hans":
        return unit
    blocks = [{**b, "text": to_traditional(b["text"])} for b in unit["blocks"]]
    return {**unit, "book_title": to_traditional(unit["book_title"]), "chapter_title": to_traditional(unit["chapter_title"]),
            "ancestors": [to_traditional(a) for a in unit["ancestors"]], "blocks": blocks,
            "full_text": "\n".join(b["text"] for b in blocks)}


def unsupported_message(info: dict) -> str | None:
    """這種語言完全不能處理時的說明（簡體只有在沒裝轉換套件時才會用到）。"""
    if info["lang"] == "zh-hant":
        return None
    if info["lang"] == "zh-hans":
        return t("err.simplified_missing", simp=info["simp"], trad=info["trad"])
    return t("err.language", cjk=info["cjk"], latin=info["latin"])


def check_language(text: str, want: str | None = None) -> str:
    """決定用哪一種語言處理；不支援的丟 RhlError。want：使用者自己選的（zh-hant、zh-hans、en）。"""
    lang = want or document_language(text)
    info = detect(text)
    if lang == "zh-hans" and not simplified_supported():
        raise RhlError("simplified_missing", simp=info["simp"], trad=info["trad"])
    if lang not in SUPPORTED:
        raise RhlError("language", cjk=info["cjk"], latin=info["latin"])
    return lang
