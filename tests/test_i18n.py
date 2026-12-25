"""介面文字：兩種語言的鍵和參數完全相同、程式用到的鍵都有、沒有漏翻、沒有多餘的（工作單第 23 條）。"""
from __future__ import annotations

import json
import re

from server import ROOT

from reading_highlight import i18n

SRC = ROOT / "src" / "reading_highlight"
CJK = re.compile(r"[\u3400-\u9fff]")


def test_both_languages_complete():
    raw = json.loads((SRC / "i18n" / "strings.json").read_text("utf-8"))
    for k, v in raw.items():
        assert set(v) == {"zh-Hant", "en"} and all(isinstance(x, str) and x.strip() for x in v.values()), k
        names = [set(re.findall(r"\{(\w+)", v[x])) for x in ("zh-Hant", "en")]
        assert names[0] == names[1], (k, names)
        assert not CJK.search(v["en"]), f"{k} 的英文裡有中文"
        assert CJK.search(v["zh-Hant"]) or k in ("cli.model_line", "lang.code", "phase.none") or not re.search(r"[A-Za-z]{4,} [a-z]{3,}", v["zh-Hant"]), f"{k} 沒翻成中文"


def used_keys() -> set[str]:
    out = set()
    prefix = r"(?:app|page|cmp|err|cli|phase|export|unit|method|signal|level|preset|worker|ssh|lang|mac)"
    for p in SRC.rglob("*"):
        if p.suffix in (".py", ".js") and "trial" not in p.parts and "monitor" not in p.parts:
            s = p.read_text("utf-8")
            out |= set(re.findall(rf"[\"'`]({prefix}\.[\w-]+(?:\.\w+)?)[\"'`]", s))
            out |= {f"err.{c}" for c in re.findall(r"(?:RhlError|WorkerError|JobFailed|Unreachable|AlreadyRunning)\(\s*[\"'](\w+)[\"']", s)}
            out |= {f"err.{c}" for c in re.findall(r"code: \"(\w+)\"", s)} | {f"err.{c}" for c in re.findall(r"\"code\": \"(\w+)\"", s)}
    return out


def test_every_key_used_exists():
    files = {p.name for p in SRC.rglob("*")}
    missing = {k for k in used_keys() if k not in i18n.table() and k not in files and not k.endswith("_")}
    assert missing == set()


def test_fill_rules_same_in_python_and_js():
    import shutil
    import subprocess

    cases = [("{n} {n|chapter|chapters}", {"n": 1}), ("{n} {n|chapter|chapters}", {"n": 12345}), ("{a}{b}", {"a": "x"}), ("{p}%", {"p": 3.5})]
    assert [i18n.fill(*c) for c in cases] == ["1 chapter", "12,345 chapters", "x", "3.5%"]
    node = shutil.which("node")
    if node:
        js = ("globalThis.window={RHL_I18N:{ui:'en',t:{'zh-Hant':{},en:%s}}};globalThis.localStorage={getItem(){return null},setItem(){}};" % json.dumps({str(i): c[0] for i, c in enumerate(cases)})
              + (SRC / "i18n" / "i18n.js").read_text("utf-8") + ";console.log(JSON.stringify(%s.map((p,i)=>I18N.t(String(i),p))))" % json.dumps([c[1] for c in cases]))
        assert json.loads(subprocess.run([node, "-e", js], capture_output=True, text=True, check=True).stdout) == [i18n.fill(*c) for c in cases]


def test_language_choice():
    f = i18n.from_accept_language
    assert f("zh-TW,zh;q=0.9,en;q=0.8") == "zh-Hant" and f("en-GB,en;q=0.9") == "en" and f("fr-FR,fr;q=0.9,zh;q=0.3") == "zh-Hant"
    assert f("ja") == "en" and f("en;q=0.2,zh-CN;q=0.9") == "zh-Hant" and f("bad;q=x") == "en"
    e = i18n.RhlError("no_units", n=3)
    i18n.set_lang("en")
    assert "3" in str(e) and "Choose at least" in str(e)
    i18n.set_lang("zh-Hant")
    assert "請至少選一章" in str(e)                 # 同一個錯誤，顯示的當下才決定語言
    i18n.set_lang(None)


def test_errors_follow_request_language(tmp_path):
    from server import Live

    s = Live(tmp_path / "data")
    try:
        (tmp_path / "a.pdf").write_bytes(b"%PDF-1.4")
        for lang, word in (("en-US,en", "PDFs aren't supported"), ("zh-TW", "目前不支援 PDF")):
            st, _, out = s.raw("POST", "/api/docs?name=a.pdf", b"%PDF-1.4", {"Accept-Language": lang})
            assert word in json.loads(out)["error"]["message"]
    finally:
        s.stop()
