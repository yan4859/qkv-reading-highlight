"""操作真的 Mac App（測試版，macos/build.sh --test）：用指令檔告訴它做什麼，從記錄檔看結果。"""
from __future__ import annotations

import json
import os
import subprocess
import time
from pathlib import Path

from server import ROOT

APP = ROOT / "macos" / "build" / "Reading Highlight.app"
DOMAIN = "io.github.reading-highlight.test"


def forget():
    """回到第一次開啟的狀態（只動測試版自己的設定）。"""
    subprocess.run(["defaults", "delete", DOMAIN], capture_output=True)


class App:
    def __init__(self, folder: Path, env: dict | None = None, via_open: list | None = None):
        folder.mkdir(exist_ok=True)
        self.dir = folder
        self.script, self.log = folder / "script.txt", folder / "log.txt"
        self.script.write_text("")
        self.log.unlink(missing_ok=True)
        (folder / "saved").mkdir(exist_ok=True)
        clean = {k: v for k, v in os.environ.items() if not k.startswith("RHL_")}
        self.env = {**clean, "RHL_APP_SCRIPT": str(self.script), "RHL_APP_LOG": str(self.log), "RHL_APP_SAVE_DIR": str(folder / "saved"), "RHL_APP_NO_PROMPT": "1", **(env or {})}
        self.proc = subprocess.Popen([str(APP / "Contents/MacOS/ReadingHighlight"), "-ApplePersistenceIgnoreState", "YES"], env=self.env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.seen = 0

    def lines(self) -> list[dict]:
        return [json.loads(x) for x in self.log.read_text("utf-8").splitlines()] if self.log.exists() else []

    def ask(self, cmd: str, kinds: tuple, timeout: float = 15):
        n = len(self.lines())
        with open(self.script, "a") as f:
            f.write(cmd.replace("\n", " ") + "\n")
        end = time.time() + timeout
        while time.time() < end:
            for x in self.lines()[n:]:
                if x["kind"] in kinds:
                    return x["value"]
            time.sleep(0.03)
        raise AssertionError(f"App 沒有回應：{cmd}")

    def tell(self, cmd: str):
        with open(self.script, "a") as f:
            f.write(cmd + "\n")

    def status(self) -> str:
        return self.ask("status", ("status",))

    def js(self, code: str):
        return self.ask("js " + code, ("js", "js-error"))

    def until(self, fn, timeout: float = 25):
        end = time.time() + timeout
        while time.time() < end:
            v = fn()
            if v:
                return v
            time.sleep(0.1)
        raise AssertionError(f"等不到；狀態 {self.status()}；畫面 {str(self.js('document.body.innerText'))[:300]}")

    def ready(self) -> str:
        self.until(lambda: self.status().startswith("ready"))
        self.until(lambda: self.js("!!window.I18N || typeof I18N !== 'undefined'") is not None and "http" in str(self.js("location.href")) and self.js("document.readyState") == "complete")
        return self.status().split()[1]

    def open_files(self, *files):
        """和 Finder「打開檔案的方式」、拖到 Dock 圖示走同一條路。"""
        subprocess.run(["open", "-g", "-a", str(APP), *map(str, files)], check=True)

    def quit(self):
        if self.proc.poll() is None:
            self.tell("quit")
            try:
                self.proc.wait(25)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                raise
