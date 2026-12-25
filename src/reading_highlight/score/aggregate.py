"""把各種分數對齊到 token、字、詞、片語、句五層，合成最終分數、決定標示級別（定義 2-5、2-6）。

對齊方式：先全部轉成「字元層」（一個字被幾個 token 蓋到就取平均；片語、詞層的分數分給它的每個字），
再對每個單位取它所有字的平均（沒有分數的字略過）。
"""

from __future__ import annotations

import math

import numpy as np

SIGNALS = ["icr_sel", "icr_all", "lookback", "embed", "cppl", "freq", "titlechar"]
LABELS = ("bold", "none", "fade1", "fade2")
BOLD_RATIO = 0.10
FADE_RATIO = 0.15   # 兩級各 15%
BOLD_MAX_RATIO = 0.20


def tokens_to_chars(values: np.ndarray, spans: list, n_chars: int) -> np.ndarray:
    acc = np.zeros(n_chars)
    cnt = np.zeros(n_chars)
    for v, sp in zip(values, spans):
        if sp is None or not np.isfinite(v):
            continue
        acc[sp[0]:sp[1]] += v
        cnt[sp[0]:sp[1]] += 1
    out = np.full(n_chars, np.nan, dtype=np.float32)
    m = cnt > 0
    out[m] = acc[m] / cnt[m]
    return out


def units_to_chars(values: np.ndarray, units: list[dict], n_chars: int) -> np.ndarray:
    out = np.full(n_chars, np.nan, dtype=np.float32)
    for v, u in zip(values, units):
        if np.isfinite(v):
            out[u["start"]:u["end"]] = v
    return out


def mean_over(chars: np.ndarray, start: int, end: int) -> float:
    seg = chars[start:end]
    seg = seg[np.isfinite(seg)]
    return float(seg.mean()) if len(seg) else math.nan


def percentile(values: np.ndarray, mask: np.ndarray) -> np.ndarray:
    """章內百分位（0～1，平均名次處理同分）。mask 以外、或沒有分數的是 NaN。"""
    out = np.full(len(values), np.nan)
    idx = np.where(mask & np.isfinite(values))[0]
    if len(idx) == 0:
        return out
    v = values[idx]
    order = np.argsort(v, kind="mergesort")
    ranks = np.empty(len(v))
    ranks[order] = np.arange(len(v))
    # 同分取平均名次
    uniq, inv = np.unique(v, return_inverse=True)
    sums = np.bincount(inv, weights=ranks)
    cnts = np.bincount(inv)
    ranks = (sums / cnts)[inv]
    out[idx] = (ranks + 0.5) / len(v)
    return out


def paragraph_labels(final: np.ndarray, groups: np.ndarray, content: np.ndarray) -> np.ndarray:
    """2-6：每段最高 10% 加粗（至少 1 個、最多不超過 20%）、最低 15% 淡 2、再上去 15% 淡 1。

    同一段的片語數少於 5 時，「至少 1 個」和「不超過 20%」衝突：照「至少 1 個」。
    """
    labels = np.array(["none"] * len(final), dtype=object)
    for g in np.unique(groups[content]):
        idx = np.where((groups == g) & content & np.isfinite(final))[0]
        n = len(idx)
        if n == 0:
            continue
        order = idx[np.argsort(-final[idx], kind="mergesort")]
        n_bold = max(1, min(round(BOLD_RATIO * n), max(1, math.floor(BOLD_MAX_RATIO * n))))
        n_f2 = round(FADE_RATIO * n)
        n_f1 = round(FADE_RATIO * n)
        if n_bold + n_f1 + n_f2 > n:
            n_f1 = max(0, min(n_f1, n - n_bold - n_f2))
            n_f2 = max(0, min(n_f2, n - n_bold - n_f1))
        labels[order[:n_bold]] = "bold"
        if n_f2:
            labels[order[n - n_f2:]] = "fade2"
        if n_f1:
            labels[order[n - n_f2 - n_f1:n - n_f2]] = "fade1"
    return labels


def final_scores(table: dict, content: np.ndarray, icr_key: str, weights=(0.5, 0.5)) -> tuple[np.ndarray, dict]:
    """2-5：標題相關度和被回看量各轉成章內百分位，加權平均（預設各半）。"""
    p_icr = percentile(np.asarray(table[icr_key], dtype=float), content)
    p_lb = percentile(np.asarray(table["lookback"], dtype=float), content)
    w1, w2 = weights
    stack = np.vstack([p_icr * w1, p_lb * w2])
    wsum = np.vstack([np.isfinite(p_icr) * w1, np.isfinite(p_lb) * w2]).sum(0)
    with np.errstate(invalid="ignore"):
        final = np.nansum(stack, axis=0) / np.where(wsum > 0, wsum, np.nan)
    return final, {"pct_" + icr_key: p_icr, "pct_lookback": p_lb}


def build_tables(text_json: dict, nlp_json: dict, toks: dict, char_signals: dict[str, np.ndarray],
                 token_signals: dict[str, np.ndarray]) -> dict[str, dict]:
    """回傳 {層級: 欄名 → 值清單}。char_signals 每個都是 full_text 長度的字元層分數。"""
    full = text_json["full_text"]
    block_kind = {b["id"]: b["kind"] for b in text_json["blocks"]}
    char_block = np.full(len(full), -1, dtype=np.int64)
    for b in text_json["blocks"]:
        char_block[b["char_start"]:b["char_end"]] = b["id"]

    def rows_for(units, extra=None):
        t = {"start": [u["start"] for u in units], "end": [u["end"] for u in units],
             "block_id": [int(char_block[u["start"]]) for u in units],
             "text": [full[u["start"]:u["end"]] for u in units]}
        t["kind"] = [block_kind.get(b, "") for b in t["block_id"]]
        for k in SIGNALS:
            if k in char_signals:
                t[k] = [mean_over(char_signals[k], u["start"], u["end"]) for u in units]
        if extra:
            t.update(extra)
        return t

    tables = {}
    # token：注意力類分數用 token 本身的值，其餘取它蓋到的字的平均
    tok_units, tok_idx = [], []
    for i, sp in enumerate(toks["spans"]):
        if sp is not None:
            tok_units.append({"start": sp[0], "end": sp[1]})
            tok_idx.append(i)
    t = rows_for(tok_units, {"token_index": tok_idx, "token_id": [toks["ids"][i] for i in tok_idx]})
    for k, v in token_signals.items():
        t[k] = [float(v[i]) for i in tok_idx]
    tables["token"] = t
    # 字
    chars = [{"start": i, "end": i + 1} for i in range(len(full)) if char_block[i] >= 0
             and block_kind.get(int(char_block[i])) in ("heading", "para") and not full[i].isspace()]
    tables["char"] = rows_for(chars)
    # 詞、片語、句
    words, phrases, sents = [], [], []
    for b in nlp_json["blocks"]:
        for si, s in enumerate(b["sentences"]):
            sents.append({"start": s["start"], "end": s["end"]})
            for w in s["words"]:
                words.append({"start": w["start"], "end": w["end"], "upos": w["upos"]})
            for p in s["phrases"]:
                phrases.append({"start": p["start"], "end": p["end"], "punct": p["punct"],
                                "sentence": len(sents) - 1})
    tables["word"] = rows_for(words, {"upos": [w["upos"] for w in words]})
    tables["phrase"] = rows_for(phrases, {"punct": [p["punct"] for p in phrases],
                                          "sentence": [p["sentence"] for p in phrases]})
    tables["sentence"] = rows_for(sents)
    return tables


def label_phrases(ph: dict) -> dict:
    """在片語表加上百分位、最終分數、標示級別（挑過頭版和全頭版各一套）。"""
    kind = np.array(ph["kind"])
    punct = np.array(ph["punct"], dtype=bool)
    content = (kind == "para") & ~punct
    groups = np.array(ph["block_id"])
    for icr_key, suffix in (("icr_sel", ""), ("icr_all", "_allheads")):
        if icr_key not in ph:
            continue
        final, pcts = final_scores(ph, content, icr_key)
        ph.update({k: list(v) for k, v in pcts.items()})
        ph["final" + suffix] = list(final)
        ph["label" + suffix] = list(paragraph_labels(final, groups, content))
    return ph
