"""把字元層的分數對齊到詞、片語、向量片語、句（定義 6-1、10-3），轉成章內百分位。

對齊方式和 score/aggregate.py 相同：每個單位取它所有字的平均（沒有分數的字略過）。
百分位也用 aggregate.percentile（同分取平均名次），範圍是同一章、同一層的「內容單位」：
段落裡、不是標點的單位（標題不標示）。

網頁只需要百分位：預設合成（2-5）本來就是百分位的加權平均，其他方法只看排序，
百分位和原始值的排序相同。原始值另外存一份到 SSD（7-8）。
"""

from __future__ import annotations

import numpy as np

from ..nlp.phrases import is_punct
from ..score.aggregate import percentile
from ..score.signals_text import is_punct_text

LEVELS = ("word", "phrase", "vphrase", "sentence")


def span_means(chars: np.ndarray, starts: np.ndarray, ends: np.ndarray) -> np.ndarray:
    """每個 [start, end) 範圍內有分數的字的平均；全部沒分數是 NaN。和 aggregate.mean_over 相同，只是一次算完。"""
    f = np.isfinite(chars)
    cs = np.concatenate([[0.0], np.cumsum(np.where(f, chars, 0.0))])
    cf = np.concatenate([[0], np.cumsum(f)])
    cnt = cf[ends] - cf[starts]
    with np.errstate(invalid="ignore", divide="ignore"):
        out = (cs[ends] - cs[starts]) / cnt
    return np.where(cnt > 0, out, np.nan)


def level_units(text_json: dict, nlp_json: dict) -> dict[str, dict[str, np.ndarray]]:
    """每層的單位：start、end（full_text 座標）、所屬區塊、所屬句子、是不是內容單位。"""
    kind = {b["id"]: b["kind"] for b in text_json["blocks"]}
    full = text_json["full_text"]
    rows = {lv: {"start": [], "end": [], "block": [], "sent": [], "content": []} for lv in LEVELS}
    sid = 0
    for b in nlp_json["blocks"]:
        para = kind.get(b["block_id"]) == "para"
        for s in b["sentences"]:
            items = {
                "word": [(w["start"], w["end"], is_punct(w)) for w in s["words"]],
                "phrase": [(p["start"], p["end"], p["punct"]) for p in s["phrases"]],
                "vphrase": [(p["start"], p["end"], p["punct"]) for p in s.get("vphrases", [])],
                "sentence": [(s["start"], s["end"], is_punct_text(full[s["start"]:s["end"]]))],
            }
            for lv, lst in items.items():
                r = rows[lv]
                for a, e, punct in lst:
                    r["start"].append(a)
                    r["end"].append(e)
                    r["block"].append(b["block_id"])
                    r["sent"].append(sid)
                    r["content"].append(para and not punct)
            sid += 1
    # 舊的結果沒有向量片語：那一層整個不出現
    return {lv: {k: np.asarray(v, dtype=bool if k == "content" else np.int64) for k, v in r.items()}
            for lv, r in rows.items() if r["start"]}


def build_levels(text_json: dict, nlp_json: dict, char_signals: dict[str, np.ndarray]) -> dict:
    """回傳 {層: {start, end, block, sent, content, raw: {分數: 值}, pct: {分數: 0～1 或 NaN}}}。"""
    out = {}
    for lv, u in level_units(text_json, nlp_json).items():
        raw = {k: span_means(v, u["start"], u["end"]) for k, v in char_signals.items()}
        pct = {k: percentile(v, u["content"]) for k, v in raw.items()}
        out[lv] = {**u, "raw": raw, "pct": pct}
    return out


def combine(pct: dict[str, np.ndarray], weights: list[tuple[str, float]]) -> np.ndarray:
    """照方法定義（strategies.py）把幾種訊號的百分位加權平均；某個訊號沒有值時只用其他的。"""
    num = den = 0.0
    for k, w in weights:
        p = np.asarray(pct[k], dtype=float)
        ok = np.isfinite(p)
        num = num + np.nan_to_num(p) * w * ok
        den = den + ok * w
    with np.errstate(invalid="ignore", divide="ignore"):
        return np.where(den > 0, num / den, np.nan)


def attention_final(pct: dict[str, np.ndarray], w_icr: float = 0.5) -> np.ndarray:
    """2-5 的預設方法（注意力法）。"""
    from .strategies import weights

    return combine(pct, weights("attn", {"wIcr": w_icr * 100}))


def compact(levels: dict, signals: list[str]) -> dict:
    """網頁用的精簡版：位置用整數、百分位乘 1000 取整數（-1＝沒有分數）。"""
    out = {}
    for lv, t in levels.items():
        out[lv] = {
            "s": t["start"].tolist(),
            "e": t["end"].tolist(),
            "b": t["block"].tolist(),
            "n": t["sent"].tolist(),
            "c": t["content"].astype(int).tolist(),
            "p": {k: np.where(np.isfinite(t["pct"][k]), np.rint(np.nan_to_num(t["pct"][k]) * 1000), -1)
                  .astype(int).tolist() for k in signals if k in t["pct"]},
        }
    return out


def round_sig(a: np.ndarray, digits: int = 6) -> list:
    """存檔用：保留 6 位有效數字，NaN 存成 None。"""
    out = []
    for x in np.asarray(a, dtype=float):
        out.append(None if not np.isfinite(x) else float(f"{x:.{digits}g}"))
    return out
