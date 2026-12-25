"""盲比：同一段文字兩種標法，選哪邊好讀；票存在瀏覽器、回報單只有票數；回報能被統計腳本讀懂。"""
from __future__ import annotations

import importlib.util
import re
from urllib.parse import parse_qs, urlparse

import pytest
from books import CHAPTERS, make_epub
from browser import find_chrome
from server import ROOT
from test_browser_flow import live, open_browser  # noqa: F401 — 共用的準備工作

spec = importlib.util.spec_from_file_location("tally_reports", ROOT / "scripts" / "tally_reports.py")
T = importlib.util.module_from_spec(spec)
spec.loader.exec_module(T)

needs_chrome = pytest.mark.skipif(not find_chrome(), reason="這台電腦沒有 Chrome 或 Chromium")
SIDES = """[...document.querySelectorAll('.cmp-two section')].map(s => [[...s.querySelectorAll('p')].map(p => p.textContent).join('\\n'),
    [...s.querySelectorAll('.u.b')].map(x => x.textContent).join('|')])"""


@needs_chrome
@pytest.mark.parametrize("mobile", [False, True])
def test_blind_compare(live, open_browser, tmp_path, mobile):  # noqa: F811
    doc = live.upload(make_epub(tmp_path / "盲比.epub", title="盲比用的書"))["id"]
    live.run(doc)
    b = open_browser(**({"width": 375, "height": 760, "mobile": True} if mobile else {}))
    b.go(f"{live.url}/read/{doc}")
    b.until("!!window.RHL")
    before = b.js("[RHL.settings(), RHL.labels(0)]")
    pairs = b.js("RHL.compare.pairs.map(p => [p.kind, p.a, p.b])")
    assert ["method", "attn", "freq"] in pairs and ["level", "phrase", "sentence"] in pairs and not any("titlechar" in p for p in pairs)
    if mobile:
        b.click("#tgl-panel")
    b.click("#compare")
    want, flips = {}, set()
    for n in range(12):
        b.until("document.querySelectorAll('.cmp-two section').length === 2")
        (ta, ma), (tb, mb) = b.js(SIDES)
        assert ta == tb and ta and ma != mb                              # 同一段字、標得不一樣
        assert not re.search("注意力|詞頻|標題相關度|向量片語", b.text("dialog.cmp"))     # 沒說哪邊是哪種
        p, flip = b.js("[RHL.compare.current().p, RHL.compare.current().flip]")
        flips.add(flip)
        k = ("x", "same", "y")[n % 3]
        b.click(f"dialog [data-v={k}]")
        v = want.setdefault(f"{p['kind']}:{p['a']}:{p['b']}", [0, 0, 0])
        v[1 if k == "same" else 0 if (k == "x") != flip else 2] += 1     # 左右對調過也要記對
        assert b.js("RHL.compare.votes()") == want
    b.click("dialog [data-c=result]", "看結果")
    href = b.js("document.querySelector('#cmp-send').href")
    q = parse_qs(urlparse(href).query)
    assert href.startswith("https://github.com/yan4859/qkv-reading-highlight/issues/new?") and q["template"] == ["method.yml"]
    body = q["results"][0]
    assert body == b.text(".cmp-report").strip()
    assert "盲比用的書" not in href and not any(p[:8] in body for _, ps in CHAPTERS for p in ps)     # 沒有書名、沒有內文
    (g,) = T.tally([{"author": {"login": "a"}, "body": "### Results · 結果\n\n" + body}]).values()
    assert {":".join(k): v for k, v in g["pairs"].items()} == want
    assert b.js("performance.getEntriesByType('resource').filter(r => !r.name.startsWith(location.origin)).length") == 0
    b.click("dialog [data-c=close]")
    assert b.js("[RHL.settings(), RHL.labels(0)]") == before             # 讀者自己的設定沒有被動到
    b.go(f"{live.url}/read/{doc}")
    b.until("!!window.RHL")
    assert b.js("RHL.compare.votes()") == want                            # 重開還在


@needs_chrome
def test_compare_works_with_marks_off_and_english_ui(live, open_browser, tmp_path):  # noqa: F811
    doc = live.upload(make_epub(tmp_path / "off.epub", title="off"))["id"]
    live.run(doc)
    b = open_browser(lang="en-US")
    b.go(f"{live.url}/read/{doc}")
    b.until("!!window.RHL")
    b.click("#mark-toggle")
    b.click("#compare", "Blind test")
    b.until("!!document.querySelector('.cmp .u.b, .cmp .u.f2')")
    assert b.js("[...document.querySelectorAll('.cmp .u.b')].every(x => +getComputedStyle(x).fontWeight >= 600)")
    assert "Which one reads better?" in b.text("dialog.cmp")


def test_tally_counts_each_person_once():
    head = "rhl-compare v1 | lang=zh-hant | model=m\n"
    new, old = head + "method attn vs freq: 5 / 1 / 2\nlevel phrase vs sentence: 1 / 0 / 0", head + "method attn vs freq: 1 / 0 / 0"
    got = T.tally([{"author": {"login": "a"}, "body": new}, {"author": {"login": "a"}, "body": old},
                   {"author": {"login": "b"}, "body": old.replace("\n", "\r\n")}, {"author": {"login": "c"}, "body": "沒照格式"}])
    g = got[("zh-hant", "m")]
    assert g["people"] == 2 and g["pairs"][("method", "attn", "freq")] == [6, 1, 2] and g["pairs"][("level", "phrase", "sentence")] == [1, 0, 0]
