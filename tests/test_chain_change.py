"""操作鏈：中途變化（工作單第 8～12 條）。"""
from __future__ import annotations

import os
import signal
import socket
import subprocess
import threading
import time

import pytest
from books import CHAPTERS, make_epub
from server import Live


@pytest.fixture
def slow(tmp_path):
    s = Live(tmp_path / "data", env={"RHL_FAKE_DELAY": "0.6", "RHL_FAKE_LOG": str(tmp_path / "ran.txt")})
    s.ran = lambda: (tmp_path / "ran.txt").read_text("utf-8").splitlines()
    yield s
    s.stop()


def workers(data) -> list[int]:
    out = subprocess.run(["ps", "-axwwo", "pid=,command="], capture_output=True, text=True).stdout
    return [int(x.split()[0]) for x in out.splitlines() if "fake_worker.py" in x and str(data) in x]


def running(s, job_id, done=0):
    return s.until(lambda: (j := s.job(job_id)) and j["state"] == "running" and len(j["done"]) >= done and j)


def test_08_progress_survives_closed_page(slow, tmp_path):
    """關掉網頁＝沒有人在問進度；工作照跑，再問看得到進度，算好的章可以先讀。"""
    doc = slow.upload(make_epub(tmp_path / "a.epub"))
    job = slow.run(doc["id"], wait=False)["job"]["id"]
    j = running(slow, job, done=1)
    assert j["progress"]["total"] == 3 and j["progress"]["phase"] == "model"
    assert 1 <= len(slow.page(doc["id"])["units"]) < 3
    slow.wait(job)
    assert len(slow.page(doc["id"])["units"]) == 3


def test_09_cancel_queued_and_running(slow, tmp_path):
    docs = [slow.upload(make_epub(tmp_path / f"{n}.epub", title=n)) for n in ("甲", "乙", "丙")]
    a, b, c = (slow.run(d["id"], wait=False)["job"]["id"] for d in docs)
    running(slow, a, done=1)
    assert slow.job(b)["state"] == slow.job(c)["state"] == "queued"           # 一次只跑一份
    slow.call("POST", f"/api/jobs/{b}/cancel", {})
    slow.call("POST", f"/api/jobs/{a}/cancel", {})
    assert slow.wait(a)["state"] == "canceled" and slow.wait(b)["state"] == "canceled"
    assert slow.wait(c)["state"] == "done" and len(slow.page(docs[2]["id"])["units"]) == 3
    assert not workers(slow.data)                                             # 取消的真的停了
    assert 1 <= len(slow.page(docs[0]["id"])["units"]) < 3                    # 取消前算好的章留著
    assert slow.raw("GET", f"/read/{docs[1]['id']}")[0] == 409                # 沒開始就取消：沒有結果
    r = slow.call("POST", f"/api/jobs/{a}/retry", {})["job"]                  # 取消的可以重試，只跑剩下的
    assert slow.wait(r["id"])["state"] == "done"
    ran = [x for x in slow.ran() if x.startswith("甲|")]
    assert len(set(ran)) == 3 and len(ran) <= 4


@pytest.mark.parametrize("sig", [signal.SIGTERM, signal.SIGKILL])
def test_10_restart_in_the_middle(slow, tmp_path, sig):
    a, b = (slow.upload(make_epub(tmp_path / f"{n}.epub", title=n)) for n in ("先", "後"))
    ja, jb = (slow.run(d["id"], wait=False)["job"]["id"] for d in (a, b))
    running(slow, ja, done=1)
    slow.stop(sig)
    end = time.time() + 5
    while workers(slow.data) and time.time() < end:
        time.sleep(0.1)
    assert not workers(slow.data)                                              # 強制關閉也不留孤兒行程
    slow.start()
    assert slow.wait(ja)["state"] == "done" and slow.wait(jb)["state"] == "done"
    assert len(slow.page(a["id"])["units"]) == len(slow.page(b["id"])["units"]) == 3
    ran = [x for x in slow.ran() if x.startswith("先|")]
    assert len(set(ran)) == 3 and len(ran) <= 4                                # 最多重算被打斷的那一章
    assert len([j for j in slow.state()["jobs"]]) == 2


def test_10_finished_but_not_collected(slow, tmp_path):
    """強制關閉時剛好有一章算好、還沒存進書庫：重開後直接收下，不重算。"""
    d = slow.upload(make_epub(tmp_path / "收.epub", title="收"))
    job = slow.run(d["id"], wait=False)["job"]["id"]
    running(slow, job)
    work = slow.data / "work" / job
    slow.until(lambda: (work / "pid").exists())
    os.kill(slow.proc.pid, signal.SIGSTOP)                                     # 服務卡住，運算程式繼續跑完全部
    slow.until(lambda: (work / "state.json").exists())
    slow.stop(signal.SIGKILL)
    slow.start()
    assert slow.wait(job)["state"] == "done" and len(slow.page(d["id"])["units"]) == 3
    ran = [x for x in slow.ran() if x.startswith("收|")]
    assert len(ran) == len(set(ran)) == 3


def test_11_two_tabs(slow, tmp_path):
    p = make_epub(tmp_path / "兩邊.epub")
    got = []
    ts = [threading.Thread(target=lambda: got.append(slow.upload(p))) for _ in range(4)]
    [t.start() for t in ts], [t.join() for t in ts]
    assert len({d["id"] for d in got}) == 1 and len(slow.state()["docs"]) == 1
    doc = got[0]["id"]
    res = []
    ts = [threading.Thread(target=lambda u=u: res.append(slow.run(doc, u, wait=False))) for u in ([1, 2], [1, 2], [2, 3], [1, 2, 3])]
    [t.start() for t in ts], [t.join() for t in ts]
    slow.until(lambda: all(j["state"] == "done" for j in slow.state()["jobs"]))
    ran = slow.ran()
    assert len(ran) == len(set(ran)) == 3                                       # 同時按好幾次，每章只算一次
    # 一邊刪掉、另一邊還在操作：清楚的錯誤，不會當掉
    slow.call("DELETE", f"/api/docs/{doc}")
    for m, path, body in (("POST", f"/api/docs/{doc}/run", {}), ("POST", f"/api/docs/{doc}/export", {}), ("POST", f"/api/docs/{doc}", {"settings": {}}),
                          ("DELETE", f"/api/docs/{doc}", None)):
        assert slow.call(m, path, body, ok=False) [1]["code"] == "no_doc"


def test_11_delete_while_running(slow, tmp_path):
    doc = slow.upload(make_epub(tmp_path / "刪.epub"))
    job = slow.run(doc["id"], wait=False)["job"]["id"]
    running(slow, job, done=1)
    slow.call("DELETE", f"/api/docs/{doc['id']}")
    assert not workers(slow.data) and not slow.state()["jobs"] and not slow.state()["docs"]
    assert not list((slow.data / "library").iterdir()) and not list((slow.data / "units").rglob("*.gz"))


def test_11_long_poll_wakes_up(slow, tmp_path):
    st = slow.state()
    t0 = time.time()
    threading.Timer(0.4, lambda: slow.upload(make_epub(tmp_path / "w.epub"))).start()
    new = slow.call("GET", f"/api/state?rev={st['rev']}&boot={st['boot']}&wait=10")
    assert new["rev"] != st["rev"] and len(new["docs"]) == 1 and 0.3 < time.time() - t0 < 5


def test_12_interrupted_and_repeated_uploads(slow, tmp_path):
    p = make_epub(tmp_path / "書.epub")
    data = p.read_bytes()
    c = socket.create_connection(("127.0.0.1", slow.port))
    c.sendall(f"POST /api/docs?name=x.epub HTTP/1.1\r\nHost: localhost\r\nContent-Length: {len(data)}\r\n\r\n".encode() + data[: len(data) // 2])
    time.sleep(0.2)
    c.close()                                                                    # 傳到一半斷線
    slow.until(lambda: not list((slow.data / "incoming").glob("*")))
    assert not slow.state()["docs"]
    a, again = slow.upload(p), slow.upload(p, "改了檔名.epub")
    assert a["id"] == again["id"] and len(slow.state()["docs"]) == 1             # 重複上傳同一本
    other = slow.upload(make_epub(tmp_path / "另一本.epub", CHAPTERS[:2]), "書.epub")   # 同名、內容不同
    assert other["id"] != a["id"] and len(slow.state()["docs"]) == 2
    assert {d["name"] for d in slow.state()["docs"]} == {"書.epub"}


def test_26_one_server_per_library(slow):
    """重複打開不會開兩個服務；第一個關掉後連接埠放開。"""
    p = subprocess.run([os.sys.executable, "-m", "reading_highlight.cli", "serve", "--port", "0"], env=slow.env, capture_output=True, text=True, timeout=20)
    assert p.returncode == 1 and slow.url in p.stderr
    slow.stop()
    slow.start()                                                                 # 同一個連接埠馬上可以再用
    assert slow.state()["storage"]["ok"]


def test_26_server_follows_its_parent(tmp_path):
    """App 當掉（來不及關服務）：服務自己發現並結束，跑到一半的運算也一起停。"""
    parent = subprocess.Popen(["sleep", "60"])
    s = Live(tmp_path / "data", env={"RHL_FAKE_DELAY": "5"})
    s.stop()
    s.start("--parent", str(parent.pid))
    doc = s.upload(make_epub(tmp_path / "p.epub"))
    s.run(doc["id"], wait=False)
    s.until(lambda: workers(s.data))
    parent.kill()
    parent.wait()
    s.proc.wait(20)
    time.sleep(1.5)
    assert not workers(s.data)
    with socket.socket() as k:
        k.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        k.bind(("127.0.0.1", s.port))
    s.stop()
