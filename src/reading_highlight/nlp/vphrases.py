"""向量片語（定義 10-2、10-3）：Stanza 的詞當最小單位，相鄰兩個詞要不要併成同一個標示單位，
看模型讀到交界時相鄰 token 的向量差，不用手寫的片語規則（phrases.py）。

交界的「差」：兩個 token 的餘弦距離，取兩層（在 10 章中文書上測過各種組合，這組最好）：
- 前段（第 2 層輸出）：同一個詞裡的 token 差得小；
- 最後一層：剛好相反，同一個詞裡的反而差得大。
兩者都在同一段裡換成名次百分位（「相對」），前段減最後一層，再換一次名次 → 0～1，越小越該併。

規則：
1. 只看同一句裡、兩邊都不是標點的交界；交界落在某個 token 中間的（例如「的前提」這種跨詞 token）
   沒有向量可比，不併。
2. 名次 ≤ Q 的交界，從最像的開始併，併完超過 MAX_CHARS 字就不併。
3. Q 校正成讓單位平均大小和規則片語一樣（同樣粗細，比的只有「邊界放在哪」）。

輸出格式和 phrases.build_phrases 相同：{start, end, word_ids, punct}，首尾相接覆蓋整句。
"""

from __future__ import annotations

import numpy as np

from .phrases import MAX_CHARS, char_units, is_punct

# 用 10 章中文書校正：單位數和規則片語相同時的門檻
VPHRASE_Q = 0.32


def _rank01(x: np.ndarray) -> np.ndarray:
    """名次百分位，0～1（同分給平均名次）。"""
    n = len(x)
    if n == 0:
        return x.astype(np.float64)
    order = np.argsort(x, kind="mergesort")
    r = np.empty(n, dtype=np.float64)
    r[order] = np.arange(n, dtype=np.float64)
    # 同分取平均
    xs = x[order]
    i = 0
    while i < n:
        j = i
        while j + 1 < n and xs[j + 1] == xs[i]:
            j += 1
        if j > i:
            r[order[i:j + 1]] = (i + j) / 2
        i = j + 1
    return (r + 0.5) / n


def boundary_ranks(lo: np.ndarray, hi: np.ndarray) -> np.ndarray:
    """一段裡各交界的「該不該併」名次：前段距離的名次 − 最後一層的名次，再換成名次。"""
    return _rank01(_rank01(lo) - _rank01(hi))


def build_vphrases_block(sentences: list[dict], bd_lo: np.ndarray, bd_hi: np.ndarray,
                         q: float = VPHRASE_Q, max_chars: int = MAX_CHARS) -> list[list[dict]]:
    """一段（區塊）的各句 → 各句的向量片語。bd_lo／bd_hi：以字元位置為索引的交界距離（NaN＝沒有）。"""
    cand = []   # (句, 詞索引 k：第 k 和 k+1 個詞之間)
    for si, s in enumerate(sentences):
        ws = s["words"]
        for k in range(len(ws) - 1):
            a, b = ws[k], ws[k + 1]
            if is_punct(a) or is_punct(b):
                continue
            pos = a["end"]
            if pos < len(bd_lo) and np.isfinite(bd_lo[pos]) and np.isfinite(bd_hi[pos]):
                cand.append((si, k, bd_lo[pos], bd_hi[pos]))
    rank = boundary_ranks(np.array([c[2] for c in cand]), np.array([c[3] for c in cand])) if cand else []
    merge_at: list[list[tuple[float, int]]] = [[] for _ in sentences]
    for (si, k, *_), r in zip(cand, rank):
        if r <= q:
            merge_at[si].append((float(r), k))
    out = []
    for si, s in enumerate(sentences):
        ws = s["words"]
        # 每個詞先自己一個單位，用「單位起點」表示；併 k 和 k+1 ＝ 拿掉 k+1 這個起點
        unit_of = list(range(len(ws)))
        size = {i: char_units(w["text"]) for i, w in enumerate(ws)}
        for _r, k in sorted(merge_at[si]):
            ua, ub = unit_of[k], unit_of[k + 1]
            if ua == ub or size[ua] + size[ub] > max_chars:
                continue
            for j in range(len(ws)):
                if unit_of[j] == ub:
                    unit_of[j] = ua
            size[ua] += size.pop(ub)
        phrases = []
        for i, w in enumerate(ws):
            if phrases and unit_of[i] == unit_of[i - 1]:
                p = phrases[-1]
                p["end"] = w["end"]
                p["word_ids"].append(w["id"])
            else:
                phrases.append({"start": w["start"], "end": w["end"], "word_ids": [w["id"]], "punct": is_punct(w)})
        out.append(phrases)
    return out


def add_vphrases(nlp_json: dict, bd_lo: np.ndarray, bd_hi: np.ndarray, q: float = VPHRASE_Q,
                 max_chars: int = MAX_CHARS) -> None:
    """在 nlp.json 的每一句加上 "vphrases"（只有段落；標題照樣用詞當單位，反正標題不標示）。"""
    for b in nlp_json["blocks"]:
        res = build_vphrases_block(b["sentences"], bd_lo, bd_hi, q, max_chars)
        for s, ph in zip(b["sentences"], res):
            s["vphrases"] = ph
    nlp_json["vphrase_q"] = q
