"""網頁伺服器，只用標準函式庫。預設只有這台電腦連得到。

擋別的網站：瀏覽器從別的網站送來的請求會帶 Origin／Sec-Fetch-Site，會改東西的請求一律檢查；
Host 也要是認得的名字，別的網域就算把 DNS 指到 127.0.0.1 也讀不到。
"""

from __future__ import annotations

import fcntl
import gzip
import ipaddress
import json
import logging
import mimetypes
import os
import re
import signal
import socket
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlsplit

from .. import __version__, i18n, paths
from ..i18n import RhlError, t
from ..mark.lang import SUPPORTED
from ..mark.render import page_html, script_json
from ..mark.strategies import EXTRA_METHODS
from ..model import catalog
from . import api, exports
from .jobs import Jobs
from .library import Library
from .setup import Setup

log = logging.getLogger("rhl")
STATIC = Path(__file__).with_name("static")
MAX_JSON = 4 * 2**20
CGNAT = ipaddress.ip_network("100.64.0.0/10")
STRINGS = ("app.", "phase.", "err.", "lang.", "unit.", "method.", "preset.", "level.", "export.")


class App:
    def __init__(self, root: Path | None = None, config=paths.load_config, engine_factory=None):
        self.config = config
        self.lib = Library(root)
        self.jobs = Jobs(self.lib, config, **({"engine_factory": engine_factory} if engine_factory else {}))
        self.setup = Setup(self)
        self.boot = f"{os.getpid()}-{int(time.time())}"

    def state(self) -> dict:
        ok = self.lib.available()
        docs = []
        for d in self.lib.all() if ok else []:
            docs.append({k: d.get(k) for k in ("id", "name", "title", "format", "lang", "size", "added", "opened")}
                        | {"units": len(d["units"]), "chars": sum(u["chars"] for u in d["units"]),
                           "variants": [{"id": v, "goal": x["opts"]["goal"], "with": x["opts"]["with"], "refs": x["opts"]["refs"],
                                         "title": x["opts"]["title"], "model": x["opts"]["model"], "done": len(x["units"])}
                                        for v, x in d["variants"].items()]})
        cfg = self.config()
        return {"rev": self.lib.rev, "boot": self.boot, "version": __version__, "docs": docs, "jobs": self.jobs.list() if ok else [],
                "storage": {"ok": ok, "path": str(self.lib.root)}, "setup": self.setup.status(),
                "features": {"shelf": bool(exports.shelf_target(cfg)), "extra": list(EXTRA_METHODS), "langs": list(SUPPORTED),
                             "model": cfg["model"], "max_mb": cfg["server"]["max_upload_mb"], "presets": list(exports.PRESETS)}}


ROUTES: list[tuple[str, re.Pattern, str]] = []


def route(method: str, pattern: str):
    def deco(fn):
        ROUTES.append((method, re.compile(f"^{pattern}$"), fn.__name__))
        return fn
    return deco


class Handler(BaseHTTPRequestHandler):
    server_version = "reading-highlight"
    sys_version = ""
    protocol_version = "HTTP/1.1"
    timeout = 120                              # 傳到一半斷線的連線不會一直佔著
    app: App

    def log_message(self, fmt, *args):
        log.debug("%s %s", self.address_string(), fmt % args)

    # ------------------------------------------------------------ 進出

    def _handle(self, method: str) -> None:
        self.body_read = False
        url = urlsplit(self.path)
        self.query = {k: v[-1] for k, v in parse_qs(url.query).items()}
        i18n.set_lang(self.headers.get("X-RHL-Lang") or self.query.get("lang") or i18n.from_accept_language(self.headers.get("Accept-Language")))
        try:
            self._guard(method)
            for m, pat, name in ROUTES:
                hit = pat.match(url.path)
                if hit and m == method:
                    getattr(self, name)(*(unquote(g) for g in hit.groups() if g is not None))
                    return
            raise RhlError("not_found", 404)
        except RhlError as e:
            self._error(e)
        except (BrokenPipeError, ConnectionResetError, TimeoutError, socket.timeout):
            self.close_connection = True
        except OSError as e:
            import errno

            full = e.errno in (errno.ENOSPC, errno.EDQUOT)
            if not full:
                log.exception("%s %s", method, url.path)
            self._error(RhlError("disk_full", 507) if full else
                        RhlError("storage_missing", 503, path=str(self.app.lib.root)) if not self.app.lib.available() else
                        RhlError("internal", 500, detail=type(e).__name__))
        except Exception as e:  # noqa: BLE001
            log.exception("%s %s", method, url.path)
            self._error(RhlError("internal", 500, detail=type(e).__name__))

    def do_GET(self):
        self._handle("GET")

    def do_HEAD(self):
        self._handle("GET")

    def do_POST(self):
        self._handle("POST")

    def do_DELETE(self):
        self._handle("DELETE")

    def _guard(self, method: str) -> None:
        srv = self.app.config()["server"]
        host = (self.headers.get("Host") or "").strip().lower()
        name = host.rsplit(":", 1)[0].strip("[]") if not host.endswith("]") else host.strip("[]")
        allowed = {"localhost", *self.server.names, *(h.lower() for h in srv["hosts"])}
        if name not in allowed and not _is_ip(name):
            raise RhlError("bad_host", 403, host=name[:80])
        origin = self.headers.get("Origin")
        if origin and origin != "null" and urlsplit(origin).netloc.lower() == host:
            return
        if origin and origin in srv["origins"]:
            return
        if method == "GET":
            return                              # 別的網站送得出 GET，但沒有 CORS 標頭，讀不到內容
        site = self.headers.get("Sec-Fetch-Site")
        if origin or site not in (None, "same-origin", "none"):
            raise RhlError("bad_origin", 403)

    def _send(self, data: bytes, ctype: str, status: int = 200, headers: dict | None = None) -> None:
        if not self.body_read and int(self.headers.get("Content-Length") or 0) > 0:
            self.close_connection = True        # 沒讀完的內容不能留給下一個請求
        zipped = len(data) > 2000 and "gzip" in (self.headers.get("Accept-Encoding") or "") and \
            (ctype.startswith("text/") or "json" in ctype or "javascript" in ctype)
        if zipped:
            data = gzip.compress(data, 5)
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        if zipped:
            self.send_header("Content-Encoding", "gzip")
        for k, v in {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer",
                     "X-Frame-Options": "DENY", "Cross-Origin-Resource-Policy": "same-origin", **(headers or {})}.items():
            self.send_header(k, v)
        if (o := self.headers.get("Origin")) and o in self.app.config()["server"]["origins"]:
            self.send_header("Access-Control-Allow-Origin", o)
        if self.close_connection:
            self.send_header("Connection", "close")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def _json(self, obj, status: int = 200) -> None:
        self._send(json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode(), "application/json; charset=utf-8", status)

    def _error(self, e: RhlError) -> None:
        try:
            if self.path.startswith("/read/") and self.command == "GET":
                self._page("error", e.status, error=e.to_json())
            else:
                self._json({"error": e.to_json()}, e.status)
        except OSError:
            self.close_connection = True

    def _body(self, limit: int) -> int:
        """內容有多長；沒寫長度或太大就擋下來。"""
        if "chunked" in (self.headers.get("Transfer-Encoding") or "").lower():
            raise RhlError("no_length", 411)
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            raise RhlError("no_length", 411) from None
        if n < 0:
            raise RhlError("no_length", 411)
        if n > limit:
            # 對方還在傳就回錯誤，瀏覽器只會看到「連線中斷」；只超過一點的先收完丟掉，訊息才送得到
            left = n if n <= limit + 64 * 2**20 else 0
            while left and (chunk := self.rfile.read(min(left, 1 << 18))):
                left -= len(chunk)
            self.body_read = left == 0 and n <= limit + 64 * 2**20
            raise RhlError("too_big", 413, mb=limit // 2**20)
        return n

    def _read_json(self) -> dict:
        n = self._body(MAX_JSON)
        raw = self.rfile.read(n)
        self.body_read = True
        if len(raw) < n:
            raise ConnectionResetError
        try:
            d = json.loads(raw or b"{}")
        except (ValueError, RecursionError):
            raise RhlError("bad_json") from None
        if not isinstance(d, dict):
            raise RhlError("bad_json")
        return d

    def _file(self, path: Path, name: str, ctype: str) -> None:
        """下載。檔名可能是中文：用 filename* 給新瀏覽器，另附一個只有英數字的給舊的。"""
        size = path.stat().st_size
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(size))
        ascii_name = (re.sub(r"[^A-Za-z0-9_-]+", "_", Path(name).stem).strip("_") or "document") + Path(name).suffix
        self.send_header("Content-Disposition", f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(name)}")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if self.command == "HEAD":
            return
        with open(path, "rb") as f:
            while chunk := f.read(1 << 18):
                self.wfile.write(chunk)

    # ------------------------------------------------------------ 頁面

    def _page(self, view: str, status: int = 200, **boot) -> None:
        html = (STATIC / "app.html").read_text("utf-8")
        data = {"ui": self.query.get("lang"), "t": i18n.subset(*STRINGS)}
        html = html.replace("__I18N__", script_json(data)).replace("__BOOT__", script_json({"view": view, **boot})) \
            .replace("__V__", __version__)
        self._send(html.encode(), "text/html; charset=utf-8", status, {"Content-Security-Policy":
                   "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; frame-ancestors 'none'"})

    @route("GET", "/")
    def index(self):
        self._page("app")

    @route("GET", r"/static/([\w.-]+)")
    def static(self, name):
        p = (Path(i18n.__file__).with_name("i18n.js") if name == "i18n.js" else STATIC / name)
        if name.startswith(".") or not p.is_file():
            raise RhlError("not_found", 404)
        self._send(p.read_bytes(), (mimetypes.guess_type(name)[0] or "application/octet-stream") + ("; charset=utf-8" if name.endswith(("js", "css")) else ""))

    @route("GET", r"/favicon.ico")
    def favicon(self):
        self.static("icon.svg")

    @route("GET", r"/read/(\w+)(?:/(\w+))?")
    def read(self, doc_id, vid=None):
        lib = self.app.lib
        doc = lib.get(doc_id)
        vid = lib.pick_variant(doc, vid)
        if doc.get("opened") != vid:
            doc = lib.update(doc_id, opened=vid)
        v = doc["variants"][vid]
        cfg = self.app.config()
        app = {"doc": doc_id, "variant": vid, "total": len(doc["units"]), "epub": doc["format"] == "epub",
               "shelf": bool(exports.shelf_target(cfg)), "presets": list(exports.PRESETS),
               "variants": [{"id": k, "goal": x["opts"]["goal"], "with": x["opts"]["with"], "refs": x["opts"]["refs"],
                             "title": x["opts"]["title"], "model": x["opts"]["model"], "done": len(x["units"])}
                            for k, x in doc["variants"].items() if x["units"]],
               "toc": [{"i": u["i"], "title": u["title"], "done": str(u["i"]) in v["units"]} for u in doc["units"]]}
        self._send(page_html(lib.page(doc, vid, app=app), self.query.get("lang")).encode(), "text/html; charset=utf-8")

    # ------------------------------------------------------------ 狀態、文件

    @route("GET", "/api/health")
    def health(self):
        self._json({"app": "reading-highlight", "version": __version__, "boot": self.app.boot})

    @route("GET", "/api/state")
    def state(self):
        """?rev=上次的編號&wait=秒：沒有變化就先不回，有變化馬上回（網頁不用一直問）。"""
        lib = self.app.lib
        rev, wait = _int(self.query.get("rev")), min(25, _int(self.query.get("wait")) or 0)
        if wait and rev == lib.rev and self.query.get("boot") == self.app.boot:
            with lib.changed:
                lib.changed.wait_for(lambda: lib.rev != rev or self.server.closing, wait)
        self._json(self.app.state())

    @route("POST", "/api/docs")
    def upload(self):
        lib = self.app.lib
        n = self._body(self.app.config()["server"]["max_upload_mb"] * 2**20)
        name = self.query.get("name") or "document"
        lib.check_space(n * 2)
        tmp = lib.incoming()
        try:
            left = n
            with open(tmp, "wb") as f:
                while left:
                    chunk = self.rfile.read(min(left, 1 << 18))
                    if not chunk:
                        break
                    f.write(chunk)
                    left -= len(chunk)
            if left:                             # 傳到一半斷線：半個檔案不收
                raise ConnectionResetError
            self.body_read = True
            doc, existed = lib.add_file(tmp, name)
        finally:
            tmp.unlink(missing_ok=True)
        self._json({"doc": doc, "existed": existed}, 200 if existed else 201)

    @route("POST", "/api/text")
    def paste(self):
        b = self._read_json()
        doc, existed = self.app.lib.add_text(str(b.get("title") or ""), str(b.get("text") or ""))
        self._json({"doc": doc, "existed": existed}, 200 if existed else 201)

    @route("GET", r"/api/docs/(\w+)")
    def doc(self, doc_id):
        self._json({"doc": self.app.lib.get(doc_id)})

    @route("POST", r"/api/docs/(\w+)")
    def edit(self, doc_id):
        b = self._read_json()
        self._json({"doc": self.app.lib.update(doc_id, title=b.get("title"), lang=b.get("lang"), settings=b.get("settings"))})

    @route("DELETE", r"/api/docs/(\w+)")
    def remove(self, doc_id):
        self.app.lib.get(doc_id)
        self.app.jobs.drop_doc(doc_id)
        self.app.lib.delete(doc_id)
        self._json({"ok": True})

    @route("POST", r"/api/docs/(\w+)/run")
    def run(self, doc_id):
        b = self._read_json()
        doc = self.app.lib.get(doc_id)
        if not self.app.setup.status()["ready"]:
            raise RhlError("not_ready", 409)
        self.app.setup.check_doc(doc["lang"])
        units = b.get("units")
        if units is None:
            units = [u["i"] for u in doc["units"]]
        if not isinstance(units, list):
            raise RhlError("bad_request", detail="units")
        self._json(self.app.jobs.submit(doc_id, b, units), 202)

    @route("POST", r"/api/docs/(\w+)/export")
    def export(self, doc_id):
        """{"format", "versions": [代號或 {"name","settings"}], "shelf": bool}。一個版本回那個檔，多個版本回 zip。"""
        b = self._read_json()
        lib = self.app.lib
        doc = lib.get(doc_id)
        vid = lib.pick_variant(doc, b.get("variant"))
        versions = b.get("versions") or [{}]
        if not isinstance(versions, list) or len(versions) > 20:
            raise RhlError("bad_request", detail="versions")
        single = len(versions) == 1 and not isinstance(versions[0], str)
        files, stats = [], []
        for x in versions:
            label, S = exports.version_settings(doc, x)
            p, name, st = exports.export(lib, doc, vid, b.get("format") or "epub", S, "" if single else label, i18n.current())
            files.append((p, name))
            stats.append({"name": name, **{k: st[k] for k in ("bold", "fade1", "fade2", "blocks_unaligned") if k in st}})
        if b.get("shelf"):
            names = exports.put_on_shelf(self.app.config(), doc["title"], files)
            self._json({"ok": True, "names": names, "stats": stats})
            return
        path, name = files[0] if len(files) == 1 else exports.bundle(lib, doc, files)
        self._json({"url": f"/api/docs/{doc_id}/files/{path.name}?name={quote(name)}", "name": name, "stats": stats})

    @route("GET", r"/api/docs/(\w+)/files/([\w-]+\.(?:epub|html|zip))")
    def download(self, doc_id, fname):
        p = self.app.lib.doc_dir(doc_id) / "exports" / fname
        if not p.is_file():
            raise RhlError("not_found", 404)
        from .library import safe_name

        kind = {".epub": "application/epub+zip", ".zip": "application/zip", ".html": "text/html; charset=utf-8"}[p.suffix]
        self._file(p, safe_name(self.query.get("name") or fname, 200), kind)

    # ------------------------------------------------------------ 佇列

    @route("POST", r"/api/jobs/(\w+)/(cancel|retry|dismiss)")
    def job(self, job_id, action):
        self._read_json()
        self._json({"job": getattr(self.app.jobs, action)(job_id)})

    # ------------------------------------------------------------ 第一次使用

    @route("GET", "/api/setup")
    def setup_get(self):
        self._json({**self.app.setup.status(), "models": self.app.setup.models(),
                    "english": {"installed": catalog.stanza_installed("en"), "bytes": catalog.STANZA["en"]["bytes"]}})

    @route("POST", "/api/setup")
    def setup_post(self):
        b = self._read_json()
        if b.get("cancel"):
            self.app.setup.cancel()
            self._json(self.app.setup.status())
        else:
            self._json(self.app.setup.install(str(b.get("model") or ""), str(b.get("lang") or "")))

    # ------------------------------------------------------------ 給外掛用的 API（2-9）

    @route("POST", "/v1/(mark|answer)")
    def v1(self, kind):
        b = self._read_json()
        if not self.app.setup.status()["ready"]:
            raise RhlError("not_ready", 409)
        self._json(api.handle(self.app, kind, b))

    @route("GET", "/v1/models")
    def v1_models(self):
        self._json(api.models(self.app))

    def do_OPTIONS(self):
        """允許的網站（設定檔 server.origins）呼叫前的詢問；其他網站拿不到同意。"""
        o = self.headers.get("Origin")
        ok = o in self.app.config()["server"]["origins"]
        self.send_response(204 if ok else 403)
        if ok:
            for k, v in (("Access-Control-Allow-Origin", o), ("Access-Control-Allow-Methods", "GET, POST"),
                         ("Access-Control-Allow-Headers", "Content-Type")):
                self.send_header(k, v)
        self.send_header("Content-Length", "0")
        self.end_headers()


def _int(s) -> int | None:
    try:
        return int(s)
    except (TypeError, ValueError):
        return None


def _is_ip(s: str) -> bool:
    try:
        ipaddress.ip_address(s)
        return True
    except ValueError:
        return False


def tailscale_addresses() -> list[str]:
    """這台電腦在 Tailscale 網路的位址（100.64.0.0/10）。"""
    import subprocess

    for exe in ("tailscale", "/Applications/Tailscale.app/Contents/MacOS/Tailscale"):
        try:
            out = subprocess.run([exe, "ip", "-4"], capture_output=True, text=True, timeout=5).stdout
        except (OSError, subprocess.SubprocessError):
            continue
        found = [x.strip() for x in out.splitlines() if _is_ip(x.strip()) and ipaddress.ip_address(x.strip()) in CGNAT]
        if found:
            return found
    return []


class Server(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 64
    closing = False
    names: set[str] = set()


def make_server(app: App, addr: str, port: int) -> Server:
    handler = type("BoundHandler", (Handler,), {"app": app})
    srv = Server((addr, port), handler)
    host = socket.gethostname().lower()
    srv.names = {host, host.split(".")[0]}
    return srv


class AlreadyRunning(RhlError):
    status = 409


def acquire_lock(lib: Library, url: str):
    """同一個資料位置只開一個服務（兩個會搶同一份佇列）。行程結束系統會自動放開，當掉也不會卡住。"""
    p = lib.require() / "server.lock"
    f = open(p, "a+")
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.seek(0)
        other = f.read().strip()
        f.close()
        raise AlreadyRunning("already_running", url=other) from None
    f.truncate(0)
    f.write(url)
    f.flush()
    return f


def main(port: int | None = None, *, parent: int | None = None, listen: str | None = None) -> int:
    """rhl serve。parent：開這個服務的程式（Mac App），它不見了就跟著結束。"""
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", stream=sys.stderr)
    cfg = paths.load_config()
    port = cfg["server"]["port"] if port is None else port
    app = App()
    waited = False
    while not app.lib.available():               # 資料碟沒接：不結束，等它接上（網頁會說明）
        if not waited:
            print(str(RhlError("storage_missing", path=str(app.lib.root))), file=sys.stderr, flush=True)
            waited = True
        break
    lock = None
    url = f"http://127.0.0.1:{port}"
    if not waited:
        lock = acquire_lock(app.lib, url)
    addrs = ["127.0.0.1"]
    if (listen or cfg["server"]["listen"]) == "tailscale":
        for _ in range(30):                       # 剛開機時 Tailscale 可能還沒好
            found = tailscale_addresses()
            if found:
                addrs += found
                break
            time.sleep(2)
    servers = []
    try:
        for a in addrs:
            servers.append(make_server(app, a, port if port or not servers else servers[0].server_address[1]))
    except OSError as e:
        for s in servers:
            s.server_close()
        raise RhlError("port_busy", port=port) from e
    port = servers[0].server_address[1]
    url = f"http://127.0.0.1:{port}"
    if lock:
        lock.truncate(0)
        lock.write(url)
        lock.flush()
    if parent:
        _follow(parent)
    app.jobs.start()
    for s in servers:
        threading.Thread(target=s.serve_forever, kwargs={"poll_interval": 0.2}, daemon=True).start()
    print(t("cli.serving", url=url), flush=True)
    print(f"READY {url}", flush=True)
    done = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: done.set())
    done.wait()
    for s in servers:
        s.closing = True
    app.lib.touch()
    app.setup.cancel()
    app.jobs.stop()
    for s in servers:
        s.shutdown()
        s.server_close()
    return 0


def _follow(parent: int) -> None:
    def loop():
        while True:
            try:
                os.kill(parent, 0)
            except ProcessLookupError:
                os.kill(os.getpid(), signal.SIGTERM)
                return
            except PermissionError:
                pass
            time.sleep(1)
    threading.Thread(target=loop, daemon=True).start()
