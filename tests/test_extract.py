import zipfile

import pytest

from reading_highlight.extract import chapter_text, load, main_chapters, pick_first_and_middle, save_chapter
from reading_highlight.extract.model import clean_text
from reading_highlight.store import ChapterStore

CONTAINER = """<?xml version="1.0"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
<rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles>
</container>"""


def xhtml(body: str, title: str = "t") -> str:
    return (f'<?xml version="1.0" encoding="utf-8"?><html xmlns="http://www.w3.org/1999/xhtml" '
            f'xmlns:epub="http://www.idpf.org/2007/ops"><head><title>{title}</title>'
            f'<style>p{{color:red}}</style></head><body>{body}</body></html>')


def make_epub(path, files: dict[str, str], *, nav: str | None = None, ncx: str | None = None, version="3.0"):
    items = "".join(f'<item id="f{i}" href="{n}" media-type="application/xhtml+xml"/>' for i, n in enumerate(files))
    spine = "".join(f'<itemref idref="f{i}"/>' for i in range(len(files)))
    if nav:
        items += '<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>'
    if ncx:
        items += '<item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>'
    opf = (f'<?xml version="1.0"?><package xmlns="http://www.idpf.org/2007/opf" version="{version}">'
           f'<metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>測試之書</dc:title>'
           f'<dc:language>zh-TW</dc:language></metadata><manifest>{items}</manifest>'
           f'<spine{" toc=\"ncx\"" if ncx else ""}>{spine}</spine></package>')
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("mimetype", "application/epub+zip")
        z.writestr("META-INF/container.xml", CONTAINER)
        z.writestr("OEBPS/content.opf", opf)
        for n, body in files.items():
            z.writestr(f"OEBPS/{n}", body)
        if nav:
            z.writestr("OEBPS/nav.xhtml", nav)
        if ncx:
            z.writestr("OEBPS/toc.ncx", ncx)
    return path


NAV = xhtml("""<nav epub:type="toc"><ol>
<li><a href="pre.xhtml">前言</a></li>
<li><a href="p1.xhtml">PART1 理論</a><ol>
  <li><a href="c1.xhtml#h">第1章 由一個觀點開始</a><ol><li><a href="c1.xhtml#s1">第一節</a></li></ol></li>
  <li><a href="c2.xhtml#h">第2章 母嬰關係</a></li>
</ol></li>
<li><a href="p2.xhtml">PART2 應用</a><ol>
  <li><a href="c3.xhtml#h">第3章 本能行為</a></li>
</ol></li>
</ol></nav>""")

FILES = {
    "pre.xhtml": xhtml("<h1>前言</h1><p>這是前言。</p>"),
    "p1.xhtml": xhtml("<h1>PART1 理論</h1>"),
    "c1.xhtml": xhtml('<div>第<span class="big">1</span>章</div><h1 id="h">由一個觀點開始</h1>'
                      '<p>佛洛伊德說過一段話<span class="super">335</span>。</p>'
                      '<h4 id="s1">第一節</h4><p>研究人員\n發現了 睡眠不足的影響，'
                      'and English words stay apart<sup>2</sup>。面積 3 m<sup>2</sup>。</p>'
                      '<p>見註<a class="footnote" href="#fn1" id="r1">[1]</a>。</p>'
                      '<p id="fn1"><a href="#r1">[1]</a>這是註腳本文。</p>'),
    "c2.xhtml": xhtml('<div>第2章</div><h1 id="h"><span class="n">02</span>母嬰關係<span class="s">觀察紀錄</span></h1>'
                      '<p>第二章內容。</p>'),
    "p2.xhtml": xhtml("<h1>PART2 應用</h1>"),
    "c3.xhtml": xhtml('<h1 id="h">第3章 本能行為</h1><p>第三章內容<br/>換行之後。</p><script>alert(1)</script>'),
}


@pytest.fixture
def book(tmp_path):
    return make_epub(tmp_path / "書.epub", FILES, nav=NAV)


def test_clean_text():
    assert clean_text("研究人員\n發現了 睡眠") == "研究人員發現了睡眠"
    assert clean_text("English  words\nhere") == "English words here"
    assert clean_text("前面　後面") == "前面　後面"          # 全形空格保留
    assert clean_text("第1章 由一個觀點", keep_spaces=True) == "第1章 由一個觀點"
    assert clean_text("a​b﻿") == "ab"


def test_epub3_toc_and_chapters(book):
    doc = load(book)
    assert doc.title == "測試之書" and doc.language == "zh-TW"
    chs = main_chapters(doc)
    assert [e.title for e in chs] == ["第1章 由一個觀點開始", "第2章 母嬰關係", "第3章 本能行為"]
    assert [e.title for e, _ in pick_first_and_middle(chs)] == ["第1章 由一個觀點開始", "第2章 母嬰關係"]


def test_chapter_text_boundaries_and_cleanup(book):
    doc = load(book)
    ct = chapter_text(doc, main_chapters(doc)[0])
    texts = [b["text"] for b in ct.blocks]
    assert ct.ancestors == ["PART1 理論"]
    assert texts[0] == "第1章"                       # 標題前的章號算在這一章
    assert "第2章" not in texts                       # 下一章的章號不會跑進來
    assert "佛洛伊德說過一段話。" in texts             # span.super 的註腳編號拿掉
    para = next(t for t in texts if t.startswith("研究人員"))
    assert para.startswith("研究人員發現了睡眠不足的影響，and English words stay apart。")
    assert para.endswith("面積 3 m2。")              # 不是註腳的上標保留
    assert "見註。" in texts
    kinds = {b["text"]: b["kind"] for b in ct.blocks}
    assert kinds["[1]這是註腳本文。"] == "note"          # 被註腳標記連到的段落標成 note
    assert ct.toc_children == [{"title": "第一節", "level": 1, "block_id": texts.index("第一節")}]
    # 字元位置對得上全文
    for b in ct.blocks:
        assert ct.full_text[b["char_start"]:b["char_end"]] == b["text"]


def test_heading_segments_and_script(book):
    doc = load(book)
    ch2 = chapter_text(doc, main_chapters(doc)[1])
    assert [b["text"] for b in ch2.blocks][:2] == ["第2章", "02 母嬰關係 觀察紀錄"]
    ch3 = chapter_text(doc, main_chapters(doc)[2])
    assert ch3.ancestors == ["PART2 應用"]
    assert "alert" not in ch3.full_text
    assert [b["text"] for b in ch3.blocks] == ["第3章 本能行為", "第三章內容", "換行之後。"]


def test_epub2_ncx(tmp_path):
    ncx = """<?xml version="1.0"?><ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1"><navMap>
<navPoint id="a"><navLabel><text>序章　開始</text></navLabel><content src="a.xhtml"/></navPoint>
<navPoint id="b"><navLabel><text>第一章　誕生</text></navLabel><content src="b.xhtml"/>
  <navPoint id="b1"><navLabel><text>小節</text></navLabel><content src="b.xhtml#x"/></navPoint></navPoint>
<navPoint id="c"><navLabel><text>第二章　形成</text></navLabel><content src="c.xhtml"/></navPoint>
</navMap></ncx>"""
    files = {"a.xhtml": xhtml("<h1>序章</h1><p>序。</p>"),
             "b.xhtml": xhtml('<h1>第一章</h1><p>一。</p><h2 id="x">小節</h2><p>節。</p>'),
             "c.xhtml": xhtml("<h1>第二章</h1><p>二。</p>")}
    doc = load(make_epub(tmp_path / "b.epub", files, ncx=ncx, version="2.0"))
    chs = main_chapters(doc)
    assert [e.title for e in chs] == ["第一章　誕生", "第二章　形成"]   # 序章不算正文
    assert [b["text"] for b in chapter_text(doc, chs[0]).blocks] == ["第一章", "一。", "小節", "節。"]


def test_subsection_numbers_are_not_chapters(tmp_path):
    nav = xhtml("""<nav epub:type="toc"><ol>
<li><a href="a.xhtml">第1箱 基本工具</a><ol><li><a href="a.xhtml#s1">1.1 論證</a></li><li><a href="a.xhtml#s2">1.2 演繹</a></li><li><a href="a.xhtml#s3">1.3 歸納</a></li></ol></li>
<li><a href="b.xhtml">第2箱 進階工具</a></li></ol></nav>""")
    files = {"a.xhtml": xhtml('<h1>第1箱</h1><h3 id="s1">1.1 論證</h3><p>a</p><h3 id="s2">1.2 演繹</h3><p>b</p><h3 id="s3">1.3 歸納</h3><p>c</p>'),
             "b.xhtml": xhtml("<h1>第2箱</h1><p>d</p>")}
    doc = load(make_epub(tmp_path / "t.epub", files, nav=nav))
    assert [e.title for e in main_chapters(doc)] == ["第1箱 基本工具", "第2箱 進階工具"]


def test_txt(tmp_path):
    p = tmp_path / "書.txt"
    p.write_text("前言\n\n這是前言。\n\n第一章　開始\n\n第一段\n接續。\n\n第二段。\n\n第二章　結束\n\n最後。\n", "utf-8")
    doc = load(p)
    chs = main_chapters(doc)
    assert [e.title for e in chs] == ["第一章　開始", "第二章　結束"]
    assert [b["text"] for b in chapter_text(doc, chs[0]).blocks] == ["第一章　開始", "第一段接續。", "第二段。"]
    big5 = tmp_path / "big5.txt"
    big5.write_bytes("第一章 測試\n\n繁體內容。\n".encode("big5"))
    assert load(big5).meta["encoding"] == "big5"


def test_save_chapter(book, tmp_path):
    doc = load(book)
    e = main_chapters(doc)[0]
    st = save_chapter(tmp_path / "chapters", "測試-01", book, doc, e,
                      chapter_number=1, chapters_total=3, reason="正文第一章")
    reopened = ChapterStore(st.path)
    t = reopened.read_json("text.json")
    assert t["chapter_title"] == "第1章 由一個觀點開始" and t["ancestors"] == ["PART1 理論"]
    assert t["stats"]["chars"] == len(t["full_text"])
    assert reopened.manifest["source"]["picked_because"] == "正文第一章"
    assert reopened.verify() == []


def test_unsupported_format(tmp_path):
    p = tmp_path / "a.pdf"
    p.write_bytes(b"%PDF")
    with pytest.raises(ValueError, match="epub 和 txt"):
        load(p)


def test_pick_skips_chapters_that_do_not_fit():
    from reading_highlight.extract.model import TocEntry

    chs = [TocEntry(title=f"第{i}箱", level=1, block_index=i) for i in range(1, 8)]
    too_long = {"第3箱", "第4箱"}
    picked = pick_first_and_middle(chs, fits=lambda e: e.title not in too_long)
    assert [e.title for e, _ in picked] == ["第1箱", "第5箱"]
    assert "改用最接近中段的第 5 章" in picked[1][1]
    picked = pick_first_and_middle(chs, fits=lambda e: e.title != "第1箱")
    assert [e.title for e, _ in picked] == ["第2箱", "第4箱"]
    assert pick_first_and_middle([]) == []


def test_reference_sections_are_kept_but_not_scored(tmp_path):
    nav = xhtml('<nav epub:type="toc"><ol><li><a href="a.xhtml">第1章 工具</a></li></ol></nav>')
    files = {"a.xhtml": xhtml('<h1>第1章 工具</h1><h3>1.1 論證</h3><p>論證是一組命題。</p>'
                              '<h6>參考書籍</h6><p>Nigel Warburton (2000). Thinking From A to Z</p>'
                              '<h3>1.2 演繹</h3><p>演繹是必然的推論。</p>')}
    doc = load(make_epub(tmp_path / "r.epub", files, nav=nav))
    ct = chapter_text(doc, main_chapters(doc)[0])
    kinds = [(b["kind"], b["text"][:6]) for b in ct.blocks]
    assert ("reference", "參考書籍") in kinds and ("reference", "Nigel ") in kinds
    assert ("heading", "1.2 演繹") in kinds and ("para", "演繹是必然的") in kinds
    assert "Nigel" not in ct.scored_text() and "演繹是必然的推論。" in ct.scored_text()
    assert ct.to_json()["stats"]["references"] == 2


def test_cross_references_and_circled_notes(tmp_path):
    nav = xhtml('<nav epub:type="toc"><ol><li><a href="a.xhtml">第1章 工具</a></li></ol></nav>')
    files = {"a.xhtml": xhtml('<h1>第1章 工具</h1><p>佛洛伊德說❶，而且❷。</p><p>①步驟一不是註腳。</p>'
                              '<h6>類似的工具</h6><p>1.4 有效性與健全性</p><p>7.6 悖論</p>'
                              '<h3>1.2 演繹</h3><p>演繹是必然的推論。</p>'
                              '<p>❶　摘自《壓抑》。</p><p>❷ 第二個註。</p><p>❸ 沒有對應記號，當一般段落。</p>')}
    doc = load(make_epub(tmp_path / "c.epub", files, nav=nav))
    ct = chapter_text(doc, main_chapters(doc)[0])
    k = {b["text"]: b["kind"] for b in ct.blocks}
    assert k["佛洛伊德說，而且。"] == "para"
    assert k["類似的工具"] == k["1.4 有效性與健全性"] == k["7.6 悖論"] == "reference"
    assert k["1.2 演繹"] == "heading"
    assert k["❶　摘自《壓抑》。"] == k["❷ 第二個註。"] == "note"
    assert k["❸ 沒有對應記號，當一般段落。"] == "para"
    for b in ct.blocks:
        assert ct.full_text[b["char_start"]:b["char_end"]] == b["text"]
