"""用真的 Chrome／Chromium 操作網頁（無視窗），只用標準函式庫：DevTools 協定走管線（--remote-debugging-pipe）。"""
from __future__ import annotations

import base64
import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path


def find_chrome() -> str | None:
    for p in (os.environ.get("CHROME"), "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", "/Applications/Chromium.app/Contents/MacOS/Chromium",
              shutil.which("google-chrome"), shutil.which("chromium"), shutil.which("chromium-browser"), shutil.which("chrome")):
        if p and Path(p).exists():
            return p
    return None


class Browser:
    def __init__(self, lang: str = "zh-TW", width: int = 1280, height: int = 900, mobile: bool = False):
        self.dir = tempfile.mkdtemp(prefix="rhl-chrome-")
        self.downloads = Path(self.dir) / "downloads"
        r_in, self.w = os.pipe()
        self.r, w_out = os.pipe()

        def fds():
            a, b = os.dup(r_in), os.dup(w_out)     # 先複製再放到 3、4，避免互相蓋掉
            a, b = os.dup2(a, 63), os.dup2(b, 62)
            os.dup2(63, 3)
            os.dup2(62, 4)
        self.proc = subprocess.Popen([find_chrome(), "--headless=new", "--remote-debugging-pipe", f"--user-data-dir={self.dir}", f"--lang={lang}", "--no-first-run",
                                      "--no-default-browser-check", "--disable-gpu", "--disable-extensions", "--disable-background-networking", "--mute-audio",
                                      *(["--no-sandbox"] if os.environ.get("CI") else []), "about:blank"],
                                     preexec_fn=fds, close_fds=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        os.close(r_in)
        os.close(w_out)
        self.n, self.replies, self.events = 0, {}, []
        self.cond = threading.Condition()
        threading.Thread(target=self._read, daemon=True).start()
        self.errors: list[str] = []
        self.lang, self.size, self.mobile = lang, (width, height), mobile
        self.new_tab()

    def _read(self):
        buf = b""
        while True:
            try:
                chunk = os.read(self.r, 1 << 16)
            except OSError:
                break
            if not chunk:
                break
            buf += chunk
            while b"\0" in buf:
                raw, buf = buf.split(b"\0", 1)
                m = json.loads(raw)
                with self.cond:
                    if "id" in m:
                        self.replies[m["id"]] = m
                    elif m["method"] == "Runtime.exceptionThrown":
                        d = m["params"]["exceptionDetails"]
                        self.errors.append(d.get("exception", {}).get("description") or d["text"])
                    elif m["method"] == "Page.javascriptDialogOpening":
                        self.events.append(m["params"])
                        threading.Thread(target=lambda: self.cmd("Page.handleJavaScriptDialog", accept=True), daemon=True).start()
                    self.cond.notify_all()

    def cmd(self, method: str, session: bool = True, timeout: float = 30, **params):
        with self.cond:
            self.n += 1
            i = self.n
        msg = {"id": i, "method": method, "params": params}
        if session:
            msg["sessionId"] = self.session
        os.write(self.w, json.dumps(msg).encode() + b"\0")
        with self.cond:
            if not self.cond.wait_for(lambda: i in self.replies, timeout):
                raise TimeoutError(method)
            m = self.replies.pop(i)
        if "error" in m:
            raise RuntimeError(f"{method}: {m['error']}")
        return m["result"]

    def new_tab(self):
        t = self.cmd("Target.createTarget", session=False, url="about:blank")["targetId"]
        self.session = self.cmd("Target.attachToTarget", session=False, targetId=t, flatten=True)["sessionId"]
        self.target = t
        for d in ("Page", "Runtime", "DOM"):
            self.cmd(f"{d}.enable")
        self.cmd("Emulation.setLocaleOverride", locale=self.lang)
        self.cmd("Emulation.setUserAgentOverride", userAgent="Mozilla/5.0 rhl-test Chrome", acceptLanguage=self.lang)
        self.cmd("Emulation.setDeviceMetricsOverride", width=self.size[0], height=self.size[1], deviceScaleFactor=2 if self.mobile else 1, mobile=self.mobile)
        self.downloads.mkdir(exist_ok=True)
        self.cmd("Browser.setDownloadBehavior", session=False, behavior="allow", downloadPath=str(self.downloads))
        return self.session, t

    def use(self, tab):
        self.session, self.target = tab

    def close_tab(self):
        self.cmd("Target.closeTarget", session=False, targetId=self.target)

    def js(self, code: str):
        r = self.cmd("Runtime.evaluate", expression=code, awaitPromise=True, returnByValue=True)
        if "exceptionDetails" in r:
            raise AssertionError(r["exceptionDetails"].get("exception", {}).get("description") or r["exceptionDetails"]["text"])
        return r["result"].get("value")

    def go(self, url: str):
        self.cmd("Page.navigate", url=url)
        time.sleep(0.05)
        self.until("document.readyState === 'complete'")

    def until(self, code: str, timeout: float = 20):
        end = time.time() + timeout
        while time.time() < end:
            try:
                v = self.js(code)
                if v:
                    return v
            except (AssertionError, RuntimeError):
                pass                                    # 換頁的瞬間
            time.sleep(0.05)
        raise AssertionError(f"等不到：{code}\n畫面：{self.text()[:800]}")

    def text(self, sel: str = "body") -> str:
        return self.js(f"(document.querySelector({json.dumps(sel)})||{{}}).innerText || ''")

    def click(self, sel: str, text: str | None = None):
        """真的滑鼠點：捲到畫面裡、確認點得到（沒被別的東西蓋住），再按下去。"""
        find = f"[...document.querySelectorAll({json.dumps(sel)})].find(e => e.getClientRects().length && !e.disabled" + \
            (f" && e.innerText.trim().includes({json.dumps(text)})" if text else "") + ")"
        self.until(f"!!({find})")
        box = self.js(f"""(async () => {{ const e = {find}; e.scrollIntoView({{block: 'center', behavior: 'instant'}});
            await new Promise(r => setTimeout(r, 60)); const b = e.getBoundingClientRect(), x = b.left + b.width / 2, y = b.top + b.height / 2;
            const top = document.elementFromPoint(x, y); return [x, y, !!top && (top === e || e.contains(top) || top.contains(e)), top && top.outerHTML.slice(0, 120)]; }})()""")
        assert box[2], f"「{text or sel}」被蓋住了，點不到：{box[3]}"
        for kind in ("mousePressed", "mouseReleased"):
            self.cmd("Input.dispatchMouseEvent", type=kind, x=box[0], y=box[1], button="left", clickCount=1)

    def type(self, sel: str, value: str):
        self.click(sel)
        self.js(f"document.querySelector({json.dumps(sel)}).select?.()")
        self.cmd("Input.insertText", text=value)

    def slide(self, sel: str, value):
        self.js(f"(() => {{ const e = document.querySelector({json.dumps(sel)}); e.value = {json.dumps(value)}; e.dispatchEvent(new Event('input', {{bubbles: true}})); e.dispatchEvent(new Event('change', {{bubbles: true}})); }})()")

    def files(self, sel: str, *paths):
        root = self.cmd("DOM.getDocument")["root"]["nodeId"]
        n = self.cmd("DOM.querySelector", nodeId=root, selector=sel)["nodeId"]
        self.cmd("DOM.setFileInputFiles", nodeId=n, files=[str(p) for p in paths])

    def downloaded(self, suffix: str, timeout: float = 20) -> Path:
        end = time.time() + timeout
        while time.time() < end:
            hit = [p for p in self.downloads.iterdir() if p.name.endswith(suffix)]
            if hit:
                time.sleep(0.1)
                return max(hit, key=lambda p: p.stat().st_mtime)
            time.sleep(0.05)
        raise AssertionError(f"沒有下載到 {suffix}：{list(self.downloads.iterdir())}")

    def shot(self, path):
        Path(path).write_bytes(base64.b64decode(self.cmd("Page.captureScreenshot", format="png")["data"]))

    def close(self):
        try:
            self.cmd("Browser.close", session=False, timeout=5)
        except (TimeoutError, OSError, RuntimeError):
            pass
        try:
            self.proc.wait(5)
        except subprocess.TimeoutExpired:
            self.proc.kill()
        for fd in (self.r, self.w):
            try:
                os.close(fd)
            except OSError:
                pass
        shutil.rmtree(self.dir, ignore_errors=True)
