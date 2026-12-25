"""操作鏈：基本流程（工作單第 1～6、13、15、16 條；瀏覽器的部分在 test_browser_*.py）。"""
from __future__ import annotations

import io
import re
import zipfile

import pytest
from books import CHAPTERS, EN_CHAPTERS, make_docx, make_epub, markdown, text
from server import Live

from reading_highlight.extract.epub import read_epub
from reading_highlight.mark.labels import DEFAULTS, labels
from reading_highlight.serve.exports import PRESETS


@pytest.fixture(scope="module")
def live(tmp_path_factory):
    d = tmp_path_factory.mktemp("basic")
    (d / "shelf").mkdir()
    s = Live(d / "data", {"shelf": {"target": str(d / "shelf")}}, {"RHL_FAKE_LOG": str(d / "ran.txt")})
    s.dir = d
    s.ran = lambda: (d / "ran.txt").read_text("utf-8").splitlines() if (d / "ran.txt").exists() else []
    yield s
    s.stop()


def marked(epub: bytes) -> dict[str, list[tuple[str, str]]]:
    """epub 裡被標示的字：檔名 → [(字, 級別)]（逐字，和怎麼分段包無關）。"""
    out = {}
    with zipfile.ZipFile(io.BytesIO(epub)) as z:
        for n in z.namelist():
            if n.endswith(".xhtml") and "nav" not in n:
                raw = z.read(n).decode()
                out[n] = [(c, m.group(1)) for m in re.finditer(r'<span class="rhl-(b|f1|f2)">([^<]*)</span>', raw)
                          for c in __import__("html").unescape(m.group(2)) if not c.isspace()]
    return out


def expected(page: dict, S: dict) -> list[list[tuple[str, str]]]:
    out = []
    for u in page["units"]:
        L, full = u["lv"][S["level"]], "\n".join(b[2] for b in u["blocks"])
        out.append([(c, {1: "b", 2: "f1", 3: "f2"}[lab]) for i, lab in enumerate(labels(L, S)) if lab
                    for c in full[L["s"][i]:L["e"][i]] if not c.isspace()])
    return out


def test_01_epub_whole_flow(live, tmp_path):
    src = make_epub(tmp_path / "海水的節奏.epub")
    doc = live.upload(src)
    assert [u["title"] for u in doc["units"]] == [t for t, _ in CHAPTERS]
    live.run(doc["id"])
    page = live.page(doc["id"])
    assert [u["i"] for u in page["units"]] == [1, 2, 3]
    for S in ({}, {"level": "sentence"}, {"bold": 25, "fade": 5, "wIcr": 80, "cap": 1}, {"method": "freq", "level": "word"}, {"merge": 20}):
        full = {**DEFAULTS, **S}
        r, h, data = live.export(doc["id"], format="epub", versions=[{"settings": S}])
        assert r["name"] == "海水的節奏.標示.epub" and "UTF-8''" in h["Content-Disposition"]
        assert list(marked(data).values()) == expected(page, full)          # 網頁和 epub 標的字完全相同
        out = tmp_path / "out.epub"
        out.write_bytes(data)
        assert [b.text for b in read_epub(out).blocks] == [b.text for b in read_epub(src).blocks]


def test_02_add_chapters_later_without_recomputing(live, tmp_path):
    doc = live.upload(make_epub(tmp_path / "b.epub", title="加選測試"))
    live.run(doc["id"], [2])
    assert [u["i"] for u in live.page(doc["id"])["units"]] == [2]
    r = live.run(doc["id"], [1, 2, 3])
    assert live.job(r["job"]["id"])["units"] == [1, 3]                       # 算過的第 2 章不再排
    assert [u["i"] for u in live.page(doc["id"])["units"]] == [1, 2, 3]
    ran = [x for x in live.ran() if x.startswith("加選測試|")]
    assert len(ran) == len(set(ran)) == 3
    assert live.run(doc["id"], [1, 2, 3])["job"] is None                     # 全算過：不用排，直接開
    # 只匯出處理好的章，其他章是原文
    doc2 = live.upload(make_epub(tmp_path / "c.epub", title="只做一章"))
    live.run(doc2["id"], [2])
    _, _, data = live.export(doc2["id"], format="epub")
    m = marked(data)
    assert not m["OEBPS/c1.xhtml"] and m["OEBPS/c2.xhtml"] and not m["OEBPS/c3.xhtml"]


def test_03_pasted_text_needs_title(live):
    body = CHAPTERS[0][1][1]
    st, e = live.call("POST", "/api/text", {"title": "  ", "text": body}, ok=False)
    assert e["code"] == "need_title" and "標題" in e["message"]
    st, e = live.call("POST", "/api/text", {"title": "潮汐", "text": " \n "}, ok=False)
    assert e["code"] == "empty_text"
    doc = live.call("POST", "/api/text", {"title": "潮汐的原因", "text": body})["doc"]
    assert doc["title"] == "潮汐的原因" and len(doc["units"]) == 1 and not doc["has_headings"]
    live.run(doc["id"])
    page = live.page(doc["id"])
    assert page["book"] == "潮汐的原因" and page["units"][0]["blocks"][0][2] == body
    # 同一段文字換標題是另一份；原樣再貼一次是同一份
    other = live.call("POST", "/api/text", {"title": "月球的引力", "text": body})["doc"]
    again = live.call("POST", "/api/text", {"title": "潮汐的原因", "text": body})
    assert other["id"] != doc["id"] and again["existed"] and again["doc"]["id"] == doc["id"]


def test_04_txt_markdown_docx(live, tmp_path):
    files = {"a.txt": text().encode(), "b.txt": text(False).encode("utf-16"), "big5.txt": text().encode("big5"),
             "c.md": markdown().encode(), "d.md": markdown(True).encode()}
    for n, data in files.items():
        (tmp_path / n).write_bytes(data)
    make_docx(tmp_path / "e.docx")
    for n in [*files, "e.docx"]:
        doc = live.upload(tmp_path / n)
        want = [""] if n == "b.txt" else [t for t, _ in CHAPTERS]
        assert [u["title"] for u in doc["units"] if u["title"] != "（開頭）"] == want, n
        assert doc["title"] == ("海水的節奏" if n[0] in "cde" else n[:-4]), n
        live.run(doc["id"])
        page = live.page(doc["id"])
        got = [b[2] for u in page["units"] for b in u["blocks"] if b[3] == "para"]
        assert got == [p for _, ps in CHAPTERS for p in ps], n
        r, _, data = live.export(doc["id"], format="html")
        assert r["name"].endswith(".標示.html") and b"rhl-data" in data
        assert live.call("POST", f"/api/docs/{doc['id']}/export", {"format": "epub"}, ok=False)[1]["code"] == "epub_needs_epub"


def test_05_many_versions_and_shelf(live, tmp_path):
    doc = live.upload(make_epub(tmp_path / "多版本.epub", title="書名：有/斜線"))
    live.run(doc["id"])
    r, h, data = live.export(doc["id"], format="epub", versions=list(PRESETS))
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        names = z.namelist()
        assert len(names) == len(PRESETS) == 7 and names[0] == "多版本 1 標準（片語）.epub"
        outs = {n: marked(z.read(n)) for n in names}
    kinds = {n: {k for v in m.values() for _, k in v} for n, m in outs.items()}
    assert kinds["多版本 4 只加粗.epub"] == {"b"} and kinds["多版本 5 只淡化.epub"] == {"f1", "f2"}
    before = set((live.dir / "shelf").rglob("*"))
    r = live.call("POST", f"/api/docs/{doc['id']}/export", {"format": "epub", "versions": ["standard", "bold"], "shelf": True})
    new = {p.relative_to(live.dir / "shelf").as_posix() for p in set((live.dir / "shelf").rglob("*")) - before}
    assert new == {"書名：有_斜線", "書名：有_斜線/多版本 1 標準（片語）.epub", "書名：有_斜線/多版本 4 只加粗.epub"}
    assert zipfile.is_zipfile(live.dir / "shelf" / "書名：有_斜線" / r["names"][0])


def test_06_results_side_by_side(live, tmp_path):
    doc = live.upload(make_epub(tmp_path / "並存.epub", title="並存"))
    a = live.run(doc["id"])["variant"]
    b = live.run(doc["id"], goal="想更了解漁村觀點")["variant"]
    c = live.run(doc["id"], **{"with": ["embed"]})["variant"]
    assert len({a, b, c}) == 3
    pa, pb, pc = (live.page(doc["id"], v) for v in (a, b, c))
    assert pb["goal"] == "想更了解漁村觀點" and not pa["goal"]
    P = lambda p, k: p["units"][0]["lv"]["phrase"]["p"][k]
    assert P(pa, "icr_sel") != P(pb, "icr_sel") and P(pa, "lookback") == P(pb, "lookback")   # 目標只影響標題相關度
    assert "embed" in [m["id"] for m in pc["methods"]] and "embed" not in [m["id"] for m in pa["methods"]]
    assert {v["id"] for v in pa["app"]["variants"]} == {a, b, c}
    assert live.run(doc["id"])["job"] is None and live.page(doc["id"])["app"]["variant"] == a    # 換回來不用重算
    assert live.page(doc["id"], b)["app"]["variant"] == b and live.page(doc["id"])["app"]["variant"] == b   # 記得上次開的
    # 改標題（查詢跟著變）→ 要重算；舊的結果還在
    live.call("POST", f"/api/docs/{doc['id']}", {"title": "新的標題"})
    d = live.run(doc["id"])
    assert d["job"] and d["variant"] not in (a, b, c) and live.page(doc["id"], a)["book"] == "並存"


def test_13_reopen_settings_and_delete(live, tmp_path):
    doc = live.upload(make_epub(tmp_path / "重開.epub", title="重開"))
    live.run(doc["id"])
    live.call("POST", f"/api/docs/{doc['id']}", {"settings": {"level": "sentence", "bold": 20, "size": 22}})
    live.export(doc["id"], format="epub")
    live.stop()
    live.start()
    s = live.page(doc["id"])["settings"]
    assert s["level"] == "sentence" and s["bold"] == 20 and "size" not in s
    root = live.data
    keys = [k for v in live.call("GET", f"/api/docs/{doc['id']}")["doc"]["variants"].values() for k in v["units"].values()]
    units = [root / "units" / k[:2] / f"{k}.json.gz" for k in keys]
    folder = root / "library" / doc["id"]
    assert all(u.exists() for u in units) and list((folder / "exports").glob("*.epub"))
    live.call("DELETE", f"/api/docs/{doc['id']}")
    assert not folder.exists() and not any(u.exists() for u in units)
    assert doc["id"] not in [d["id"] for d in live.state()["docs"]]
    assert live.call("GET", f"/api/docs/{doc['id']}", ok=False)[0] == 404
    assert live.raw("GET", f"/read/{doc['id']}")[0] == 404


def test_13_delete_keeps_results_shared_with_another_document(live, tmp_path):
    """同一本書的兩個檔（內容一樣、檔案不同）共用算好的結果：刪一個，另一個還能讀。"""
    a = live.upload(make_epub(tmp_path / "x.epub", title="共用"))
    b = live.upload(make_epub(tmp_path / "y.epub", title="共用", extra={"OEBPS/note.txt": "x"}))
    assert a["id"] != b["id"]
    live.run(a["id"])
    assert live.run(b["id"])["job"] is None
    live.call("DELETE", f"/api/docs/{a['id']}")
    assert len(live.page(b["id"])["units"]) == 3


def test_15_simplified_and_other_languages(live, tmp_path):
    hans = [("第一章　潮汐从哪里来", ["站在海边的人很早就发现，海水每天涨落两次。这是因为月球的引力拉住了海水。", "头发和发现不是同一个字。后面的皇后说：这里有干净的面条。"])]
    doc = live.upload(make_epub(tmp_path / "hans.epub", hans, title="海水的节奏", lang="zh-CN"))
    assert doc["lang"] == "zh-hans"
    live.run(doc["id"])
    page = live.page(doc["id"])
    assert page["units"][0]["blocks"][1][2] == hans[0][1][0]                  # 畫面上是簡體原文
    _, _, data = live.export(doc["id"], format="epub")
    assert "".join(c for c, _ in marked(data)["OEBPS/c1.xhtml"]) and "發" not in zipfile.ZipFile(io.BytesIO(data)).read("OEBPS/c1.xhtml").decode()
    from reading_highlight.mark.lang import SUPPORTED
    en = make_epub(tmp_path / "en.epub", EN_CHAPTERS, title="The Life of Bread", lang="en")
    if "en" in SUPPORTED:
        assert live.upload(en)["lang"] == "en"
    else:
        e = live.upload(en, ok=False)
        assert e["code"] == "language" and "還不支援" in e["message"]
    (tmp_path / "ja.txt").write_text("海の潮は月の引力によって生まれます。毎日二回、潮が満ちたり引いたりします。" * 3, "utf-8")
    assert live.upload(tmp_path / "ja.txt", ok=False)["code"] == "language"
    (tmp_path / "es.txt").write_text("El pan sube porque la levadura está viva y come el azúcar de la harina. " * 5, "utf-8")
    assert live.upload(tmp_path / "es.txt", ok=False)["code"] == "language"


def test_16_odd_structures(live, tmp_path):
    body = ["".join(f"<p>{p}</p>" for _, ps in CHAPTERS for p in ps)]
    doc = live.upload(make_epub(tmp_path / "沒標題.epub", title="沒標題", toc=False, bodies=body))
    assert len(doc["units"]) == 1 and not doc["has_headings"]
    live.run(doc["id"])
    one = live.upload(make_epub(tmp_path / "一章.epub", CHAPTERS[:1], title="一章"))
    live.run(one["id"])
    assert len(live.page(one["id"])["units"]) == 1
    # 詩：一行一段。標準設定每行都粗；短段合併後降下來，而且網頁和 epub 一致
    poem = [("潮", [f"第{i}行海浪推著沙" for i in range(40)])]
    p = live.upload(make_epub(tmp_path / "詩.epub", poem, title="詩"))
    live.run(p["id"])
    page = live.page(p["id"])
    lines = lambda S: len({b for b, x in zip(page["units"][0]["lv"]["phrase"]["b"], labels(page["units"][0]["lv"]["phrase"], S)) if x == 1})
    assert lines(DEFAULTS) == 40 and lines({**DEFAULTS, "merge": 10}) < 25
    _, _, data = live.export(p["id"], format="epub", versions=[{"settings": {"merge": 10}}])
    assert list(marked(data).values()) == expected(page, {**DEFAULTS, "merge": 10})
    # 一章很長（真的切組在 test_mark.py 和真模型測；這裡確認整條流程撐得住 20 萬字）
    long = [("長章", [CHAPTERS[0][1][1]] * 2600)]
    d = live.upload(make_epub(tmp_path / "長.epub", long, title="長"))
    live.run(d["id"])
    assert len(live.page(d["id"])["units"][0]["blocks"]) == 2601


def test_16_rare_characters_and_emoji(live):
    """罕用字、表情符號在 Python 算一個字、在瀏覽器算兩格：位置不能跑掉（瀏覽器端在 test_browser 驗）。"""
    body = "𠮷野家的𡃁仔🙂看著海水漲起來。月球的引力👨‍👩‍👧拉住海水，潮汐因此發生。"
    doc = live.call("POST", "/api/text", {"title": "罕用字", "text": body})["doc"]
    live.run(doc["id"])
    b = live.page(doc["id"])["units"][0]
    # 零寬字元在抽文字時拿掉，其他一字不差
    assert b["blocks"][0][2] == body.replace("\u200d", "")
