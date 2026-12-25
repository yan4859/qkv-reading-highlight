"""向量片語（定義 10-3）：相鄰的詞要不要併，看交界的向量差名次。"""

import numpy as np

from reading_highlight.nlp.vphrases import _rank01, add_vphrases, boundary_ranks, build_vphrases_block


def _words(text_parts, upos=None):
    ws, pos = [], 0
    for i, t in enumerate(text_parts):
        u = (upos or {}).get(i, "PUNCT" if t in "，。" else "NOUN")
        ws.append({"id": i + 1, "text": t, "upos": u, "xpos": "", "deprel": "dep", "head": 0,
                   "start": pos, "end": pos + len(t)})
        pos += len(t)
    return ws, pos


def test_rank01_ties_and_order():
    r = _rank01(np.array([3.0, 1.0, 2.0, 2.0]))
    assert r[1] < r[2] == r[3] < r[0]
    assert np.all((r > 0) & (r < 1))


def test_boundary_ranks_lo_minus_hi():
    # 前段距離小、最後一層距離大 → 最該併（名次最小）
    lo = np.array([0.1, 0.9, 0.5])
    hi = np.array([0.9, 0.1, 0.5])
    r = boundary_ranks(lo, hi)
    assert r.argmin() == 0 and r.argmax() == 1


def test_merge_rules():
    parts = ["經濟", "學家", "認為", "，", "成本", "很", "重要", "。"]
    ws, n = _words(parts)
    lo, hi = np.full(n + 1, np.nan), np.full(n + 1, np.nan)
    ends = [w["end"] for w in ws]
    # 交界：經濟|學家 很像、學家|認為 不像、成本|很 沒資料、很|重要 中等
    lo[ends[0]], hi[ends[0]] = 0.05, 0.9
    lo[ends[1]], hi[ends[1]] = 0.9, 0.05
    lo[ends[5]], hi[ends[5]] = 0.5, 0.5
    out = build_vphrases_block([{"words": ws}], lo, hi, q=0.4)[0]
    texts = ["".join(parts[i - 1] for i in p["word_ids"]) for p in out]
    assert texts == ["經濟學家", "認為", "，", "成本", "很", "重要", "。"]
    # 首尾相接、標點單獨
    assert all(a["end"] == b["start"] for a, b in zip(out, out[1:]))
    assert [p["punct"] for p in out] == [False, False, True, False, False, False, True]


def test_max_chars_blocks_merge():
    parts = ["一二三四五", "六七八九"]
    ws, n = _words(parts)
    lo, hi = np.full(n + 1, np.nan), np.full(n + 1, np.nan)
    lo[5], hi[5] = 0.0, 1.0
    out = build_vphrases_block([{"words": ws}], lo, hi, q=1.0)[0]
    assert len(out) == 2          # 合起來 9 字，超過 8 字不併


def test_add_vphrases_marks_q():
    ws, n = _words(["甲", "乙"])
    nj = {"blocks": [{"block_id": 0, "sentences": [{"words": ws}]}]}
    add_vphrases(nj, np.full(n + 1, np.nan), np.full(n + 1, np.nan), q=0.3)
    assert nj["vphrase_q"] == 0.3
    assert len(nj["blocks"][0]["sentences"][0]["vphrases"]) == 2
