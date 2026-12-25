"""在測試裡開一個真的服務（另一個行程，和使用者用的一樣），用標準函式庫送請求。"""
from __future__ import annotations

import http.client
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import quote, urlsplit

ROOT = Path(__file__).resolve().parents[1]
FAKE = [sys.executable, str(ROOT / "tests" / "fake_worker.py")]


class Live:
    def __init__(self, data: Path, config: dict | None = None, env: dict | None = None, port: int = 0):
        self.data = data
        data.mkdir(exist_ok=True)
        self.config = {"local": {"worker": FAKE}, **(config or {})}
        (data / "config.json").write_text(json.dumps(self.config), "utf-8")
        self.env = {**os.environ, "RHL_DATA": str(data), "RHL_LANG": "zh-Hant", "PYTHONPATH": str(ROOT / "src"), **(env or {})}
        self.proc = None
        self.port = port
        self.start()

    def start(self, *args):
        self.log = open(self.data.parent / f"{self.data.name}.log", "ab")
        self.proc = subprocess.Popen([sys.executable, "-m", "reading_highlight.cli", "serve", "--port", str(self.port), *args],
                                     stdout=subprocess.PIPE, stderr=self.log, env=self.env, text=True)
        for line in self.proc.stdout:
            if line.startswith("READY "):
                self.url = line.split()[1]
                self.port = urlsplit(self.url).port
                return self
        raise RuntimeError("server did not start: " + Path(self.log.name).read_text("utf-8")[-2000:])

    def stop(self, sig=signal.SIGTERM):
        if self.proc and self.proc.poll() is None:
            self.proc.send_signal(sig)
            self.proc.wait(30)
        if self.proc:
            self.proc.stdout.close()
        self.log.close()

    # ------------------------------------------------ 請求

    def raw(self, method, path, body=None, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=60)
        c.request(method, path, body=body, headers=headers or {})
        r = c.getresponse()
        data = r.read()
        c.close()
        return r.status, dict(r.getheaders()), data

    def call(self, method, path, body=None, *, ok=True, headers=None):
        data = None if body is None else json.dumps(body).encode()
        st, _, out = self.raw(method, path, data, {"Content-Type": "application/json", **(headers or {})})
        d = json.loads(out)
        if ok:
            assert st < 300, (st, d)
            return d
        assert st >= 400, (st, d)
        return st, d["error"]

    def upload(self, path: Path, name: str | None = None, ok=True):
        st, _, out = self.raw("POST", "/api/docs?name=" + quote(name or path.name), path.read_bytes())
        d = json.loads(out)
        if ok:
            assert st in (200, 201), (st, d)
            return d["doc"]
        assert st >= 400, d
        return d["error"]

    def state(self):
        return self.call("GET", "/api/state")

    def run(self, doc_id, units=None, wait=True, **opts):
        r = self.call("POST", f"/api/docs/{doc_id}/run", {**({"units": units} if units else {}), **opts})
        if wait and r["job"]:
            self.wait(r["job"]["id"])
        return r

    def job(self, job_id):
        return next((j for j in self.state()["jobs"] if j["id"] == job_id), None)

    def wait(self, job_id, states=("done", "failed", "canceled"), timeout=40):
        end = time.time() + timeout
        while time.time() < end:
            j = self.job(job_id)
            if j and j["state"] in states:
                return j
            time.sleep(0.05)
        raise AssertionError(f"job {job_id} 沒有變成 {states}：{self.job(job_id)}")

    def until(self, fn, timeout=30):
        end = time.time() + timeout
        while time.time() < end:
            v = fn()
            if v:
                return v
            time.sleep(0.05)
        raise AssertionError("等不到")

    def page(self, doc_id, vid=""):
        st, _, out = self.raw("GET", f"/read/{doc_id}" + (f"/{vid}" if vid else ""))
        assert st == 200, out[-500:]
        blob = out.decode().split('id="rhl-data">', 1)[1].split("</script>", 1)[0]
        return json.loads(blob)

    def export(self, doc_id, **body):
        r = self.call("POST", f"/api/docs/{doc_id}/export", body)
        st, h, data = self.raw("GET", r["url"])
        assert st == 200
        return r, h, data
