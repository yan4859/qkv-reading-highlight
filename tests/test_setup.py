"""第一次使用（工作單第 24 條）：沒有設定檔、沒有模型 → 看清楚要下載多少 → 按了才下載 → 可以開始。下載用假的，不連網路。"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time

import pytest
from books import make_epub
from browser import Browser, find_chrome
from server import ROOT

from reading_highlight.model import catalog

FAKE_DOWNLOAD = r'''
import os, sys, time
from pathlib import Path
sys.path.insert(0, os.environ["RHL_SRC"])
from reading_highlight.model import catalog
if Path(os.environ["RHL_DATA"], "fail").exists():
    print("ConnectionError: no route to host"); sys.exit(1)
for what in sys.argv[1:]:
    if what.startswith("stanza:"):
        lang = what.split(":")[1]; d = catalog.stanza_dir(lang)
        for p in catalog.STANZA[lang]["processors"].split(","):
            (d / lang / p).mkdir(parents=True, exist_ok=True); (d / lang / p / "x.pt").write_bytes(b"0")
        (d / "resources.json").write_text("{}")
    else:
        hub = catalog.hub_dir(); s = hub / ("models--" + what.replace("/", "--")) / "snapshots" / "r"; s.mkdir(parents=True, exist_ok=True)
        (hub / "blobs").mkdir(exist_ok=True)
        with open(hub / "blobs" / "big.incomplete", "wb") as f:
            for _ in range(10):
                f.write(b"0" * 200_000_00); f.flush(); time.sleep(0.12)
        for n in ("config.json", "tokenizer.json", "model.safetensors"): (s / n).write_text("{}")
        os.truncate(hub / "blobs" / "big.incomplete", 0)
'''


@pytest.fixture
def fresh(tmp_path):
    """全新的使用者：自己的家目錄，什麼都沒有。服務照常啟動，只有下載程式換成假的。"""
    (tmp_path / "dl.py").write_text(FAKE_DOWNLOAD)
    boot = f"import sys; sys.path.insert(0, {str(ROOT / 'src')!r}); from reading_highlight.serve import setup; setup.Setup.command = [sys.executable, {str(tmp_path / 'dl.py')!r}]; " \
           "from reading_highlight.serve.http import main; main(0)"
    env = {k: v for k, v in os.environ.items() if not k.startswith(("RHL_", "HF_", "XDG_"))}
    env.update(HOME=str(tmp_path / "home"), RHL_SRC=str(ROOT / "src"), RHL_DATA=str(tmp_path / "data"), RHL_LANG="zh-Hant")
    (tmp_path / "home").mkdir()
    (tmp_path / "data").mkdir()
    p = subprocess.Popen([sys.executable, "-c", boot], env=env, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    url = next(line.split()[1] for line in p.stdout if line.startswith("READY"))
    yield url, tmp_path
    p.terminate()
    p.wait(20)


@pytest.mark.skipif(not find_chrome(), reason="這台電腦沒有 Chrome 或 Chromium")
def test_24_first_run(fresh):
    url, d = fresh
    b = Browser()
    try:
        b.go(url + "/")
        b.until("document.querySelector('#alerts').innerText.includes('先選一個模型')")
        # 還沒有模型也可以先加書，只是不能開始
        b.files("#file", make_epub(d / "a.epub"))
        b.until("!!document.querySelector('#go')")
        assert b.js("document.querySelector('#go').disabled")
        assert not (d / "home" / ".cache").exists()                       # 還沒按之前什麼都沒下載
        b.click(".banner a.btn")
        b.until("document.querySelectorAll('.models li').length === 3")
        first = b.text(".models")
        assert "會下載 6.4 GB" in first and "會下載 1.7 GB" in first and "只能非商業使用" in first and "Apache-2.0" in first
        assert not (d / "home" / ".cache").exists()
        # 下載失敗：說得清楚，可以再按一次
        (d / "data" / "fail").touch()
        b.click("[data-model='Qwen/Qwen3-0.6B']")
        b.until("document.querySelector('#setup').innerText.includes('下載沒有完成')")
        (d / "data" / "fail").unlink()
        b.click("[data-model='Qwen/Qwen3-0.6B']")
        b.until("!!document.querySelector('#setup .bar i') && parseFloat(document.querySelector('#setup .bar i').style.width) > 3")
        b.until("document.querySelector('#setup').innerText.includes('模型準備好了')", timeout=30)
        assert json.loads((d / "data" / "config.json").read_text())["model"] == "Qwen/Qwen3-0.6B"
        b.go(url + "/")
        b.click(".docs .acts a.btn")
        b.until("!!document.querySelector('#go') && !document.querySelector('#go').disabled")
        # 英文的斷詞模型另外下載：沒有時說清楚，下載後可以用
        from books import EN_CHAPTERS
        b.go(url + "/")
        b.files("#file", make_epub(d / "en.epub", EN_CHAPTERS, title="Bread", lang="en"))
        b.until("document.querySelector('#body').innerText.includes('英文（實驗）') && !document.querySelector('#go').disabled")
        b.click("#go")
        b.until("document.querySelector('#notes').innerText.includes('英文斷詞模型')")
        b.go("about:blank")
        b.go(url + "/#/setup")
        b.click("#get-en")
        b.until("!document.querySelector('#get-en') && document.querySelector('#setup').innerText.includes('已下載')")
        assert "放上書櫃" not in b.text() and b.errors == []
    finally:
        b.close()


def test_24_cancel_download(fresh):
    import http.client

    url, d = fresh

    def call(body=None):
        c = http.client.HTTPConnection(url.split("//")[1])
        c.request("POST" if body is not None else "GET", "/api/setup", body=json.dumps(body) if body is not None else None)
        r = c.getresponse()
        return r.status, json.loads(r.read())
    st, s = call({"model": "Qwen/Qwen3-0.6B"})
    assert st == 200 and s["task"]["state"] == "running" and s["task"]["total"] == 1503300328 + catalog.STANZA["zh-hant"]["bytes"]
    assert call({"model": "Qwen/Qwen2.5-3B-Instruct"})[1]["error"]["code"] == "download_busy"
    assert call({"cancel": True})[1]["task"] is None
    time.sleep(0.3)
    assert not call()[1]["ready"]
    assert call({"model": "evil/model"})[1]["error"]["code"] == "model_missing"


def test_installed_needs_every_file(tmp_path, monkeypatch):
    monkeypatch.setenv("HF_HUB_CACHE", str(tmp_path))
    s = tmp_path / "models--Qwen--Qwen2.5-3B-Instruct" / "snapshots" / "r"
    s.mkdir(parents=True)
    (s / "config.json").write_text("{}")
    (s / "tokenizer.json").write_text("{}")
    (s / "model.safetensors.index.json").write_text(json.dumps({"weight_map": {"a": "model-1.safetensors", "b": "model-2.safetensors"}}))
    (s / "model-1.safetensors").write_text("x")
    assert not catalog.installed("Qwen/Qwen2.5-3B-Instruct")               # 只下載到一半不算
    (s / "model-2.safetensors").write_text("x")
    assert catalog.installed("Qwen/Qwen2.5-3B-Instruct")


def test_heads_are_bundled_for_every_listed_model(tmp_path, monkeypatch):
    from reading_highlight.mark.worker import load_heads

    monkeypatch.setenv("RHL_DATA", str(tmp_path))
    for m in catalog.MODELS:
        heads, where = load_heads(m["id"])
        assert heads and len(heads) == 16 and "heads" in where


def test_downloaded_model_can_be_loaded(tmp_path, monkeypatch):
    """rhl download 抓的是固定版本，快取裡沒有 main 的紀錄：載入時也要找得到（用隨機的迷你模型，不連網路）。"""
    from tokenizers import Tokenizer, models
    from transformers import PreTrainedTokenizerFast, Qwen2Config, Qwen2ForCausalLM

    from reading_highlight.model.forward import load_model

    m = catalog.find("Qwen/Qwen2.5-1.5B-Instruct")
    monkeypatch.setenv("HF_HUB_CACHE", str(tmp_path))
    snaps = tmp_path / "models--Qwen--Qwen2.5-1.5B-Instruct" / "snapshots"
    for rev, hidden in (("0" * 40, 16), (m["revision"], 8)):             # 有別的版本時，用固定的那一版
        Qwen2ForCausalLM(Qwen2Config(vocab_size=8, hidden_size=hidden, intermediate_size=8, num_hidden_layers=1, num_attention_heads=2,
                                     num_key_value_heads=1)).save_pretrained(snaps / rev)
        PreTrainedTokenizerFast(tokenizer_object=Tokenizer(models.WordLevel({"a": 0}, "a"))).save_pretrained(snaps / rev)
    assert catalog.installed(m["id"]) and catalog.local_path(m["id"]).name == m["revision"]
    tok, model = load_model(m["id"], "cpu", local_only=True)
    assert model.config.hidden_size == 8 and tok("a")["input_ids"] == [0]
    with pytest.raises(OSError):
        load_model("Qwen/Qwen3-0.6B", "cpu", local_only=True)             # 真的沒下載：直接說，不偷偷下載


def test_embed_download_includes_weights():
    """bge-m3 官方只放 pytorch_model.bin 和 sentencepiece 檔，下載清單要包含。"""
    from fnmatch import fnmatch

    for f in ("pytorch_model.bin", "sentencepiece.bpe.model", "tokenizer.json", "1_Pooling/config.json", "modules.json"):
        assert any(fnmatch(f, p) for p in catalog.EMBED_FILES), f
