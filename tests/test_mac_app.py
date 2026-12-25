"""Mac App（工作單第 25、26 條）。先跑 macos/build.sh --test；不是 Mac 或沒有建置測試版時會跳過。"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time

import pytest
from books import make_epub
from mac_app import APP, App, forget
from server import FAKE, ROOT, Live

pytestmark = pytest.mark.skipif(sys.platform != "darwin" or not APP.exists(), reason="要在 Mac 上先跑 macos/build.sh --test")


@pytest.fixture
def start(tmp_path):
    forget()
    apps = []

    def make(name="app", **env):
        a = App(tmp_path / name, env)
        apps.append(a)
        return a
    yield make
    for a in apps:
        if a.proc.poll() is None:
            a.proc.kill()
            a.proc.wait()
    forget()


@pytest.fixture
def rhl(tmp_path):
    """這台 Mac 上「裝好的」rhl：真的服務，運算用假的。"""
    data = tmp_path / "local-data"
    data.mkdir()
    (data / "config.json").write_text(json.dumps({"local": {"worker": FAKE}}))
    p = tmp_path / "rhl"
    p.write_text(f'#!/bin/bash\nexport RHL_DATA="{data}" RHL_CONFIG=/nonexistent PYTHONPATH="{ROOT}/src" RHL_FAKE_DELAY="${{RHL_FAKE_DELAY:-0.2}}"\nexec "{sys.executable}" -m reading_highlight.cli "$@"\n')
    p.chmod(0o755)
    return p, data


def procs(text: str) -> list[str]:
    out = subprocess.run(["ps", "-axwwo", "pid=,command="], capture_output=True, text=True).stdout
    return [x for x in out.splitlines() if text in x and " ps " not in x]


def serving(app_pid: int) -> list[str]:
    return procs(f"--parent {app_pid}")


def test_25_first_launch_remote_open_export_notify_restore(start, tmp_path):
    live = Live(tmp_path / "data", env={"RHL_FAKE_DELAY": "0.4"})
    try:
        a = start()
        assert a.status() == "unset"                                         # 第一次：先問要連哪裡
        a.tell(f"remote 127.0.0.1:{live.port}")
        assert a.ready() == live.url
        book = make_epub(tmp_path / "潮汐 + 筆記.epub", title="潮汐")
        a.open_files(book)                                                   # Finder「打開檔案的方式」／拖到圖示
        a.until(lambda: "潮汐 + 筆記.epub" in str(a.js("document.body.innerText")) and a.js("!!document.querySelector('#go')"))
        doc = live.state()["docs"][0]["id"]
        a.js("document.querySelector('#go').click()")
        note = a.until(lambda: next((x["value"] for x in a.lines() if x["kind"] == "notify"), None))
        assert note[0] == "潮汐" and len(note[1]) > 3                          # 做完有通知
        a.js(f"location.href = '/read/{doc}'")
        a.until(lambda: a.js("!!window.RHL") is True or a.js("!!window.RHL") == 1)
        a.js("document.querySelector('[data-fmt=epub]:not([data-many])').click()")
        saved = a.until(lambda: next((x["value"] for x in a.lines() if x["kind"] == "saved"), None))
        assert saved.endswith("潮汐 + 筆記.標示.epub") or saved.endswith("潮汐 + 筆記.highlighted.epub")
        assert open(saved, "rb").read(2) == b"PK"
        # 讀不了的檔：說原因
        (tmp_path / "a.pdf").write_bytes(b"%PDF-1.4")
        a.open_files(tmp_path / "a.pdf")
        a.until(lambda: "PDF" in str(a.ask("message", ("message",))))
        a.tell("size 900x640")
        time.sleep(0.5)
        size = a.ask(f"shot {tmp_path}/x.png", ("shot",))
        a.quit()
        # 重開：不用再選連線，視窗大小也記得
        b = start("again")
        assert b.ready() == live.url
        assert b.ask(f"shot {tmp_path}/y.png", ("shot",)) == size
        # 服務停了：畫面說清楚；回來後按重試
        live.stop()
        b.tell("retry")
        b.until(lambda: b.status().startswith("failed"))
        assert live.url in b.status()
        live.start()
        b.tell("retry")
        assert b.ready() == live.url
        b.quit()
        assert live.state()["storage"]["ok"]                                  # 別人的服務不會被 App 關掉
    finally:
        live.stop()


def test_25_26_local_mode_and_quit(start, rhl):
    cmd, data = rhl
    a = start()
    a.tell(f"local {cmd}")
    url = a.ready()
    assert url.startswith("http://127.0.0.1:") and len(serving(a.proc.pid)) == 1
    book = make_epub(data.parent / "本機.epub", title="本機")
    a.open_files(book)
    a.until(lambda: a.js("!!document.querySelector('#go') && !document.querySelector('#go').disabled"))
    a.js("document.querySelector('#go').click()")
    a.until(lambda: any(x["kind"] == "notify" for x in a.lines()))
    pid = a.proc.pid
    a.quit()
    assert not serving(pid) and not procs(f"{data}/work")                       # 服務跟著停、沒有孤兒


def test_26_crash_leaves_nothing_behind(start, rhl):
    cmd, data = rhl
    a = start(RHL_FAKE_DELAY="5")
    a.tell(f"local {cmd}")
    a.ready()
    a.open_files(make_epub(data.parent / "當.epub", title="當"))
    a.until(lambda: a.js("!!document.querySelector('#go') && !document.querySelector('#go').disabled"))
    a.js("document.querySelector('#go').click()")
    a.until(lambda: procs(f"{data}/work"))
    pid = a.proc.pid
    os.kill(pid, signal.SIGKILL)
    a.proc.wait()
    end = time.time() + 15
    while time.time() < end and (serving(pid) or procs(f"{data}/work")):
        time.sleep(0.2)
    assert not serving(pid) and not procs(f"{data}/work")
    b = start("again")                                                         # 再打開：接著做，連接埠沒被佔住
    b.ready()
    b.quit()


def test_26_opening_twice(start, rhl):
    cmd, _ = rhl
    a = start()
    a.tell(f"local {cmd}")
    a.ready()
    b = start("second")
    assert b.proc.wait(20) == 0                                                # 第二個自己結束
    assert a.proc.poll() is None and len(serving(a.proc.pid)) == 1
    a.quit()


def test_25_local_problems(start, tmp_path):
    a = start()
    bad = tmp_path / "broken"
    bad.write_text("#!/bin/bash\necho 'no module named torch' >&2\nexit 1\n")
    bad.chmod(0o755)
    a.tell(f"local {bad}")
    a.until(lambda: a.status().startswith("failed"))
    assert "no module named torch" in a.status()
    a.tell("remote not a url")
    a.until(lambda: a.status().startswith("failed"))
    a.quit()
