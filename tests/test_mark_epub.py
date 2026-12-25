"""epub 輸出（定義 8-1～8-3）：對回原書、包 span、讀回來一字不差；網頁和 epub 的標示算法一致。"""

from __future__ import annotations

import json
import re
import zipfile

import pytest

from reading_highlight.extract.epub import read_epub
from reading_highlight.mark.epub_out import T_LIMIT, align_block, map_file, style_css, text_stream, wrap_ranges, write_epub
from reading_highlight.mark.labels import BOLD, DEFAULTS, FADE1, FADE2, check_settings, labels, tiebreak
from reading_highlight.mark.render import HERE


def test_text_stream_entities_skip_and_compose():
    raw = "<html><head><title>T</title><style>p{}</style></head><body><p>A&amp;B<rt>x</rt>ē</p></body></html>"
    st = text_stream(raw)
    assert "".join(c.ch for c in st) == "A&B" + "ē"
    amp = st[1]
    assert raw[amp.start:amp.end] == "&amp;"            # 實體算一個字，位置包住整個實體
    assert raw[st[3].start:st[3].end] == "ē"      # 組合字合成一個


def test_align_skips_footnote_marks_and_whitespace():
    raw = "<p>甲乙\n  <em>丙丁</em><sup>12</sup>，戊 己。</p>"
    st = text_stream(raw)
    mp, _ = align_block("甲乙丙丁，戊 己。", st, 0)
    got = "".join(st[j].ch if j is not None else "_" for j in mp)
    assert got == "甲乙丙丁，戊_己。"
    # 片語「乙丙」跨過 <em>：拆成兩段包
    ranges = wrap_ranges(mp, st, 1, 3)
    assert [raw[s:e] for s, e in ranges] == ["乙", "丙"]


def test_unalignable_block_does_not_derail_the_rest():
    raw = "<p>第一段。</p><p>第二段。</p>"
    maps, _ = map_file(raw, ["圖片字標題", "第一段。", "第二段。"])
    assert maps[0] is None and maps[1] is not None and maps[2] is not None


def _toy_epub(path):
    xhtml = ('<?xml version="1.0" encoding="utf-8"?>\n<html xmlns="http://www.w3.org/1999/xhtml"><head><title>t</title></head>'
             '<body><h1 id="c1">第一章</h1><p>經濟學家<em>思考</em>的方式，和一般人&amp;不同<sup>1</sup>。</p>'
             '<p>第二段比較短。</p></body></html>')
    nav = ('<?xml version="1.0" encoding="utf-8"?>\n<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops">'
           '<head><title>nav</title></head><body><nav epub:type="toc"><ol><li><a href="c1.xhtml#c1">第一章</a></li></ol></nav></body></html>')
    opf = ('<?xml version="1.0" encoding="utf-8"?>\n<package xmlns="http://www.idpf.org/2007/opf" version="3.0">'
           '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>測試</dc:title><dc:language>zh-TW</dc:language></metadata>'
           '<manifest><item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>'
           '<item id="c1" href="c1.xhtml" media-type="application/xhtml+xml"/></manifest>'
           '<spine><itemref idref="c1"/></spine></package>')
    container = ('<?xml version="1.0"?><container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
                 '<rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles></container>')
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        z.writestr("META-INF/container.xml", container)
        z.writestr("OEBPS/content.opf", opf)
        z.writestr("OEBPS/nav.xhtml", nav)
        z.writestr("OEBPS/c1.xhtml", xhtml)


def test_write_epub_round_trip(tmp_path):
    src, dst = tmp_path / "a.epub", tmp_path / "a.標示.epub"
    _toy_epub(src)
    doc = read_epub(src)
    para = next(i for i, b in enumerate(doc.blocks) if b.text.startswith("經濟學家"))
    text = doc.blocks[para].text
    assert text == "經濟學家思考的方式，和一般人&不同。"
    a = text.index("家思")
    marks = {para: [(a, a + 3, BOLD), (text.index("&"), text.index("&") + 3, FADE2)]}
    stats = write_epub(src, dst, doc, marks, dict(DEFAULTS))
    assert stats["blocks_unaligned"] == 0 and stats["files"] == 1
    with zipfile.ZipFile(dst) as z:
        assert z.namelist()[0] == "mimetype" and z.getinfo("mimetype").compress_type == zipfile.ZIP_STORED
        out = z.read("OEBPS/c1.xhtml").decode()
    assert '<span class="rhl-b">家</span><em><span class="rhl-b">思考</span></em>' in out
    assert '<span class="rhl-f2">&amp;不同</span>' in out
    assert ".rhl-b{font-weight:700" in out
    assert [b.text for b in read_epub(dst).blocks] == [b.text for b in doc.blocks]   # 字一個都沒變
    assert read_epub(src).blocks[para].text == text                                   # 原檔不動


def test_fade_opacity_keeps_contrast_on_white_and_dark():
    css = style_css(DEFAULTS)
    f2 = float(re.search(r"\.rhl-f2\{opacity:([\d.]+)", css).group(1))
    assert 0.5 < f2 < 0.75 and abs(f2 - (1 - T_LIMIT)) < 1e-3

    def lin(v):
        v /= 255
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4

    def contrast(a, b):
        la, lb = (0.2126 * lin(c[0]) + 0.7152 * lin(c[1]) + 0.0722 * lin(c[2]) for c in (a, b))
        return (max(la, lb) + 0.05) / (min(la, lb) + 0.05)

    for fg, bg in (((17, 17, 17), (255, 255, 255)), ((255, 255, 255), (17, 17, 17))):
        shown = tuple(bg[k] + (fg[k] - bg[k]) * f2 for k in range(3))
        assert contrast(shown, bg) >= 4.5


def test_labels_defaults_match_page_js():
    js = (HERE / "page.js").read_text("utf-8")
    m = re.search(r"const DEFAULTS = (\{.*?\});", js, re.S)
    page = json.loads(re.sub(r"(\w+):", r'"\1":', m.group(1)))
    page.pop("size")
    assert page == DEFAULTS
    assert tiebreak(0) == pytest.approx(((1 * 2654435761) % 2**32) / 2**32)


def test_labels_rules():
    # 一段 10 個片語：加粗 10% → 1 個、淡化 15% → 各 2 個（銀行家捨入 1.5 → 2）
    L = {"s": list(range(10)), "e": list(range(1, 11)), "b": [0] * 10, "n": [0] * 5 + [1] * 5, "c": [1] * 10,
         "p": {"icr_sel": [900, 100, 500, 800, 200, 300, 700, 600, 400, 0],
               "lookback": [900, 100, 500, 800, 200, 300, 700, 600, 400, 0]}}
    S = check_settings({}, ["attn"])
    lab = labels(L, S)
    assert lab[0] == BOLD and lab.count(BOLD) == 1
    assert lab[9] == FADE2 and lab[1] == FADE2 and lab.count(FADE1) == 2
    # 每句上限 1、加粗 30% → 3 個，但第一句只能 1 個
    lab = labels(L, check_settings({"bold": 30, "cap": 1}, ["attn"]))
    assert sum(1 for i in range(5) if lab[i] == BOLD) == 1
    with pytest.raises(ValueError):
        check_settings({"method": "embed"}, ["attn"])


def test_merge_short_paragraphs():
    """一行一段的詩：不併時每行都有粗體，併了以後大約 10%；merge=0 和以前一樣（13-6）。"""
    from reading_highlight.mark.labels import BOLD, DEFAULTS, labels

    n = 100                                   # 50 行、每行 2 個片語
    L = {"s": list(range(n)), "e": list(range(1, n + 1)), "b": [i // 2 for i in range(n)], "n": [i // 2 for i in range(n)],
         "c": [1] * n, "p": {"icr_sel": [(i * 37) % 100 for i in range(n)], "lookback": [(i * 61) % 100 for i in range(n)]}}
    assert labels(L, {**DEFAULTS}).count(BOLD) == 50
    lab = labels(L, {**DEFAULTS, "merge": 10})
    assert lab.count(BOLD) == 10
    L2 = {**L, "b": [0] * 97 + [1] * 3}       # 尾巴不滿一組：併進前一組，不會自己變一組
    assert labels(L2, {**DEFAULTS, "merge": 10}) == labels({**L, "b": [0] * n}, {**DEFAULTS})
