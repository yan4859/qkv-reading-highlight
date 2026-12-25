"""處理文件程式（定義 7-1～7-8）不需要模型的部分。"""

from __future__ import annotations

import json

import numpy as np
import pytest

from reading_highlight.extract.model import Block, Document, TocEntry
from reading_highlight.mark.lang import detect, unsupported_message
from reading_highlight.mark.levels import attention_final, build_levels, span_means
from reading_highlight.mark.units import FRONT, parse_selection, split_units, unit_text
from reading_highlight.mark.worker import split_groups
from reading_highlight.score.aggregate import mean_over
from reading_highlight.score.signals import heading_paths


def test_detect_languages():
    assert detect("這是一本關於經濟學的書，我們會討論國家發展。")["lang"] == "zh-hant"
    assert detect("这是一本关于经济学的书，我们会讨论国家发展。")["lang"] == "zh-hans"
    assert detect("This is a book about economics and the world.")["lang"] == "other"
    assert unsupported_message(detect("這是繁體")) is None
    assert "簡體" in unsupported_message(detect("这是简体的书，们会说"))


def _doc():
    blocks = [Block("para", "書名頁的字"),                      # 0：第一個目錄項之前
              Block("heading", "PART 1", level=1),               # 1
              Block("heading", "第1章 開始", level=2),           # 2
              Block("para", "第一段。"),                          # 3
              Block("heading", "1.1 小節", level=3),             # 4
              Block("para", "第二段。"),                          # 5
              Block("heading", "第2章 結束", level=2),           # 6
              Block("para", "第三段。"),                          # 7
              Block("reference", "某某著，某書。")]               # 8
    ch1 = TocEntry("第1章 開始", 2, 2, [TocEntry("1.1 小節", 3, 4)])
    ch2 = TocEntry("第2章 結束", 2, 6)
    toc = [TocEntry("PART 1", 1, 1, [ch1, ch2])]
    return Document("測試書", "zh", blocks, toc, "epub")


def test_split_units_whole_book():
    units = split_units(_doc())
    assert [u.title for u in units] == [FRONT, "第1章 開始", "第2章 結束"]   # PART 頁沒有段落，略過
    assert units[1].ancestors == ["PART 1"]
    assert (units[1].start, units[1].end) == (2, 6)
    assert (units[2].start, units[2].end) == (6, 9)


def test_unit_text_and_query_paths():
    doc = _doc()
    units = split_units(doc)
    front = unit_text(doc, units[0])
    assert front["chapter_title"] == ""                               # 「（開頭）」不放進查詢
    assert set(heading_paths(front).values()) == {"測試書"}
    t = unit_text(doc, units[1], book_title="自訂書名")
    paths = heading_paths(t)
    para2 = next(b["id"] for b in t["blocks"] if b["text"] == "第二段。")
    assert paths[para2] == "自訂書名 › 第1章 開始 › 1.1 小節"
    # 參考資料預設不進模型；實驗開關打開時改成段落
    t2 = unit_text(doc, units[2])
    assert [b["kind"] for b in t2["blocks"]] == ["heading", "para", "reference"]
    t3 = unit_text(doc, units[2], include_references=True)
    assert t3["blocks"][2]["kind"] == "para" and t3["blocks"][2]["orig_kind"] == "reference"


def test_txt_without_headings_is_one_unit():
    doc = Document("我的筆記", "zh", [Block("para", "甲。"), Block("para", "乙。")], [], "txt")
    units = split_units(doc)
    assert len(units) == 1 and units[0].title == ""
    assert set(heading_paths(unit_text(doc, units[0])).values()) == {"我的筆記"}


def test_parse_selection():
    assert parse_selection(None, 4) == [1, 2, 3, 4]
    assert parse_selection("1,3-4", 4) == [1, 3, 4]
    assert parse_selection("2，2", 4) == [2]
    with pytest.raises(ValueError):
        parse_selection("5", 4)


def test_split_groups_prefers_headings():
    blocks = [{"id": 0, "kind": "heading"}, {"id": 1, "kind": "para"}, {"id": 2, "kind": "para"},
              {"id": 3, "kind": "heading"}, {"id": 4, "kind": "para"},
              {"id": 5, "kind": "heading"}, {"id": 6, "kind": "para"}, {"id": 7, "kind": "para"},
              {"id": 8, "kind": "note"}]
    tj = {"blocks": blocks}
    tokens = {0: 5, 1: 40, 2: 40, 3: 5, 4: 30, 5: 5, 6: 60, 7: 60, 8: 999}
    assert split_groups(tj, tokens, 10_000) == [[0, 1, 2, 3, 4, 5, 6, 7]]      # 放得下就不切（註腳不算）
    g = split_groups(tj, tokens, 100)
    assert g[0] == [0, 1, 2] and g[1] == [3, 4]                                 # 小節不拆
    assert g[2:] == [[5, 6], [7]]                                               # 單一小節太長：段落邊界切
    assert sorted(i for grp in g for i in grp) == [0, 1, 2, 3, 4, 5, 6, 7]


def test_span_means_matches_mean_over():
    rng = np.random.default_rng(0)
    chars = rng.random(50).astype(np.float32)
    chars[[3, 4, 5, 20]] = np.nan
    starts = np.array([0, 3, 6, 18, 3])
    ends = np.array([3, 6, 18, 25, 4])
    got = span_means(chars, starts, ends)
    want = [mean_over(chars, a, b) for a, b in zip(starts, ends)]
    np.testing.assert_allclose(np.nan_to_num(got, nan=-1), np.nan_to_num(want, nan=-1), rtol=1e-6)


def test_build_levels_and_attention_final():
    text = {"full_text": "標題\n甲乙，丙丁。",
            "blocks": [{"id": 0, "kind": "heading", "text": "標題", "char_start": 0, "char_end": 2},
                       {"id": 1, "kind": "para", "text": "甲乙，丙丁。", "char_start": 3, "char_end": 9}]}
    w = lambda i, t, a, b, upos="NOUN": {"id": i, "text": t, "upos": upos, "xpos": "NN", "start": a, "end": b}
    nlp = {"blocks": [
        {"block_id": 0, "sentences": [{"start": 0, "end": 2, "words": [w(1, "標題", 0, 2)],
                                       "phrases": [{"start": 0, "end": 2, "punct": False}]}]},
        {"block_id": 1, "sentences": [{"start": 3, "end": 9,
                                       "words": [w(1, "甲乙", 3, 5), w(2, "，", 5, 6, "PUNCT"), w(3, "丙丁", 6, 8),
                                                 w(4, "。", 8, 9, "PUNCT")],
                                       "phrases": [{"start": 3, "end": 5, "punct": False},
                                                   {"start": 5, "end": 6, "punct": True},
                                                   {"start": 6, "end": 8, "punct": False},
                                                   {"start": 8, "end": 9, "punct": True}]}]}]}
    sig = np.array([9, 9, np.nan, 1, 1, np.nan, 3, 3, np.nan], dtype=np.float32)
    lv = build_levels(text, nlp, {"icr_sel": sig, "lookback": sig[::-1].copy()})
    ph = lv["phrase"]
    assert ph["content"].tolist() == [False, True, False, True, False]   # 標題、標點不算
    assert np.isnan(ph["pct"]["icr_sel"][0])
    assert ph["pct"]["icr_sel"][1] < ph["pct"]["icr_sel"][3]               # 1 < 3
    f = attention_final({"icr_sel": np.array([0.2, np.nan, np.nan]), "lookback": np.array([0.6, 0.4, np.nan])})
    assert f[0] == pytest.approx(0.4) and f[1] == pytest.approx(0.4) and np.isnan(f[2])
    assert lv["sentence"]["start"].tolist() == [0, 3]


def test_render_single_file(tmp_path):
    from reading_highlight.mark.render import render_html

    doc = _doc()
    units = split_units(doc)[1:2]
    t = unit_text(doc, units[0])
    n = len([1 for b in t["blocks"] if b["kind"] in ("heading", "para")])
    lv = {name: {"start": [0], "end": [1], "block": [1], "sent": [0], "content": [1],
                 "pct": {"icr_sel": [0.5], "lookback": [None], "freq": [0.1], "titlechar": [0.9]}}
          for name in ("word", "phrase", "sentence")}
    res = {"model": "m", "units": [{"levels": lv, "tokens": 10, "groups": 1}]}
    html = render_html("測試書</script>", units, {"units": [t]}, res, source_name="a.epub", key="k")
    assert html.count("<script") == 2 and "</script>\"" not in html             # 資料裡的 </ 有跳脫
    blob = html.split('id="rhl-data">', 1)[1].split("</script>", 1)[0]
    data = json.loads(blob)
    assert data["units"][0]["lv"]["phrase"]["p"]["lookback"] == [-1]
    assert [m["id"] for m in data["methods"]] == ["attn", "icr_sel", "freq", "titlechar"]
    assert n >= 1


def test_wcag_fade_limit_matches_page():
    """網頁裡最淡的顏色（淡 2、淡化程度 100%）和背景的對比要 ≥ 4.5:1（定義 19）。用同一套公式在這裡重算。"""
    def lin(v):
        v /= 255
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4

    def lum(c):
        return 0.2126 * lin(c[0]) + 0.7152 * lin(c[1]) + 0.0722 * lin(c[2])

    def contrast(a, b):
        x, y = lum(a), lum(b)
        return (max(x, y) + 0.05) / (min(x, y) + 0.05)

    bg, fg = (251, 250, 246), (29, 28, 26)
    mix = lambda t: tuple(round(f + (b - f) * t) for f, b in zip(fg, bg))
    lo, hi = 0.0, 1.0
    for _ in range(40):
        m = (lo + hi) / 2
        lo, hi = (m, hi) if contrast(mix(m), bg) >= 4.5 else (lo, m)
    while lo > 0 and contrast(mix(lo), bg) < 4.5:
        lo -= 0.001
    assert contrast(mix(lo), bg) >= 4.5
    assert contrast(mix(lo + 0.02), bg) < 4.6        # 真的淡到接近下限，不是一直停在黑色
    js = open(__import__("reading_highlight.mark.render", fromlist=["HERE"]).HERE / "page.js", encoding="utf-8").read()
    assert "BG = [251, 250, 246], FG = [29, 28, 26]" in js
