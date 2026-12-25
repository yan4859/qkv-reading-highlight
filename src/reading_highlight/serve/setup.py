"""第一次使用：選模型 → 看清楚要下載多少 → 按了才下載。

下載在另一個行程跑（rhl download …），關掉網頁不影響；進度看下載資料夾長大多少。
"""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
from pathlib import Path

from ..i18n import RhlError
from ..model import catalog


def _size(d: Path) -> int:
    """資料夾裡的實際大小（快取裡的捷徑不重複算）。"""
    total = 0
    for root, _, files in os.walk(d):
        for f in files:
            p = os.path.join(root, f)
            try:
                if not os.path.islink(p):
                    total += os.path.getsize(p)
            except OSError:
                pass
    return total


class Setup:
    command = [sys.executable, "-m", "reading_highlight.cli", "download"]      # 測試會換成假的

    def __init__(self, app):
        self.app = app
        self.lock = threading.Lock()
        self.task: dict | None = None
        self.proc: subprocess.Popen | None = None

    def need(self, model: str, lang: str = "zh-hant") -> list[dict]:
        """用這個模型、這種語言還缺什麼：[{"what", "bytes"}]。"""
        out = []
        if not catalog.installed(model):
            m = catalog.find(model)
            out.append({"what": model, "bytes": m["bytes"] if m else 0})
        key = "en" if lang == "en" else "zh-hant"
        if not catalog.stanza_installed(key):
            out.append({"what": f"stanza:{key}", "bytes": catalog.STANZA[key]["bytes"]})
        return out

    def status(self) -> dict:
        cfg = self.app.config()
        if cfg["backend"] == "ssh":
            return {"ready": bool(cfg["ssh"]["host"]), "backend": "ssh", "host": cfg["ssh"]["host"], "need": []}
        if cfg["local"].get("worker"):                      # 自己接的運算程式（測試用），不需要模型
            return {"ready": True, "backend": "local", "need": []}
        need = self.need(cfg["model"])
        return {"ready": not need, "backend": "local", "need": need, "task": self.progress()}

    def models(self) -> list[dict]:
        from ..model.device import GB, ram_total

        cfg = self.app.config()
        ram = ram_total() / GB
        return [{**{k: m[k] for k in ("id", "bytes", "memory_gb", "license", "commercial", "hit", "faded")},
                 "installed": catalog.installed(m["id"]), "current": m["id"] == cfg["model"],
                 "need": sum(n["bytes"] for n in self.need(m["id"])),
                 "fits": m["memory_gb"] * 1.6 <= ram} for m in catalog.MODELS]

    def progress(self) -> dict | None:
        with self.lock:
            if not self.task:
                return None
            task = self.task
            if self.proc is not None:
                code = self.proc.poll()
                if code is None:
                    done = max(0, sum(_size(d) for d in task["_dirs"]) - task["_start"])
                    task["done"] = min(done, task["total"])
                else:
                    self.proc = None
                    if code == 0:
                        task.update(state="done", done=task["total"])
                    else:
                        tail = task["_log"].read_text("utf-8", "replace").strip().splitlines()[-1:] or [""]
                        task.update(state="failed", error={"code": "download", "params": {"detail": tail[0][:300]}})
            return {k: v for k, v in task.items() if not k.startswith("_")}

    def check_doc(self, lang: str) -> None:
        """這種語言的斷詞模型有沒有（英文的要另外下載；在別台電腦跑時由那邊檢查）。"""
        cfg = self.app.config()
        if lang == "en" and cfg["backend"] == "local" and not cfg["local"].get("worker") and not catalog.stanza_installed("en"):
            raise RhlError("english_missing", 409, mb=round(catalog.STANZA["en"]["bytes"] / 1e6))

    def install(self, model: str, lang: str = "zh-hant") -> dict:
        """設成使用中的模型，缺的東西開始下載。"""
        if not catalog.find(model):
            raise RhlError("model_missing", model=str(model)[:80])
        from .. import paths

        with self.lock:
            if self.proc is not None and self.proc.poll() is None:
                raise RhlError("download_busy", 409)
        need = self.need(model) + ([n for n in self.need(model, "en") if n["what"] == "stanza:en"] if lang == "en" else [])
        paths.save_config({"model": model})
        if not need:
            self.app.lib.touch()
            return self.status()
        hub = catalog.hub_dir()
        hub.mkdir(parents=True, exist_ok=True)
        import shutil

        total = sum(n["bytes"] for n in need)
        if min(shutil.disk_usage(hub).free, shutil.disk_usage(self.app.lib.require()).free) < total * 1.1:
            raise RhlError("disk_full_download", 507, gb=round(total * 1.1 / 1e9, 1))
        dirs = [hub / ("models--" + n["what"].replace("/", "--")) if ":" not in n["what"]
                else catalog.stanza_dir(n["what"].split(":")[1]) for n in need]
        dirs.append(hub / "blobs")                 # 新版的快取把大檔集中放這裡，模型資料夾裡只有捷徑
        log = self.app.lib.root / "download.log"
        with open(log, "wb") as f:
            proc = subprocess.Popen([*self.command, *(n["what"] for n in need)],
                                    stdin=subprocess.DEVNULL, stdout=f, stderr=subprocess.STDOUT)
        with self.lock:
            self.proc = proc
            self.task = {"state": "running", "model": model, "total": total, "done": 0, "started": time.time(),
                         "_dirs": dirs, "_start": sum(_size(d) for d in dirs), "_log": log}
        self.app.lib.touch()
        return self.status()

    def cancel(self) -> None:
        with self.lock:
            if self.proc is not None and self.proc.poll() is None:
                self.proc.terminate()
                try:
                    self.proc.wait(10)
                except subprocess.TimeoutExpired:
                    self.proc.kill()
            self.proc = None
            self.task = None
        self.app.lib.touch()


def download(items: list[str]) -> int:
    """rhl download：真的下載。模型從 Hugging Face（固定版本），斷詞模型用 Stanza 官方的下載程式。"""
    for what in items:
        if what.startswith("stanza:"):
            import stanza

            lang = what.split(":", 1)[1]
            d = catalog.stanza_dir(lang)
            d.mkdir(parents=True, exist_ok=True)
            stanza.download(lang, model_dir=str(d), processors=catalog.STANZA[lang]["processors"], verbose=False)
        else:
            from huggingface_hub import snapshot_download

            m = catalog.find(what)
            snapshot_download(what, revision=m["revision"] if m else None, allow_patterns=catalog.EMBED_FILES if what == catalog.EMBED_MODEL else catalog.FILES)
        print(f"✓ {what}", flush=True)
    return 0
