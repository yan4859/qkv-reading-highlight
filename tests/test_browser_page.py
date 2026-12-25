"""閱讀頁的細節、匯出的單一網頁、網頁和 Python 的標示算法逐項對照。找不到 Chrome 的電腦上會跳過。"""
from __future__ import annotations

import pytest
from books import CHAPTERS, make_epub, markdown
from browser import find_chrome
from test_browser_flow import live, on_page, open_browser  # noqa: F401 — 共用的準備工作

pytestmark = pytest.mark.skipif(not find_chrome(), reason="這台電腦沒有 Chrome 或 Chromium")


def test_reading_page_details(live, open_browser, tmp_path):
    """閱讀頁：設定會存、重開回到同一段、標示開關、點片語看分數、對比、罕用字位置、原始碼不會被執行。"""
    b = open_browser(height=500)
    body = "𠮷野家的𡃁仔🙂看著海水漲起來。\n\n" + "\n\n".join(p for _ in range(6) for _, ps in CHAPTERS for p in ps) + "\n\n<img src=x onerror=\"document.title='pwned'\"> 這一行是文字。"
    doc = live.call("POST", "/api/text", {"title": "細節<b>", "text": body})["doc"]["id"]
    live.run(doc)
    b.go(f"{live.url}/read/{doc}")
    b.until("!!window.RHL")
    assert b.js("document.title") == "細節<b>（標示）" and b.js("document.querySelectorAll('.reader img').length") == 0
    page = live.page(doc)
    L, full = page["units"][0]["lv"]["phrase"], "\n".join(x[2] for x in page["units"][0]["blocks"])
    want = [full[a:e] for a, e in zip(L["s"], L["e"])]
    assert b.js("[...document.querySelectorAll('.reader .u')].map(x => x.textContent)") == want         # 表情符號後面的位置沒有跑掉
    # 對比：淡 2 對底色、介面小字都至少 4.5:1（用畫面上實際的顏色算）
    low = b.js("""(() => { const lin = v => (v /= 255) <= .03928 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4, lum = c => .2126 * lin(c[0]) + .7152 * lin(c[1]) + .0722 * lin(c[2]);
        const rgb = s => { const m = s.match(/[\\d.]+/g).map(Number); return m.length > 3 && m[3] === 0 ? null : m; };
        const bg = e => { for (; e; e = e.parentElement) { const c = rgb(getComputedStyle(e).backgroundColor); if (c) return c; } return [255, 255, 255]; };
        return [...document.querySelectorAll('body *')].filter(e => e.getClientRects().length && [...e.childNodes].some(n => n.nodeType === 3 && n.data.trim()) && !e.disabled).map(e => {
          const a = lum(rgb(getComputedStyle(e).color)), z = lum(bg(e)), r = (Math.max(a, z) + .05) / (Math.min(a, z) + .05); return [r, e.className, e.textContent.slice(0, 20)]; }).filter(x => x[0] < 4.5).slice(0, 5); })()""")
    assert low == []
    b.click(".reader .u.b")
    b.until("!!document.querySelector('.pop')")
    assert "標題相關度" in b.text(".pop")
    b.cmd("Input.dispatchKeyEvent", type="keyDown", key="Escape")
    b.until("!document.querySelector('.pop')")
    b.cmd("Input.dispatchKeyEvent", type="keyDown", key="h")
    b.until("document.body.classList.contains('rhl-off')")
    assert on_page(b) == []
    b.cmd("Input.dispatchKeyEvent", type="keyDown", key="h")
    b.click(".seg[data-k=level] button", "句")
    b.slide("#s-fade", 5)
    live.until(lambda: live.call("GET", f"/api/docs/{doc}")["doc"]["settings"].get("fade") == 5)
    b.js("document.querySelector('#p-12').scrollIntoView({block: 'start', behavior: 'instant'})")
    b.js("new Promise(r => setTimeout(r, 700))")
    b.go("about:blank")
    b.go(f"{live.url}/read/{doc}")
    b.until("!!window.RHL && scrollY > 200")
    assert b.js("RHL.settings().level") == "sentence" and abs(b.js("document.querySelector('#p-12').getBoundingClientRect().top")) < 120


def test_exported_page_works_alone(live, open_browser, tmp_path):
    """匯出的單一網頁：不靠服務就能開（file://），設定和匯出時一樣，沒有任何外部連線。"""
    b = open_browser()
    (tmp_path / "潮.md").write_text(markdown(), "utf-8")
    doc = live.upload(tmp_path / "潮.md")["id"]
    live.run(doc)
    _, _, data = live.export(doc, format="html", versions=[{"settings": {"level": "sentence", "bold": 15}}])
    f = tmp_path / "out.html"
    f.write_bytes(data)
    b.go(f.as_uri())
    b.until("!!window.RHL")
    assert b.js("RHL.settings().level") == "sentence" and b.js("RHL.settings().bold") == 15
    assert "匯出 epub" not in b.text("#panel") and b.js("performance.getEntriesByType('resource').length") == 0
    b.click(".timer button", "開始讀")
    b.until("document.querySelector('.timer').innerText.includes('計時中')")
    b.click(".timer button", "取消")


def test_page_labels_match_python(live, open_browser, tmp_path):
    """標示級別：瀏覽器和 Python 各算一次，各種設定組合都要一樣。"""
    import itertools

    from reading_highlight.mark.labels import DEFAULTS, labels

    doc = live.upload(make_epub(tmp_path / "對照.epub", title="對照"))["id"]
    live.run(doc)
    page = live.page(doc)
    b = open_browser()
    b.go(f"{live.url}/read/{doc}")
    b.until("!!window.RHL")
    n = 0
    for method, level, bold, merge, cap in itertools.product(("attn", "icr_sel", "freq", "titlechar"), ("word", "phrase", "vphrase", "sentence"), (0, 10, 27), (0, 10), (0, 1)):
        S = {**DEFAULTS, "method": method, "level": level, "bold": bold, "merge": merge, "cap": cap, "fade": 5 + n % 20, "wIcr": (n * 5) % 101}
        got = b.js(f"RHL.setForTest({__import__('json').dumps(S)}), [0, 1, 2].map(i => RHL.labels(i))")
        assert got == [labels(u["lv"][level], S) for u in page["units"]], S
        n += 1
    assert n == 192
