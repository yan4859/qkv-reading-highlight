"""操作鏈：運算端出狀況（工作單第 17 條）：ssh 後端連不上、斷線、重開後接回、取消。"""
from __future__ import annotations

import os
import stat

import pytest
from books import CHAPTERS, make_epub
from server import Live


FAKE_SSH = r'''#!/bin/bash
# 假的 ssh／scp：「別台電腦」是 $FAKE_REMOTE 這個資料夾。$FAKE_REMOTE/.down 存在時連不上。
[ -e "$FAKE_REMOTE/.down" ] && { echo "ssh: connect to host: Operation timed out" >&2; exit 255; }
name=$(basename "$0"); args=()
while [ $# -gt 0 ]; do case "$1" in -o) shift 2;; -q) shift;; *) args+=("$1"); shift;; esac; done
export HOME="$FAKE_REMOTE"; cd "$FAKE_REMOTE"
if [ "$name" = ssh ]; then echo "${args[1]}" >> "$FAKE_REMOTE/.commands"; exec bash -c "${args[1]}"; fi
src="${args[0]#box:}"; dst="${args[1]#box:}"; exec cp "$src" "$dst"
'''


@pytest.fixture
def remote(tmp_path):
    """ssh 後端：假的別台電腦，跑的是同一支假 worker。"""
    from server import ROOT

    bins, home = tmp_path / "bin", tmp_path / "remote"
    bins.mkdir()
    (home / "repo" / ".venv" / "bin").mkdir(parents=True)
    for n in ("ssh", "scp"):
        (bins / n).write_text(FAKE_SSH)
        (bins / n).chmod(0o755)
    py = home / "repo" / ".venv" / "bin" / "python"
    # 「-c …code_hash()」照跑；「-m reading_highlight.cli mark-worker 資料夾」換成假 worker
    py.write_text(f'#!/bin/bash\nexport PYTHONPATH="{ROOT}/src"\nif [ "$1" = -c ]; then exec "{os.sys.executable}" "$@"; fi\nexec "{os.sys.executable}" "{ROOT}/tests/fake_worker.py" "$4"\n')
    py.chmod(py.stat().st_mode | stat.S_IEXEC)
    s = Live(tmp_path / "data", {"backend": "ssh", "ssh": {"host": "box", "repo": "repo", "jobs": "jobs"}},
             {"PATH": f"{bins}:{os.environ['PATH']}", "FAKE_REMOTE": str(home), "RHL_FAKE_DELAY": "0.8", "RHL_FAKE_LOG": str(tmp_path / "ran.txt")})
    s.home = home
    s.ran = lambda: (tmp_path / "ran.txt").read_text("utf-8").splitlines()
    yield s
    s.stop()


def test_17_ssh_backend(remote, tmp_path):
    s = remote
    doc = s.upload(make_epub(tmp_path / "a.epub", title="遠端"))
    # 連不上：清楚的錯誤，重試可以
    (s.home / ".down").touch()
    j = s.job(s.run(doc["id"])["job"]["id"])
    assert j["state"] == "failed" and j["error"]["code"] == "unreachable" and j["error"]["params"]["host"] == "box"
    (s.home / ".down").unlink()
    r = s.call("POST", f"/api/jobs/{j['id']}/retry", {})["job"]
    # 跑到一半斷線：顯示正在重連，那邊照跑，連回來接著收
    s.until(lambda: (x := s.job(r["id"]))["done"] and x)
    (s.home / ".down").touch()
    s.until(lambda: (s.job(r["id"])["progress"] or {}).get("phase") == "reconnecting")
    (s.home / ".down").unlink()
    assert s.wait(r["id"])["state"] == "done"
    assert len(s.page(doc["id"])["units"]) == 3 and len(s.ran()) == 3


def test_17_ssh_restart_attaches_and_cancel_stops(remote, tmp_path):
    import signal

    s = remote
    doc = s.upload(make_epub(tmp_path / "b.epub", [(f"第{i}章", CHAPTERS[0][1]) for i in "一二三四五"], title="接回"))
    job = s.run(doc["id"], wait=False)["job"]["id"]
    s.until(lambda: s.ran() if (tmp_path / "ran.txt").exists() else None)
    s.stop(signal.SIGKILL)                                     # 這邊當掉，別台電腦上的還在跑
    s.start()
    assert s.wait(job)["state"] == "done" and len(s.page(doc["id"])["units"]) == 5
    d2 = s.upload(make_epub(tmp_path / "c.epub", title="取消遠端"))
    j2 = s.run(d2["id"], wait=False)["job"]["id"]
    s.until(lambda: any(x.startswith("取消遠端") for x in s.ran()))
    s.call("POST", f"/api/jobs/{j2}/cancel", {})
    assert s.wait(j2)["state"] == "canceled"
    n = len(s.ran())
    __import__("time").sleep(1.8)
    assert len(s.ran()) == n                                   # 那邊真的停了
