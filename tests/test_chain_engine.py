"""操作鏈：運算端出狀況（工作單第 17 條）：顯存不夠、當掉、磁碟滿、資料碟沒接。"""
from __future__ import annotations

import pytest
from books import CHAPTERS, make_epub
from server import Live


def test_17_engine_troubles(tmp_path):
    once = tmp_path / "once"
    once.mkdir()
    s = Live(tmp_path / "data", env={"RHL_FAKE_ONCE": str(once)})
    try:
        for mark, code in (("【顯存不夠】", "gpu_memory"), ("【當掉】", "worker_died"), ("【磁碟滿】", "disk_full")):
            ch = [CHAPTERS[0], ("壞掉的一章", [CHAPTERS[1][1][0] + mark]), CHAPTERS[2]]
            doc = s.upload(make_epub(tmp_path / f"{code}.epub", ch, title=code))
            job = s.run(doc["id"])["job"]["id"]
            j = s.job(job)
            assert j["state"] == "failed" and j["error"]["code"] == code, j
            assert len(s.page(doc["id"])["units"]) == 1                                # 出事前算好的留著
            assert s.call("POST", f"/api/docs/{doc['id']}/export", {"format": "epub"})["url"]
            r = s.call("POST", f"/api/jobs/{job}/retry", {})["job"]
            assert r["units"] == [2, 3] and s.wait(r["id"])["state"] == "done"         # 重試只跑剩下的
            assert len(s.page(doc["id"])["units"]) == 3
        assert all(j["state"] == "done" for j in s.state()["jobs"])                    # 失敗的那筆被重試取代
    finally:
        s.stop()


def test_17_worker_cannot_start(tmp_path):
    s = Live(tmp_path / "data", {"local": {"worker": ["/no/such/program"]}})
    try:
        doc = s.upload(make_epub(tmp_path / "a.epub"))
        j = s.job(s.run(doc["id"])["job"]["id"])
        assert j["state"] == "failed" and j["error"]["code"] == "engine_missing"
    finally:
        s.stop()


def test_17_data_drive_unplugged(tmp_path):
    """資料碟沒接：網頁打得開、說得清楚；接回來自動恢復，排隊中的工作接著做。"""
    s = Live(tmp_path / "data", env={"RHL_FAKE_DELAY": "0.5"})
    away = tmp_path / "away"
    try:
        doc = s.upload(make_epub(tmp_path / "a.epub"))
        s.run(doc["id"])
        (tmp_path / "data").rename(away)
        st = s.state()
        assert not st["storage"]["ok"] and st["docs"] == [] and s.raw("GET", "/")[0] == 200
        assert s.upload(make_epub(tmp_path / "b.epub", title="b"), ok=False)["code"] == "storage_missing"
        assert s.call("GET", f"/api/docs/{doc['id']}", ok=False)[1]["code"] == "storage_missing"
        assert not (tmp_path / "data").exists()                                        # 不會在空的掛載點生出資料夾
        away.rename(tmp_path / "data")
        assert s.until(lambda: s.state()["storage"]["ok"]) and len(s.page(doc["id"])["units"]) == 3
        b = s.upload(make_epub(tmp_path / "b.epub", title="b"))
        s.run(b["id"])
        assert len(s.page(b["id"])["units"]) == 3
    finally:
        s.stop()


def test_17_disk_full(tmp_path, monkeypatch):
    import shutil
    from collections import namedtuple

    from reading_highlight.i18n import RhlError
    from reading_highlight.serve.library import Library

    monkeypatch.setenv("RHL_DATA", str(tmp_path))
    lib = Library()
    tmp = lib.incoming()
    tmp.write_bytes(make_epub(tmp_path / "a.epub").read_bytes())
    monkeypatch.setattr(shutil, "disk_usage", lambda p: namedtuple("U", "total used free")(100, 99, 1))
    with pytest.raises(RhlError) as e:
        lib.add_file(tmp, "a.epub")
    assert e.value.code == "disk_full" and lib.all() == [] and not tmp.exists()


def test_17_waiting_for_the_graphics_card(tmp_path):
    """顯示卡在忙（前面包的排程工具還沒放行）：說明在等什麼；等的時候可以取消；放行後照常跑完。"""
    gate, runner = tmp_path / "gate", tmp_path / "runner.sh"
    runner.write_text(f'#!/bin/bash\n[ "$1" = "標示 潮" ] || echo "$1" >> "{tmp_path}/labels"\nshift\nwhile [ ! -e "{gate}" ]; do sleep 0.1; done\n"$@" & c=$!; trap "kill $c" TERM; wait $c\n')
    runner.chmod(0o755)
    s = Live(tmp_path / "data", {"local": {"worker": __import__("server").FAKE, "runner": [str(runner), "{label}"]}})
    try:
        a, b = (s.upload(make_epub(tmp_path / f"{n}.epub", title=n)) for n in "甲乙")
        ja, jb = (s.run(d["id"], wait=False)["job"]["id"] for d in (a, b))
        s.until(lambda: (s.job(ja)["progress"] or {}).get("phase") == "waiting")
        s.call("POST", f"/api/jobs/{ja}/cancel", {})
        assert s.wait(ja)["state"] == "canceled"
        gate.touch()
        assert s.wait(jb)["state"] == "done"
        assert "甲" in (tmp_path / "labels").read_text("utf-8")
    finally:
        s.stop()
