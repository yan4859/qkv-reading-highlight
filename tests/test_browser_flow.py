"""在真的瀏覽器裡走操作鏈（工作單有 ★ 的：1、2、3、5、7、8、23）。找不到 Chrome 的電腦上會跳過。"""
from __future__ import annotations

import io
import re
import zipfile

import pytest
from books import CHAPTERS, make_epub
from browser import Browser, find_chrome
from server import Live
from test_chain_basic import marked

pytestmark = pytest.mark.skipif(not find_chrome(), reason="這台電腦沒有 Chrome 或 Chromium")
CJK = re.compile(r"[\u3400-\u9fff]")


@pytest.fixture(scope="module")
def live(tmp_path_factory):
    d = tmp_path_factory.mktemp("web")
    (d / "shelf").mkdir()
    s = Live(d / "data", {"shelf": {"target": str(d / "shelf")}}, {"RHL_FAKE_DELAY": "0.3"})
    s.dir = d
    yield s
    s.stop()


@pytest.fixture
def open_browser():
    opened = []

    def make(**kw):
        b = Browser(**kw)
        opened.append(b)
        return b
    yield make
    errors = [e for b in opened for e in b.errors]
    for b in opened:
        b.close()
    assert errors == []                       # 整條鏈走完，頁面上沒有任何程式錯誤


def on_page(b) -> list[list[str]]:
    """畫面上真的看到的標示：每一段的 [字, 級別]，照算出來的樣式（不是照 class 名稱）。"""
    return b.js("""[...document.querySelectorAll('.reader .u')].flatMap(s => { const c = getComputedStyle(s), base = getComputedStyle(document.querySelector('.reader'));
        const k = +c.fontWeight >= 600 ? 'b' : c.color === base.color ? '' : getComputedStyle(document.documentElement).getPropertyValue('--f1').trim() === hex(c.color) ? 'f1' : 'f2';
        function hex(x) { return '#' + x.match(/\\d+/g).slice(0, 3).map(v => (+v).toString(16).padStart(2, '0')).join(''); }
        return k ? [...s.textContent].filter(x => x.trim()).map(x => [x, k]) : []; })""")


def whole_flow(live, b, book, lang_words, name):
    b.go(live.url + "/")
    b.until("!!document.querySelector('#file')")
    b.files("#file", book)
    b.until("location.hash.startsWith('#/doc/')")                                # 加入後直接到選章節
    b.until("document.querySelectorAll('.units input:checked').length === 3")
    b.click("#go", lang_words["start"])
    b.until("!!document.querySelector('#status .bar')")
    b.until("!!document.querySelector('#status a[href^=\"/read/\"]') && !document.querySelector('#status .bar')")
    b.click("#status a.btn", lang_words["read"])
    b.until("!!window.RHL && document.querySelectorAll('.reader .u.b').length > 0")
    if b.mobile:
        b.click("#tgl-panel")
    b.slide("#s-bold", 20)
    b.slide("#s-merge", 10)
    b.click(".seg[data-k=level] button", lang_words["word"])
    b.until("RHL.settings().level === 'word' && RHL.settings().bold === 20")
    pages = []
    for i in range(3):
        b.js("scrollTo(0, 0)")
        pages.append([tuple(x) for x in on_page(b)])
        if i < 2:
            if b.mobile and b.js("document.querySelector('#panel').classList.contains('open')"):
                b.click("#tgl-panel")
            b.click("#next")
    if b.mobile:
        b.click("#tgl-panel")
    b.click("[data-fmt=epub]:not([data-many]):not([data-to])", lang_words["epub"])
    f = b.downloaded(name)
    got = list(marked(f.read_bytes()).values())
    assert got == pages and all(pages)                                           # 眼睛看到的＝epub 裡的


def test_01_23_whole_flow_zh(live, open_browser, tmp_path):
    b = open_browser()
    whole_flow(live, b, make_epub(tmp_path / "海水的節奏.epub"), {"start": "開始處理", "read": "閱讀", "word": "詞", "epub": "匯出 epub"}, ".標示.epub")
    b.until("document.querySelector('#export-msg').innerText.includes('做好了')")


def test_23_whole_flow_english_ui(live, open_browser, tmp_path):
    b = open_browser(lang="en-US")
    whole_flow(live, b, make_epub(tmp_path / "Tides.epub", [("One", CHAPTERS[0][1]), ("Two", CHAPTERS[1][1]), ("Three", CHAPTERS[2][1])], title="Tides"),
               {"start": "Start processing", "read": "Read", "word": "word", "epub": "Export EPUB"}, ".highlighted.epub")
    # 除了書的內容和「繁體中文」這個語言名稱，英文介面不能有中文
    chrome = b.js("[...document.querySelectorAll('.side, .panel, .nav, .timer, .mark-toggle, .toggle')].map(e => e.innerText + [...e.querySelectorAll('[title],[aria-label]')].map(x => (x.title || '') + (x.getAttribute('aria-label') || '')).join(' ')).join('\\n')")
    assert not CJK.search(chrome.replace("繁體中文", "")), chrome
    for path in ("/", "/#/setup"):
        b.go("about:blank")
        b.go(live.url + path)
        b.until("document.querySelector('#body').innerText.length > 40")
        assert not CJK.search(b.text().replace("繁體中文", "").replace("海水的節奏", "")), b.text()
    # 切換語言：同一頁馬上變，已開的文件、設定、錯誤訊息都跟著變，重新整理也記得
    b.go(live.url + "/")
    b.files("#file", *[_write(tmp_path / "a.pdf", b"%PDF-1.4")])
    b.until("document.querySelector('#notes').innerText.includes('PDFs aren')")
    b.click("#lang")
    b.until("document.querySelector('#notes').innerText.includes('目前不支援 PDF')")
    assert "閱讀重點標示" in b.text("header") and b.js("document.documentElement.lang") == "zh-Hant"
    b.click(".docs .acts a.main", "閱讀")
    b.until("!!window.RHL")
    assert "目錄" in b.js("document.querySelector('#tgl-side').textContent") and "加粗" in b.text("#panel")
    b.click(".seg[data-k=lang] button", "English")
    b.until("document.querySelector('#panel').innerText.includes('Reading speed')")
    b.go(b.js("location.href"))
    b.until("!!window.RHL")
    assert "Reading speed" in b.text("#panel")


def _write(p, data):
    p.write_bytes(data)
    return p


def test_07_whole_flow_on_a_phone(live, open_browser, tmp_path):
    b = open_browser(width=375, height=812, mobile=True)
    whole_flow(live, b, make_epub(tmp_path / "手機.epub", title="手機上讀"), {"start": "開始處理", "read": "閱讀", "word": "詞", "epub": "匯出 epub"}, "手機.標示.epub")
    for path in ("/", "/#/setup", b.js("location.pathname")):
        b.go(live.url + path)
        b.until("document.body.innerText.length > 60")
        assert b.js("document.documentElement.scrollWidth <= innerWidth"), path          # 沒有左右捲動
    b.go(live.url + "/")
    b.until("document.querySelectorAll('.docs li').length > 0")
    small = b.js("[...document.querySelectorAll('button, a.btn')].filter(e => e.getClientRects().length && e.getBoundingClientRect().height < 40).map(e => e.innerText)")
    assert small == []


def test_02_03_05_08_mixed(live, open_browser, tmp_path):
    b = open_browser()
    # 3：貼文字，沒給標題會要求
    b.go(live.url + "/")
    b.click("#paste")
    b.type("#p-text", CHAPTERS[2][1][0])
    b.click("#p-ok")
    b.until("document.querySelector('#p-err').innerText.includes('標題')")
    b.type("#p-title", "海灣為什麼潮差不同")
    b.click("#p-ok")
    b.until("location.hash.startsWith('#/doc/')")
    b.until("document.querySelector('#body').innerText.includes('沒有認到任何標題')")
    b.click("#go")
    b.click("#status a.btn", "閱讀")
    b.until("!!window.RHL")
    assert CHAPTERS[2][1][0] in b.text(".reader")
    assert "原檔是 epub 才能匯出 epub" in b.text("#panel")
    # 2：只選一章；讀的時候目錄列出還沒處理的章，點了回去加選
    book = make_epub(tmp_path / "加選.epub", title="加選")
    b.go(live.url + "/")
    b.files("#file", book)
    b.until("document.querySelectorAll('.units input').length === 3")
    b.click("#none")
    b.until("document.querySelector('#go').disabled")
    b.click(".units label", "第二章")
    b.click("#go")
    b.click("#status a.btn", "閱讀")
    b.until("!!window.RHL")
    assert b.js("document.querySelectorAll('#toc a.todo').length") == 2
    b.click("#toc a.todo", "第一章")
    b.until("document.querySelectorAll('.units input:checked').length === 2")
    # 8：按開始後關掉分頁，再開看得到進度，跑完能讀
    b.click("#go")
    b.until("!!document.querySelector('#status .bar')")
    doc = b.js("location.hash.split('/').pop()")
    b.close_tab()
    b.new_tab()
    b.go(live.url + "/")
    b.until("!!document.querySelector('.docs .bar') || document.querySelector('.docs').innerText.includes('全部處理好了')")
    live.until(lambda: len(live.page(doc)["units"]) == 3)
    b.until("[...document.querySelectorAll('.docs li')].find(x => x.innerText.includes('加選')).innerText.includes('全部處理好了')")
    # 5：多個版本、放上書櫃
    b.go(f"{live.url}/read/{doc}")
    b.click("details.more summary")
    b.click(".checks label", "只加粗")
    b.click("[data-many]:not([data-to])")
    with zipfile.ZipFile(io.BytesIO(b.downloaded(".zip").read_bytes())) as z:
        assert z.namelist() == ["加選 1 標準（片語）.epub", "加選 4 只加粗.epub"]
    b.click("[data-many][data-to=shelf]")
    b.until("document.querySelector('#export-msg').innerText.includes('已放上書櫃（2 個檔）')")
    assert len(list((live.dir / "shelf" / "加選").iterdir())) == 2
    # 刪除要確認；取消就沒事
    b.go(live.url + "/")
    b.click(f"[data-del='{doc}']")
    b.click("dialog [data-close]")
    assert any(d["id"] == doc for d in live.state()["docs"])
    b.click(f"[data-del='{doc}']")
    b.click("#d-ok")
    b.until("![...document.querySelectorAll('.docs .t')].some(x => x.innerText === '加選')")
    assert not any(d["id"] == doc for d in live.state()["docs"])
