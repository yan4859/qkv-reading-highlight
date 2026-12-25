"""操作鏈：命令列與 API（工作單第 20、21 條），以及策略的登記介面。"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading

import pytest
from books import make_epub, text
from server import FAKE, ROOT, Live
from test_chain_basic import marked


@pytest.fixture(scope="module")
def live(tmp_path_factory):
    s = Live(tmp_path_factory.mktemp("api") / "data")
    yield s
    s.stop()


def rhl(data, *args, ok=True, lang="zh-Hant", stdin=""):
    env = {**os.environ, "RHL_DATA": str(data), "RHL_LANG": lang, "PYTHONPATH": str(ROOT / "src")}
    p = subprocess.run([sys.executable, "-m", "reading_highlight.cli", *map(str, args)], env=env, capture_output=True, text=True, input=stdin, timeout=60)
    assert (p.returncode == 0) == ok, p.stdout + p.stderr
    return p.stdout + p.stderr


def page_of(html: str) -> dict:
    return json.loads(html.split('id="rhl-data">', 1)[1].split("</script>", 1)[0])


def test_20_cli_matches_web(live, tmp_path):
    book = make_epub(tmp_path / "海水的節奏.epub")
    out = rhl(live.data, "mark", book, "--list")
    assert "認到 3 章" in out and "第二章" in out and not (tmp_path / "海水的節奏.標示.html").exists()
    out = rhl(live.data, "mark", book, stdin="n\n", ok=False)
    assert "沒有開始" in out
    out = rhl(live.data, "mark", book, stdin="\n")                                  # 按 Enter 就開始
    page = page_of((tmp_path / "海水的節奏.標示.html").read_text("utf-8"))
    doc = live.upload(book)
    live.run(doc["id"])
    web = live.page(doc["id"])
    assert [u["lv"] for u in page["units"]] == [u["lv"] for u in web["units"]] and page["methods"] == web["methods"]
    assert "rhl epub" in page["cmd"] and "cmd" in web and web["cmd"] is None
    # epub：設定和網頁相同，檔案內容也相同；第二次用快取、不問
    flags = ["--level", "sentence", "--bold", 20, "--merge", 10, "--w-icr", 70]
    out = rhl(live.data, "epub", book, *flags, "--out", tmp_path / "cli.epub")
    assert "直接沿用" in out
    _, _, data = live.export(doc["id"], format="epub", versions=[{"settings": {"level": "sentence", "bold": 20, "merge": 10, "wIcr": 70}}])
    assert marked((tmp_path / "cli.epub").read_bytes()) == marked(data)
    rhl(live.data, "epub", book, "--chapters", "2", "--with", "embed", "--method", "embed", "-y")
    m = marked((tmp_path / "海水的節奏.標示.epub").read_bytes())
    assert m["OEBPS/c2.xhtml"] and not m["OEBPS/c1.xhtml"]
    (tmp_path / "筆記.txt").write_text(text(False), "utf-8")
    out = rhl(live.data, "mark", tmp_path / "筆記.txt", "--title", "潮汐筆記", "--goal", "漁村", "-y")
    assert "沒認到任何標題" in out
    p = page_of((tmp_path / "筆記.標示.html").read_text("utf-8"))
    assert p["book"] == "潮汐筆記" and p["goal"] == "漁村"


def test_20_cli_errors_and_english(live, tmp_path):
    book = make_epub(tmp_path / "b.epub")
    for args, zh, en in ((["mark", tmp_path / "no.epub"], "找不到檔案", "File not found"), (["mark", book, "--chapters", "9"], "沒有第 9 章", "no chapter 9"),
                         (["mark", book, "--chapters", "x"], "請求的內容不對", "Invalid request"), (["epub", book, "--bold", "99", "-y"], "要是 0 到 30", "from 0 to 30"),
                         (["epub", book, "--method", "nope", "-y"], "沒有「nope」", "“nope”")):
        assert zh in rhl(live.data, *args, ok=False)
        assert en in rhl(live.data, *args, ok=False, lang="en")
    out = rhl(live.data, "mark", book, "-y", lang="en")
    assert "found 3 chapters" in out and "Web page:" in out and (tmp_path / "b.highlighted.html").exists()
    assert not any("\u4e00" <= c <= "\u9fff" for c in rhl(live.data, "epub", "--help", lang="en"))
    assert "Traceback" not in rhl(live.data, "mark", ROOT, ok=False)


def test_20_shelf_folder(live, tmp_path):
    shelf = tmp_path / "書櫃"
    shelf.mkdir()
    (shelf / "別人的書.epub").write_text("x")
    data = tmp_path / "data"
    data.mkdir()
    (data / "config.json").write_text(json.dumps({"local": {"worker": FAKE}, "shelf": {"target": str(shelf), "name": "{stem}（重點標示）.epub"}}))
    out = rhl(data, "epub", make_epub(tmp_path / "書.epub"), "-y", "--shelf")
    assert "已放進書櫃" in out and {p.name for p in shelf.iterdir()} == {"別人的書.epub", "書（重點標示）.epub"}
    assert (shelf / "別人的書.epub").read_text() == "x"


def test_21_mark(live):
    body = "# 潮汐的原因\n\n月球的引力拉住海水🙂，所以有漲潮。\n太陽也有引力，只是比較遠。"
    r = live.call("POST", "/v1/mark", {"title": "海水的節奏", "text": body})
    assert not r["cached"] and r["segments"] and all(body[s["start"]:s["end"]] == s["text"] for s in r["segments"])
    s = r["segments"][0]
    assert set(s) == {"start", "end", "text", "level", "score", "scores"} and set(s["scores"]) == {"icr_sel", "lookback", "freq", "titlechar"}
    assert {x["level"] for x in r["segments"]} >= {"bold", "none"} and not any("潮汐的原因" in x["text"] for x in r["segments"])
    again = live.call("POST", "/v1/mark", {"title": "海水的節奏", "text": body, "offsets": "utf16", "html": True, "settings": {"level": "sentence"}})
    u16 = body.encode("utf-16-le")
    assert again["cached"] and all(u16[2 * s["start"]:2 * s["end"]].decode("utf-16-le") == s["text"] for s in again["segments"])
    assert len(again["segments"]) == 2 and "rhl-data" in again["html"]
    assert live.state()["docs"] == [] or all(d["title"] != "海水的節奏" or d["format"] == "epub" for d in live.state()["docs"])   # API 不會塞進書庫


def test_21_answer(live):
    q, think, ans = "為什麼會有漲潮？", "使用者想知道原因。\n要先講月球，再講太陽。", "漲潮主要是月球引力造成的。\n太陽的影響比較小，但方向一致時會加強。"
    r = live.call("POST", "/v1/answer", {"question": q, "reasoning": think, "answer": ans})
    assert not r["approximate"] and r["segments"] and all(ans[s["start"]:s["end"]] == s["text"] for s in r["segments"])
    assert not any("使用者" in s["text"] for s in r["segments"])
    n = sum(s["scores"]["freq"] is not None for s in r["segments"])               # 百分位只在回答裡排：最高的那個一定是第一名
    assert max(s["scores"]["freq"] or 0 for s in r["segments"]) >= round((n - 1) / n, 3)
    r2 = live.call("POST", "/v1/answer", {"question": q, "answer": ans, "html": True})
    assert r2["approximate"] and "使用者想知道" not in r2["html"]
    r3 = live.call("POST", "/v1/answer", {"question": q, "reasoning": think, "answer": ans, "html": True})
    assert r3["cached"] and "使用者想知道" not in r3["html"]
    long_q = live.call("POST", "/v1/answer", {"question": "為什麼" * 2000, "answer": "是的，月球。"})
    assert long_q["segments"]


def test_21_models_and_bad_input(live):
    m = live.call("GET", "/v1/models")["models"]
    assert {x["id"] for x in m} >= {"Qwen/Qwen2.5-3B-Instruct", "Qwen/Qwen3-0.6B"} and sum(x["current"] for x in m) == 1
    for path, body, code in (("/v1/mark", {"text": "字"}, "missing_field"), ("/v1/mark", {"title": "題", "text": 5}, "missing_field"), ("/v1/mark", {"title": "題", "text": ""}, "missing_field"),
                             ("/v1/answer", {"question": "問"}, "missing_field"), ("/v1/mark", {"title": "題", "text": "海" * 200_001}, "text_too_long"),
                             ("/v1/mark", {"title": "題", "text": "海水", "settings": {"bold": 99}}, "out_of_range"), ("/v1/mark", {"title": "題", "text": "海水", "settings": []}, None),
                             ("/v1/mark", {"title": "題", "text": "海水", "settings": 3}, "missing_field"), ("/v1/mark", {"title": "題", "text": "海水", "model": "x/y"}, "model_missing")):
        if code is None:
            live.call("POST", path, body)                # 空的清單等於沒給
            continue
        st, e = live.call("POST", path, body, ok=False)
        assert e["code"] == code and 400 <= st < 500, (path, e)
    got = []
    ts = [threading.Thread(target=lambda i=i: got.append(live.call("POST", "/v1/mark", {"title": "同時", "text": f"第{i}段海水漲落。"}))) for i in range(5)]
    [t.start() for t in ts], [t.join() for t in ts]
    assert len(got) == 5 and all(r["segments"] for r in got)
