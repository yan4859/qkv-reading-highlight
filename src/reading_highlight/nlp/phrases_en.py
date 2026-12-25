"""英文的詞和片語（實驗）。照中文規則（phrases.py，定義 2-3）的精神對應過來，中文的程式完全不經過這裡。

詞：以「讀者眼中的一個單字」為單位，不會切在單字中間。
- 縮寫（doesn't、it's、Mary's）斷詞器會拆成兩半，這裡合回一個。
- 連字號、斜線、撇號前後沒有空白的（well-known、and/or）也合成一個。

片語：
1. 名詞連同它的限定詞、形容詞、數詞、所有格、複合名詞併成一個（中文規則 2：修飾語＋被修飾詞）。
2. 功能詞黏到它所屬的詞（中文規則 1：虛詞不單獨成一個單位）。英文的功能詞多半在前面，所以往後黏：
   介系詞黏名詞、助動詞／to／not 黏動詞、and／or 黏它連接的詞；動詞後的小品詞（give up）往前黏。
3. 最多 MAX_WORDS 個單字、其中實詞最多 MAX_CONTENT 個。中文上限 8 個字大約是 4 個詞，英文多了冠詞、介系詞，所以放寬到 6。
4. 標點自成一個單位；不跨句。
"""

from __future__ import annotations

from .phrases import is_punct

MAX_WORDS = 6
MAX_CONTENT = 4
CONTENT = {"NOUN", "PROPN", "VERB", "ADJ", "ADV", "NUM", "X", "INTJ"}
_JOIN = set("-‐‑–/'’&_@.")
_BEFORE = set("$€£¥#@")      # $4.50、#3
_AFTER = {"%", "°", "°C", "°F"}      # 50%
# 前面的詞修飾（或附屬於）後面的詞
FORWARD = {"det", "amod", "compound", "nummod", "nmod:poss", "case", "aux", "aux:pass", "mark", "cc", "cop", "det:predet", "cc:preconj", "advmod"}
# 後面的詞附屬於前面的詞
BACKWARD = {"compound:prt", "flat", "fixed", "goeswith", "case"}


def merge_tokens(text: str, tokens: list[dict]) -> list[dict]:
    """斷詞器的 token → 單字。tokens：{start, end, words: [{id, upos, xpos, deprel, head}]}（位置相對於 text）。

    回傳和中文同格式的詞：{id, text, upos, xpos, deprel, head, start, end}，id 從 1 重新編號。"""
    groups: list[list[dict]] = []
    for t in tokens:
        if groups:
            prev = groups[-1][-1]
            touching = prev["end"] == t["start"]
            a, b = text[prev["start"]:prev["end"]], text[t["start"]:t["end"]]
            before = text[groups[-1][0]["start"]:prev["end"]]
            follows = t["end"] < len(text) and text[t["end"]].isalnum()
            # 「well」「-」「known」：連接符號兩邊都緊接著字母或數字才合併；句尾的句點、引號不會
            if touching and ((a[-1] in _JOIN and b[0].isalnum() and any(c.isalnum() for c in before)) or
                             (a[-1].isalnum() and b[0] in _JOIN and (follows or b[-1].isalnum())) or
                             (a[-1].isalnum() and b[0].isalnum()) or
                             (a in _BEFORE and b[0].isalnum()) or (a[-1].isdigit() and b in _AFTER)):
                groups[-1].append(t)
                continue
        groups.append([t])
    owner = {w["id"]: i + 1 for i, g in enumerate(groups) for t in g for w in t["words"]}
    out = []
    for i, g in enumerate(groups, 1):
        ws = [w for t in g for w in t["words"]]
        # 代表整組的詞：支配者在組外的那一個（doesn't rise 的 does、Mary's 的 Mary）；有好幾個時取實詞
        tops = [w for w in ws if owner.get(w["head"]) != i and w["upos"] != "PUNCT"] or ws
        top = next((w for w in tops if w["upos"] in CONTENT), tops[0])
        a, b = g[0]["start"], g[-1]["end"]
        out.append({"id": i, "text": text[a:b], "upos": top["upos"], "xpos": top["xpos"], "deprel": top["deprel"],
                    "head": owner.get(top["head"], 0), "start": a, "end": b})
    return out


def build_phrases_en(words: list[dict]) -> list[dict]:
    """格式和 phrases.build_phrases 相同：{start, end, word_ids, punct}，依位置排序、覆蓋整句。"""
    by_id = {w["id"]: w for w in words}
    units = [{"ids": [w["id"]], "punct": is_punct(w) or w["upos"] == "PUNCT" and not any(c.isalnum() for c in w["text"])} for w in words]

    def fits(a, b) -> bool:
        ids = a["ids"] + b["ids"]
        return len(ids) <= MAX_WORDS and sum(by_id[i]["upos"] in CONTENT for i in ids) <= MAX_CONTENT

    def linked(a, b, content_only: bool) -> bool:
        for i in a["ids"]:
            w = by_id[i]
            if w["head"] in b["ids"] and w["deprel"] in FORWARD:
                # 副詞只有緊貼在它修飾的詞前面、或是否定詞時才併（very warm、not rise）
                if w["deprel"] == "advmod" and i != a["ids"][-1]:
                    continue
                if not content_only or w["deprel"] in ("det", "amod", "compound", "nummod", "nmod:poss", "det:predet"):
                    return True
        return any(by_id[i]["head"] in a["ids"] and by_id[i]["deprel"] in BACKWARD for i in b["ids"])

    # 先組名詞片語，再把功能詞黏上去：順序反過來的話，介系詞會先佔掉長度
    for content_only in (True, False):
        changed = True
        while changed:
            changed = False
            for i in range(len(units) - 2, -1, -1):          # 從右往左：英文的中心詞在右邊
                a, b = units[i], units[i + 1]
                if not a["punct"] and not b["punct"] and fits(a, b) and linked(a, b, content_only):
                    a["ids"] += b["ids"]
                    del units[i + 1]
                    changed = True
    return [{"start": by_id[u["ids"][0]]["start"], "end": by_id[u["ids"][-1]]["end"], "word_ids": u["ids"], "punct": u["punct"]} for u in units]
