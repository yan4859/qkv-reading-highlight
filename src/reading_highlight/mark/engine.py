"""運算後端：把一份輸入交給 worker 跑，一邊收進度和算好的單位。

- LocalEngine：在這台電腦開一個子行程（設定 local.runner 可以在前面加排程工具）。
- SshEngine：送到別台電腦跑，斷線會自己重連；重開後對同一份輸入會接回還在跑的工作，不會重送。

兩種都用同一個工作資料夾格式（見 worker.py），所以上層（網頁的佇列、命令列）不用知道在哪裡跑。
"""

from __future__ import annotations

import gzip
import hashlib
import json
import os
import shlex
import signal
import subprocess
import sys
import time
from pathlib import Path

from ..i18n import RhlError, t
from .worker import write_json

REPO = Path(__file__).resolve().parents[3]


class JobFailed(RhlError):
    """工作跑到一半失敗（代碼同 err.*）。"""
    status = 500


class Canceled(Exception):
    pass


class Unreachable(RhlError):
    status = 502


def _load(p: Path):
    try:
        if p.suffix == ".gz":
            with gzip.open(p, "rt", encoding="utf-8") as f:
                return json.load(f)
        return json.loads(p.read_text("utf-8"))
    except (OSError, ValueError, EOFError):
        return None


def _alive(pid: int | None) -> bool:
    if not pid:
        return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def fill_runner(runner: list[str], label: str) -> list[str]:
    return [x.replace("{label}", label) for x in runner]


class LocalEngine:
    poll_seconds = 0.4

    def __init__(self, cfg: dict):
        self.cfg = cfg["local"]
        self.proc: subprocess.Popen | None = None
        self.dir: Path | None = None

    def start(self, job_dir: Path, inp: dict, label: str) -> None:
        self.dir = job_dir
        self.stop_leftover(job_dir)
        for f in job_dir.glob("unit-*.json.gz"):
            f.unlink()
        for name in ("pid", "state.json", "progress.json", "head.json"):
            (job_dir / name).unlink(missing_ok=True)
        fixed = {"device": self.cfg.get("device") or "auto"}
        if self.cfg.get("max_group_tokens"):
            fixed["max_group_tokens"] = int(self.cfg["max_group_tokens"])
        inp = {**inp, "options": {**fixed, **inp.get("options", {})}}
        self.started = time.time()
        write_json(job_dir / "input.json", inp)
        worker = self.cfg.get("worker") or [sys.executable, "-m", "reading_highlight.cli", "mark-worker"]
        cmd = [*fill_runner(self.cfg.get("runner") or [], label), *worker, str(job_dir), "--watch", str(os.getpid())]
        env = {**os.environ, "PYTHONUNBUFFERED": "1", "PYTORCH_CUDA_ALLOC_CONF": "expandable_segments:True",
               "RHL_LANG": os.environ.get("RHL_LANG") or t("lang.code"), "TOKENIZERS_PARALLELISM": "false"}
        with open(job_dir / "log.txt", "wb") as log:
            try:
                self.proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                                             start_new_session=True, env=env)
            except OSError as e:
                raise JobFailed("engine_missing", detail=str(e)) from None

    def poll(self) -> dict:
        """{"progress", "units": 已經算好的編號, "state"}。state 有值就是結束了。"""
        code = self.proc.poll()                    # 先看行程、再看檔案：行程結束後才寫的檔案不會漏掉
        st = _load(self.dir / "state.json")
        if st is None and code is not None:
            tail = _tail(self.dir / "log.txt")
            st = {"state": "failed", "code": "worker_died", "params": {"code": code, "detail": tail}}
        prog = _load(self.dir / "progress.json")
        if prog is None and self.cfg.get("runner") and not (self.dir / "pid").exists() and time.time() - self.started > 3:
            prog = {"phase": "waiting", "done": 0, "total": 0, "item": ""}     # 排程工具還沒放行（顯示卡在忙）
        return {"progress": prog, "units": _units(self.dir), "state": st}

    def unit(self, i: int) -> dict:
        r = _load(self.dir / f"unit-{i}.json.gz")
        if r is None:
            raise JobFailed("internal", detail=f"unit-{i}")
        return r

    def head(self) -> dict:
        return _load(self.dir / "head.json") or {}

    def cancel(self) -> None:
        """先請 worker 自己結束（外面包的排程工具才記得到結束時間），不聽話再整組強制結束。"""
        p = self.proc
        if p is None:
            return
        if p.poll() is None:
            pid = _load(self.dir / "pid")
            for target, sig, wait in ((pid if isinstance(pid, int) else p.pid, signal.SIGTERM, 4),
                                      (-p.pid, signal.SIGTERM, 2), (-p.pid, signal.SIGKILL, 5)):
                try:
                    os.kill(target, sig) if target > 0 else os.killpg(-target, sig)
                except (ProcessLookupError, PermissionError):
                    pass
                try:
                    p.wait(wait)
                    break
                except subprocess.TimeoutExpired:
                    continue
        self.proc = None

    def finish(self) -> None:
        if self.proc is not None:
            try:
                self.proc.wait(15)
            except subprocess.TimeoutExpired:
                self.cancel()
            self.proc = None

    @staticmethod
    def stop_leftover(job_dir: Path) -> None:
        """上次程式當掉時留下的 worker：它會自己發現並結束，這裡等它；等不到就結束它。"""
        pid = _load(job_dir / "pid")
        if not isinstance(pid, int) or not _alive(pid) or not _is_worker(pid, job_dir):
            return
        for sig in (None, signal.SIGTERM, signal.SIGKILL):
            if sig:
                try:
                    os.kill(pid, sig)
                except OSError:
                    return
            for _ in range(30):
                if not _alive(pid):
                    return
                time.sleep(0.1)


def leftover_units(job_dir: Path) -> list[tuple[int, dict]]:
    """上次被強制關閉時已經算好、還沒收走的單位。先等留下的 worker 結束，免得它還在寫。"""
    if not job_dir.is_dir():
        return []
    LocalEngine.stop_leftover(job_dir)
    return [(i, r) for i in _units(job_dir) if (r := _load(job_dir / f"unit-{i}.json.gz")) is not None]


def _is_worker(pid: int, job_dir: Path) -> bool:
    """這個 PID 真的是我們的 worker（號碼可能已經被別的程式用走）。-ww：Linux 預設會把太長的指令截掉。"""
    out = subprocess.run(["ps", "-ww", "-p", str(pid), "-o", "command="], capture_output=True, text=True).stdout
    return str(job_dir) in out


def _units(d: Path) -> list[int]:
    return sorted(int(f.name[5:-8]) for f in d.glob("unit-*.json.gz"))


def _tail(p: Path, n: int = 600) -> str:
    try:
        return p.read_bytes()[-n:].decode("utf-8", "replace").strip()
    except OSError:
        return ""


# ---------------------------------------------------------------- 別台電腦

def code_hash(root: Path | None = None) -> str:
    """程式版本：src 底下所有 .py／.json 和 pyproject.toml、uv.lock 的內容雜湊。兩台機器算法相同。"""
    root = root or REPO
    h = hashlib.sha256()
    files = sorted([*(root / "src").rglob("*.py"), *(root / "src").rglob("*.json")]) \
        + [root / "pyproject.toml", root / "uv.lock"]
    for f in files:
        if f.exists() and "__pycache__" not in f.parts:
            h.update(str(f.relative_to(root)).encode())
            h.update(f.read_bytes())
    return h.hexdigest()[:16]


class SshEngine:
    poll_seconds = 2.0
    give_up_seconds = 600      # 斷線多久才放棄（那邊的工作不會被停掉，之後重試會接回去）

    def __init__(self, cfg: dict, log=None):
        self.cfg = cfg["ssh"]
        self.log = log or (lambda m: None)
        self.host = self.cfg.get("host") or ""
        if not self.host or self.host.startswith("-"):
            raise RhlError("ssh_no_host")
        self.opts = ["-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "-o", "ServerAliveInterval=10",
                     "-o", "ControlMaster=auto", "-o", f"ControlPath=/tmp/rhl-ssh-{os.getuid()}-%C",
                     "-o", "ControlPersist=120"]
        self.dir: Path | None = None
        self.rdir = ""
        self.lost_since: float | None = None
        self.log_offset = 0

    def ssh(self, cmd: str, *, timeout: int = 60, check: bool = True) -> subprocess.CompletedProcess:
        try:
            p = subprocess.run(["ssh", *self.opts, self.host, cmd], capture_output=True, text=True, timeout=timeout,
                               errors="replace")
        except subprocess.TimeoutExpired:
            raise Unreachable("unreachable", host=self.host, detail="timeout") from None
        except OSError as e:
            raise Unreachable("unreachable", host=self.host, detail=str(e)) from None
        if p.returncode == 255:
            raise Unreachable("unreachable", host=self.host, detail=p.stderr.strip()[-300:])
        if check and p.returncode != 0:
            raise JobFailed("remote_command", host=self.host, detail=(p.stderr or p.stdout).strip()[-400:])
        return p

    def copy(self, src: str, dst: str) -> None:
        try:
            p = subprocess.run(["scp", "-q", *self.opts, src, dst], capture_output=True, text=True, timeout=600)
        except (OSError, subprocess.TimeoutExpired) as e:
            raise Unreachable("unreachable", host=self.host, detail=str(e)[:200]) from None
        if p.returncode != 0:
            raise Unreachable("unreachable", host=self.host, detail=p.stderr.strip()[-300:])

    def ensure_code(self) -> None:
        """兩邊的程式版本要一樣，不一樣就先同步（從原始碼執行時才做得到）。"""
        repo = shlex.quote(self.cfg["repo"])
        py = shlex.quote("from reading_highlight.mark.engine import code_hash; print(code_hash())")
        p = self.ssh(f"cd {repo} && .venv/bin/python -c {py}", check=False)
        local, remote = code_hash(), p.stdout.strip()
        if p.returncode == 0 and remote == local:
            return
        script = REPO / "deploy" / "sync.sh"
        if not self.cfg.get("sync", True) or not script.exists():
            raise JobFailed("remote_version", host=self.host)
        self.log(t("ssh.syncing", host=self.host))
        data = self.cfg["jobs"].split("/")[0]
        r = subprocess.run(["bash", str(script), self.host, self.cfg["repo"], data], capture_output=True, text=True)
        if r.returncode != 0:
            raise JobFailed("remote_sync", host=self.host, detail=r.stderr.strip()[-400:])

    def start(self, job_dir: Path, inp: dict, label: str) -> None:
        self.dir = job_dir
        if self.cfg.get("max_group_tokens"):
            inp = {**inp, "options": {"max_group_tokens": int(self.cfg["max_group_tokens"]), **inp.get("options", {})}}
        blob = json.dumps(inp, ensure_ascii=False, sort_keys=True)
        key = hashlib.sha256(blob.encode()).hexdigest()[:20]        # 同一份輸入＝同一個資料夾，才接得回去
        self.rdir = f"{self.cfg['jobs'].rstrip('/')}/{key}"
        for f in job_dir.glob("unit-*.json.gz"):
            f.unlink()
        write_json(job_dir / "input.json", inp)
        self.ensure_code()
        d = shlex.quote(self.rdir)
        # 還在跑、或已經跑完就直接接著收
        p = self.ssh(f"cat {d}/state.json 2>/dev/null; kill -0 $(cat {d}/pid 2>/dev/null) 2>/dev/null && echo @@alive",
                     check=False)
        if "@@alive" in p.stdout or '"state":"ok"' in p.stdout:
            self.log(t("ssh.attached", host=self.host))
            return
        self.ssh(f"mkdir -p {d} && rm -f {d}/state.json {d}/progress.json {d}/pid {d}/head.json {d}/unit-*.json.gz {d}/log.txt")
        self.copy(str(job_dir / "input.json"), f"{self.host}:{self.rdir}/input.json")
        worker = (f"cd {shlex.quote(self.cfg['repo'])} && PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True "
                  f"RHL_LANG={t('lang.code')} exec .venv/bin/python -m reading_highlight.cli mark-worker \"$HOME\"/{d}")
        run = shlex.join([*fill_runner(self.cfg.get("runner") or [], label), "bash", "-c", worker])
        self.ssh(f"nohup {run} > {d}/log.txt 2>&1 < /dev/null &")
        self.started = time.time()
        self.log(t("ssh.sent", host=self.host))
        if self.cfg.get("monitor"):
            self.log(t("ssh.monitor", url=self.cfg["monitor"]))

    def poll(self) -> dict:
        d = shlex.quote(self.rdir)
        out = {"progress": None, "units": [], "state": None}
        try:
            p = self.ssh(f"cd {d} && cat progress.json 2>/dev/null; echo; echo @@; cat state.json 2>/dev/null; echo; echo @@; "
                         f"ls unit-*.json.gz 2>/dev/null; echo @@; kill -0 $(cat pid 2>/dev/null) 2>/dev/null && echo alive; "
                         f"echo @@; tail -c +{self.log_offset + 1} log.txt 2>/dev/null", check=False, timeout=30)
            parts = p.stdout.split("@@\n", 4)
            if len(parts) < 5:
                raise Unreachable("unreachable", host=self.host, detail=p.stderr.strip()[-200:])
            prog, state, units, alive, log = (x.strip() for x in parts)
            have = set(_units(self.dir))
            need = [n for n in units.split() if int(n[5:-8]) not in have]
            for name in need:
                self.copy(f"{self.host}:{self.rdir}/{name}", str(self.dir / (name + ".part")))
                (self.dir / (name + ".part")).replace(self.dir / name)
            if state:
                self.copy(f"{self.host}:{self.rdir}/head.json", str(self.dir / "head.json")) \
                    if '"ok"' in state else None
        except Unreachable:
            now = time.time()
            self.lost_since = self.lost_since or now
            if now - self.lost_since > self.give_up_seconds:
                raise
            out["units"] = _units(self.dir)
            out["progress"] = {"phase": "reconnecting", "done": 0, "total": 0, "item": self.host}
            return out
        self.lost_since = None
        self.log_offset += len(parts[4].encode("utf-8"))
        for line in log.splitlines():
            if line.strip() and "Warning" not in line and "warn(" not in line and "Loading weights" not in line:
                self.log("  " + line)
        out["units"] = _units(self.dir)
        out["progress"] = _json(prog)
        out["state"] = _json(state)
        waiting = bool(self.cfg.get("runner")) and not prog       # 那邊的排程工具還沒放行，不算當掉
        if waiting and not state:
            out["progress"] = {"phase": "waiting", "done": 0, "total": 0, "item": ""}
        elif out["state"] is None and not alive and time.time() - getattr(self, "started", 0) > 120:
            out["state"] = {"state": "failed", "code": "worker_died", "params": {"code": "?", "detail": log[-400:]}}
        return out

    unit = LocalEngine.unit
    head = LocalEngine.head

    def cancel(self) -> None:
        try:
            self.ssh(f"kill $(cat {shlex.quote(self.rdir)}/pid) 2>/dev/null", check=False, timeout=20)
        except RhlError:
            pass

    def finish(self) -> None: ...


def _json(s: str):
    try:
        return json.loads(s) if s else None
    except ValueError:
        return None


def make_engine(cfg: dict, log=None):
    if cfg["backend"] == "ssh":
        return SshEngine(cfg, log)
    if cfg["backend"] == "local":
        return LocalEngine(cfg)
    raise RhlError("bad_backend", backend=str(cfg["backend"])[:40])


def run_units(engine, job_dir: Path, inp: dict, label: str, *, on_unit=None, on_progress=None,
              should_cancel=lambda: False) -> dict:
    """跑到完。on_unit(i, 結果) 每個單位算好就呼叫；失敗丟 JobFailed，取消丟 Canceled。回傳 head。"""
    job_dir.mkdir(parents=True, exist_ok=True)
    seen: set[int] = set()
    try:
        engine.start(job_dir, inp, label)
        while True:
            if should_cancel():
                raise Canceled()
            snap = engine.poll()
            for i in snap["units"]:
                if i not in seen:
                    seen.add(i)
                    if on_unit:
                        on_unit(i, engine.unit(i))
            if snap["progress"] and on_progress:
                on_progress(snap["progress"])
            st = snap["state"]
            if st:
                if st.get("state") != "ok":
                    raise JobFailed(st.get("code") or "internal", **(st.get("params") or {}))
                if len(seen) < len(inp["units"]):
                    raise JobFailed("internal", detail=f"{len(seen)}/{len(inp['units'])}")
                engine.finish()
                return engine.head()
            time.sleep(engine.poll_seconds)
    except BaseException as e:
        if not isinstance(e, Unreachable):       # 斷線：那邊的工作留著跑，之後接回去
            engine.cancel()
        raise


def run_all(cfg: dict, inp: dict, label: str, *, log=print, on_progress=None, should_cancel=lambda: False) -> dict:
    """命令列、實驗腳本用：跑完整份，回傳和 worker.run 一樣的結果。"""
    import tempfile

    units: list = [None] * len(inp["units"])
    with tempfile.TemporaryDirectory(prefix="rhl-") as td:
        def on_unit(i, r):
            units[i] = r
        head = run_units(make_engine(cfg, log), Path(td), inp, label, on_unit=on_unit, on_progress=on_progress,
                         should_cancel=should_cancel)
    return {**head, "units": units}


def run_job(host: str, key: str, inp: dict, label: str, *, log=print) -> dict:
    """（實驗腳本用的舊介面）送到指定的 ssh 主機跑。"""
    from ..paths import load_config

    cfg = load_config()
    cfg["backend"], cfg["ssh"]["host"] = "ssh", host
    return run_all(cfg, inp, label, log=log)
