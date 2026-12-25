"""網頁（page.js）標示算法的 Python 版，給 epub 輸出用（定義 8-2：網頁看到的和 epub 一模一樣）。

輸入是 render.page_data 裡的一層（s/e/b/n/c 和整數百分位 p），和網頁吃的是同一份資料；
每一步都照 page.js 的 scores()、labels() 寫，連浮點運算的順序都一樣。改其中一邊就要改另一邊，
tests/test_mark_epub.py 會拿瀏覽器算出的結果對照。
"""

from __future__ import annotations

from ..i18n import RhlError
from .strategies import METHODS, weights

DEFAULTS = {"method": "attn", "level": "phrase", "bold": 10, "fade": 15, "strength": 100, "weight": 700,
            "wIcr": 50, "cap": 0, "merge": 0}
LEVELS = ("word", "phrase", "vphrase", "sentence")
NONE, BOLD, FADE1, FADE2 = 0, 1, 2, 3


def tiebreak(i: int) -> float:
    """page.js 的 tiebreak：(Math.imul(i + 1, 2654435761) >>> 0) / 2^32。"""
    return (((i + 1) * 2654435761) & 0xFFFFFFFF) / 4294967296


def round_half_even(x: float) -> int:
    return round(x)   # Python 的 round 就是銀行家捨入，和 page.js 的 roundHalfEven 一樣


def scores(L: dict, S: dict) -> list[float]:
    """每個單位的分數：照方法定義（strategies.py）把百分位加權平均；-1＝沒有分數。"""
    ws = [(L["p"][k], w) for k, w in weights(S["method"], S)]
    out = []
    for i in range(len(L["s"])):
        num = den = 0
        for p, w in ws:
            if p[i] >= 0:
                den += w
                num += p[i] * w
        out.append(num / den if den > 0 else -1)
    return out


def merge_short(L: dict, ok: list[int], size: int) -> dict[int, int]:
    """段落 → 組。連續的短段湊到至少 size 個可標示單位才算一組（定義 13-6，網頁和 epub 一樣）。

    「每段至少粗一處」遇到詩（一行一段）和小說對話（一句一段）會變成行行都粗，所以要湊成組再算比例。
    最後不滿 size 的併進前一組。"""
    count: dict[int, int] = {}
    for i in ok:
        count[L["b"][i]] = count.get(L["b"][i], 0) + 1
    out: dict[int, int] = {}
    g = got = 0
    for b in sorted(count):
        out[b] = g
        got += count[b]
        if got >= size:
            g, got = g + 1, 0
    if got and g:
        out = {b: min(x, g - 1) for b, x in out.items()}
    return out


def labels(L: dict, S: dict) -> list[int]:
    sc = scores(L, S)
    n = len(L["s"])
    lab = [NONE] * n
    groups: dict[int, list[int]] = {}
    ok = [i for i in range(n) if L["c"][i] and sc[i] >= 0]
    merged = merge_short(L, ok, S["merge"]) if S.get("merge") else None
    for i in ok:
        b = L["b"][i]
        groups.setdefault(merged[b] if merged else b, []).append(i)
    br, fr = S["bold"] / 100, S["fade"] / 100
    cap_ratio = max(0.2, 2 * br)
    cap = 0 if S["level"] == "sentence" else S["cap"]
    by_pos = METHODS[S["method"]]["tie"] == "pos"
    for idx in groups.values():
        if by_pos:
            idx.sort(key=lambda i: (-sc[i], i))
        else:
            idx.sort(key=lambda i: (-sc[i], tiebreak(i), i))
        m = len(idx)
        nb = 0 if br <= 0 else max(1, min(round_half_even(br * m), max(1, int(cap_ratio * m // 1))))
        nf2 = nf1 = round_half_even(fr * m)
        if nb + nf1 + nf2 > m:
            nf1 = max(0, min(nf1, m - nb - nf2))
            nf2 = max(0, min(nf2, m - nb - nf1))
        per_sent: dict[int, int] = {}
        got = 0
        for i in idx:
            if got >= nb:
                break
            if cap > 0:
                c = per_sent.get(L["n"][i], 0)
                if c >= cap:
                    continue
                per_sent[L["n"][i]] = c + 1
            lab[i] = BOLD
            got += 1
        k, f = m - 1, 0
        while k >= 0 and f < nf2:
            i = idx[k]
            k -= 1
            if lab[i]:
                continue
            lab[i] = FADE2
            f += 1
        f = 0
        while k >= 0 and f < nf1:
            i = idx[k]
            k -= 1
            if lab[i]:
                continue
            lab[i] = FADE1
            f += 1
    return lab


RANGES = {"bold": (0, 30), "fade": (0, 30), "strength": (0, 100), "weight": (500, 900),
          "wIcr": (0, 100), "cap": (0, 4), "merge": (0, 100)}


def check_settings(S: dict, methods: list[str]) -> dict:
    """補上預設值並檢查範圍。不認得的鍵丟掉（網頁的字級這類只跟畫面有關）。"""
    out = {**DEFAULTS, **{k: v for k, v in S.items() if v is not None and k in DEFAULTS}}
    if out["method"] not in methods:
        raise RhlError("no_method", method=str(out["method"])[:40], have="、".join(methods))
    if out["level"] not in LEVELS:
        raise RhlError("no_level", level=str(out["level"])[:40], have="、".join(LEVELS))
    for k, (lo, hi) in RANGES.items():
        if isinstance(out[k], bool) or not isinstance(out[k], int) or not lo <= out[k] <= hi:
            raise RhlError("out_of_range", name=k, lo=lo, hi=hi)
    return out
