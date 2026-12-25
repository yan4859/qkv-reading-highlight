"""斷詞之後合成片語（定義 2-3）。

規則：
1. 虛詞黏到前一個詞：的、了、著、過、得、地、句末助詞，以及 Stanza 切出來的詞尾（學、家、性、們）。
2. 緊鄰的修飾語和被修飾詞合併：數詞（nummod）、量詞（clf）、複合名詞（compound、flat，
   以及沒有「的」直接接在名詞前的名詞修飾語 nmod）、形容詞（amod）。
3. 每個片語最多 MAX_CHARS 個字；合併後會超過就不合併。單一個詞本身超過的不拆。
4. 標點自己一個單位，不算片語（不加粗、不淡化）。片語不跨句。

這裡只處理「詞」的清單（Stanza 的輸出轉成 dict），不依賴 Stanza 本身，方便測試。
"""

from __future__ import annotations

import re

MAX_CHARS = 8
_UNIT = re.compile(r"[A-Za-z0-9]+|[^\sA-Za-z0-9]")


def char_units(text: str) -> int:
    """片語長度的「字」數：中文一字算一個，英文字或數字整串算一個（Theory of＝2）。"""
    return len(_UNIT.findall(text))

# Stanza（UD Chinese GSD）的 xpos：DEC/DEG 的、AS 了著過、SFN 詞尾、SP 句末助詞、DER 得、DEV 地、MSP 所/而
FUNCTION_XPOS = {"DEC", "DEG", "AS", "SFN", "SP", "DER", "DEV"}
MODIFIER_DEPRELS = ("nummod", "clf", "compound", "flat", "amod")
NOUNISH = {"NOUN", "PROPN", "NUM"}


def is_punct(w: dict) -> bool:
    return w["upos"] in ("PUNCT", "SYM") and not any(ch.isalnum() for ch in w["text"])


def _is_function(w: dict) -> bool:
    return w["xpos"] in FUNCTION_XPOS


def _merge_rel(w: dict) -> bool:
    rel = w["deprel"]
    if rel.split(":")[0] in MODIFIER_DEPRELS:
        return True
    # 名詞直接修飾名詞（中間沒有「的」）＝複合名詞
    return rel == "nmod" and w["upos"] in NOUNISH


def build_phrases(words: list[dict], max_chars: int = MAX_CHARS) -> list[dict]:
    """words：一句的詞，每個有 id（1 起算）、text、upos、xpos、deprel、head、start、end（字元位置）。

    回傳片語清單：{start, end, word_ids, punct}，依位置排序、首尾相接覆蓋整句（詞之間的空白除外）。
    """
    units = [{"ids": [w["id"]], "start": w["start"], "end": w["end"], "punct": is_punct(w),
              "n": char_units(w["text"])} for w in words]
    by_id = {w["id"]: w for w in words}

    def length(u):
        return u["n"]

    # 1. 虛詞黏到前一個單位
    out: list[dict] = []
    for u in units:
        w = by_id[u["ids"][0]]
        if out and not u["punct"] and not out[-1]["punct"] and _is_function(w) \
                and length(out[-1]) + length(u) <= max_chars:
            prev = out[-1]
            prev["ids"] += u["ids"]
            prev["end"] = u["end"]
            prev["n"] += u["n"]
        else:
            out.append(u)
    units = out

    # 2. 緊鄰的修飾語＋被修飾詞，反覆合併到沒有變化為止
    def unit_of(word_id):
        for i, u in enumerate(units):
            if word_id in u["ids"]:
                return i
        return None

    changed = True
    while changed:
        changed = False
        for i in range(len(units) - 1):
            a, b = units[i], units[i + 1]
            if a["punct"] or b["punct"] or length(a) + length(b) > max_chars:
                continue
            # a 裡有修飾 b 的詞，或 b 裡有修飾 a 的詞（例如量詞掛在數詞上）
            hit = False
            for wid in a["ids"]:
                w = by_id[wid]
                if _merge_rel(w) and unit_of(w["head"]) == i + 1 and not _ends_with_de(a, by_id):
                    hit = True
                    break
                if w["deprel"] == "amod" and unit_of(w["head"]) == i + 1:
                    hit = True
                    break
            if not hit:
                for wid in b["ids"]:
                    w = by_id[wid]
                    if _merge_rel(w) and unit_of(w["head"]) == i:
                        hit = True
                        break
            if hit:
                a["ids"] += b["ids"]
                a["end"] = b["end"]
                a["n"] += b["n"]
                del units[i + 1]
                changed = True
                break
    return [{"start": u["start"], "end": u["end"], "word_ids": u["ids"], "punct": u["punct"]} for u in units]


def _ends_with_de(u: dict, by_id: dict) -> bool:
    """單位結尾是「的」：名詞修飾語帶「的」就不算複合名詞（形容詞＋的＋名詞另外照 amod 合併）。"""
    return by_id[u["ids"][-1]]["xpos"] in ("DEC", "DEG")


def check_phrases(text: str, sentences: list[dict]) -> dict:
    """驗收用：片語接回去等於原文、每個片語最多 MAX_CHARS 字。回傳統計。"""
    n = over = over_single = 0
    rebuilt_ok = True
    for s in sentences:
        pos = s["start"]
        for p in s["phrases"]:
            gap = text[pos:p["start"]]
            if gap.strip():
                rebuilt_ok = False
            pos = p["end"]
            if p["punct"]:
                continue
            n += 1
            if char_units(text[p["start"]:p["end"]]) > MAX_CHARS:
                if len(p["word_ids"]) == 1:
                    over_single += 1
                else:
                    over += 1
        if text[pos:s["end"]].strip():
            rebuilt_ok = False
    return {"phrases": n, "over_max_merged": over, "over_max_single_word": over_single, "rebuilt_ok": rebuilt_ok}
