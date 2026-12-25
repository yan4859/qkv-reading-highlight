"""工作佇列：一次跑一份、其他排隊；可以取消、重試；服務重開（含被強制結束）後接著做。

每個工作一個檔 <資料位置>/queue/<編號>.json，狀態一變就存。算好的章即時存進書庫，
所以重開後只要跑剩下的章：不會重複、也不會遺失。
"""

from __future__ import annotations

import errno
import json
import logging
import shutil
import threading
import time
import uuid
from pathlib import Path

from ..i18n import RhlError, t
from ..mark.engine import Canceled, leftover_units, make_engine, run_units
from ..mark.worker import write_json
from .library import Library, now

log = logging.getLogger("rhl")
KEEP_FINISHED = 30
ACTIVE = ("queued", "running")


class Jobs:
    def __init__(self, lib: Library, get_config, engine_factory=make_engine):
        self.lib = lib
        self.get_config = get_config
        self.engine_factory = engine_factory
        self.lock = lib.lock
        self.wake = threading.Event()
        self.stopping = threading.Event()
        self.jobs: dict[str, dict] = {}
        self.payloads: dict[str, dict] = {}        # API 工作的輸入和結果，只放記憶體
        self.cancel_ids: set[str] = set()
        self.loaded = False
        self.thread = threading.Thread(target=self._loop, name="rhl-jobs", daemon=True)

    # ------------------------------------------------------------ 存檔

    def _dir(self) -> Path:
        return self.lib.root / "queue"

    def _save(self, job: dict) -> None:
        if job["kind"] == "doc":
            self._dir().mkdir(parents=True, exist_ok=True)
            write_json(self._dir() / f"{job['id']}.json", job)
        self.lib.touch()

    def _forget(self, job_id: str) -> None:
        self.jobs.pop(job_id, None)
        (self._dir() / f"{job_id}.json").unlink(missing_ok=True)

    def load(self) -> None:
        """服務啟動（或資料碟接回來）時讀回佇列。跑到一半的改回排隊，排在最前面。"""
        with self.lock:
            for p in sorted(self._dir().glob("*.json")):
                try:
                    job = json.loads(p.read_text("utf-8"))
                except (OSError, ValueError):
                    continue
                if job["id"] in self.jobs:
                    continue
                if job["state"] == "running":
                    job.update(state="queued", resumed=True, progress=None)
                    write_json(p, job)
                self.jobs[job["id"]] = job
            inc = self.lib.root / "incoming"
            if inc.exists():                               # 上次傳到一半的檔、刪到一半的資料夾
                shutil.rmtree(inc, ignore_errors=True)
            self.loaded = True
        self.lib.touch()
        self.wake.set()

    # ------------------------------------------------------------ 給網頁用

    def list(self) -> list[dict]:
        with self.lock:
            return sorted((dict(j) for j in self.jobs.values() if j["kind"] == "doc"),
                          key=lambda j: j["seq"])

    def busy(self) -> bool:
        with self.lock:
            return any(j["state"] in ACTIVE for j in self.jobs.values())

    def submit(self, doc_id: str, raw_opts: dict, indexes: list[int]) -> dict:
        """排進佇列。都算過了就不用排（job 是 None）；同一份、同樣選項已經在排或在跑就併進去，不會重複。"""
        with self.lock:
            cfg = self.get_config()
            vid, missing = self.lib.plan(doc_id, raw_opts, indexes, cfg["model"])
            covered: set[int] = set()
            waiting = None
            for j in self.jobs.values():
                if j.get("doc") == doc_id and j.get("variant") == vid and j["state"] in ACTIVE:
                    covered |= set(j["units"])
                    waiting = j if j["state"] == "queued" else waiting
            rest = [i for i in missing if i not in covered]
            if not rest:
                current = next((j for j in self.jobs.values() if j.get("doc") == doc_id and j.get("variant") == vid
                                and j["state"] in ACTIVE), None) if missing else None
                return {"variant": vid, "job": dict(current) if current else None}
            self.lib.check_space()
            if waiting:
                waiting["units"] = sorted({*waiting["units"], *rest})
                self._save(waiting)
                return {"variant": vid, "job": dict(waiting)}
            job = self._new("doc", doc=doc_id, title=self.lib.get(doc_id)["title"], variant=vid, units=rest)
            return {"variant": vid, "job": dict(job)}

    def _new(self, kind: str, **fields) -> dict:
        job = {"id": uuid.uuid4().hex[:12], "seq": time.time(), "kind": kind, "state": "queued", "created": now(),
               "done": [], "progress": None, "error": None, **fields}
        self.jobs[job["id"]] = job
        self._save(job)
        self.wake.set()
        return job

    def get(self, job_id: str) -> dict:
        with self.lock:
            if job_id not in self.jobs:
                raise RhlError("no_job", 404)
            return self.jobs[job_id]

    def cancel(self, job_id: str) -> dict:
        with self.lock:
            job = self.get(job_id)
            if job["state"] == "queued":
                self._finish(job, "canceled")
            elif job["state"] == "running":
                self.cancel_ids.add(job_id)
                job["canceling"] = True
                self._save(job)
            return dict(job)

    def retry(self, job_id: str) -> dict:
        with self.lock:
            job = self.get(job_id)
            if job["state"] in ACTIVE:
                return dict(job)
            doc = self.lib.get(job["doc"])
            v = doc["variants"].get(job["variant"])
            opts = v["opts"] if v else job.get("opts")
            if not opts:
                raise RhlError("no_job", 404)
            self._forget(job_id)
            return self.submit(job["doc"], opts, job["units"])["job"] or {**job, "state": "done"}

    def dismiss(self, job_id: str) -> None:
        with self.lock:
            if self.get(job_id)["state"] not in ACTIVE:
                self._forget(job_id)
        self.lib.touch()

    def drop_doc(self, doc_id: str, timeout: float = 20) -> None:
        """刪文件之前：取消它的工作，等正在跑的真的停下來。"""
        with self.lock:
            mine = [j["id"] for j in self.jobs.values() if j.get("doc") == doc_id]
            for i in mine:
                self.cancel(i) if self.jobs[i]["state"] in ACTIVE else None
        end = time.time() + timeout
        while time.time() < end and any(self.jobs.get(i, {}).get("state") == "running" for i in mine):
            time.sleep(0.05)
        with self.lock:
            for i in mine:
                self._forget(i)

    # ------------------------------------------------------------ API 用：送一份文字、等結果

    def run_now(self, inp: dict, title: str, timeout: float) -> list[dict]:
        """插到佇列最前面（正在跑的跑完才輪到），等到算完，回傳 worker 的原始結果。"""
        done = threading.Event()
        with self.lock:
            job = self._new("api", title=title, units=list(range(1, len(inp["units"]) + 1)))
            job["seq"] = 0
            self.payloads[job["id"]] = {"inp": inp, "results": {}, "event": done}
        try:
            if not done.wait(timeout):
                self.cancel(job["id"])
                raise RhlError("api_timeout", 504)
            p = self.payloads[job["id"]]
            if job["state"] != "done":
                e = job["error"] or {"code": "canceled", "params": {}}
                raise RhlError(e["code"], 503, **e["params"])
            return [p["results"][i] for i in range(len(inp["units"]))]
        finally:
            with self.lock:
                self.payloads.pop(job["id"], None)
                self.jobs.pop(job["id"], None)

    # ------------------------------------------------------------ 執行緒

    def start(self) -> None:
        self.thread.start()

    def stop(self) -> None:
        """服務要關了：停掉正在跑的（章的進度都存好了），下次開再接著做。"""
        self.stopping.set()
        self.wake.set()
        if self.thread.is_alive():
            self.thread.join(20)

    def _next(self) -> dict | None:
        with self.lock:
            q = [j for j in self.jobs.values() if j["state"] == "queued"]
            return min(q, key=lambda j: (not j.get("resumed"), j["seq"])) if q else None

    def _loop(self) -> None:
        while not self.stopping.is_set():
            if not self.lib.available():
                self.loaded = False
                self.stopping.wait(2)
                continue
            try:
                if not self.loaded:
                    self.load()
                job = self._next()
            except OSError as e:
                log.warning("queue: %s", e)
                self.stopping.wait(2)
                continue
            if job is None:
                self.wake.wait(2)
                self.wake.clear()
                continue
            try:
                self._run(job)
            except Exception:  # noqa: BLE001 — 佇列不能因為一個工作停掉
                log.exception("job %s", job["id"])
                self.stopping.wait(1)

    def _finish(self, job: dict, state: str, error: dict | None = None) -> None:
        with self.lock:
            job.update(state=state, error=error, finished=now(), progress=None)
            job.pop("canceling", None)
            job.pop("resumed", None)
            self.cancel_ids.discard(job["id"])
            if job["kind"] == "api":
                p = self.payloads.get(job["id"])
                if p:
                    p["event"].set()
                return
            try:
                if job["id"] in self.jobs:
                    self._save(job)
                if state != "done":
                    doc = self.lib.get(job["doc"], missing_ok=True)
                    v = (doc or {}).get("variants", {}).get(job["variant"])
                    if v:
                        job["opts"] = {k: v["opts"][k] for k in ("goal", "with", "refs")}
                        self._save(job)
                    self.lib.drop_empty_variant(job["doc"], job["variant"])
                old = sorted((j for j in self.jobs.values() if j["kind"] == "doc" and j["state"] not in ACTIVE),
                             key=lambda j: j.get("finished", ""))
                for j in old[:-KEEP_FINISHED]:
                    self._forget(j["id"])
            except (OSError, RhlError) as e:
                log.warning("save job: %s", e)
        self.lib.touch()

    def _recover(self, job: dict, work: Path) -> int:
        """上次被強制關閉：已經算好、還沒存進書庫的章先收起來，只重算真的沒算完的。"""
        try:
            plan = json.loads((work / "todo.json").read_text("utf-8"))
        except (OSError, ValueError):
            return 0
        got = [(i, r) for i, r in leftover_units(work) if i < len(plan["units"])]
        n = 0
        for i, r in got:
            u, key = plan["units"][i], plan["keys"][i]        # key 含內文和選項：書換過就對不上，不會收錯
            if self.lib.current_key(job["doc"], job["variant"], u) == key and self.lib.store_unit(job["doc"], job["variant"], u, key, r):
                n += 1
        (work / "todo.json").unlink(missing_ok=True)
        return n

    def _run(self, job: dict) -> None:
        api = job["kind"] == "api"
        work = self.lib.root / "work" / job["id"]
        with self.lock:
            if job["state"] != "queued":
                return
            job.update(state="running", started=now(), progress={"phase": "start", "done": 0, "total": len(job["units"])})
            self._save(job)
        try:
            if api:
                payload = self.payloads[job["id"]]
                inp, chars, base = payload["inp"], [len(u["full_text"]) for u in payload["inp"]["units"]], 0
                todo = job["units"]
            else:
                doc = self.lib.get(job["doc"])
                v = doc["variants"].get(job["variant"])
                if v is None:
                    raise Canceled()
                opts = v["opts"]
                if self._recover(job, work):
                    v = self.lib.get(job["doc"])["variants"][job["variant"]]
                todo = [i for i in job["units"] if str(i) not in v["units"]]        # 上次算過的不重跑
                base = len(job["units"]) - len(todo)
                chars = [doc["units"][i - 1]["chars"] for i in todo]
                if not todo:
                    self._finish(job, "done")
                    return
                keys = [self.lib.unit_key(tj, opts) for tj in self.lib.texts(doc, opts, todo)]
                inp = self.lib.analysis_input(doc, opts, todo)
            clock = {"t0": None, "chars": 0, "eta": None}

            def on_unit(k: int, result: dict) -> None:
                if api:
                    payload["results"][k] = result
                elif not self.lib.store_unit(job["doc"], job["variant"], todo[k], keys[k], result):
                    raise Canceled()
                clock["chars"] += chars[k]
                if clock["t0"]:
                    spent = time.time() - clock["t0"]
                    clock["eta"] = round(spent / max(1, clock["chars"]) * (sum(chars) - clock["chars"]))
                with self.lock:
                    job["done"] = sorted({*job["done"], todo[k]})

            def on_progress(p: dict) -> None:
                if p["phase"] == "model" and clock["t0"] is None:
                    clock["t0"] = time.time()
                new = {"phase": p["phase"], "done": p["done"] + (base if p["phase"] not in ("reconnecting", "waiting") else 0),
                       "total": len(job["units"]), "item": p.get("item") or "", "eta": clock["eta"]}
                with self.lock:
                    if new != job["progress"]:
                        job["progress"] = new
                        self._save(job)

            work.mkdir(parents=True, exist_ok=True)
            if not api:
                write_json(work / "todo.json", {"units": todo, "keys": keys})
            engine = self.engine_factory(self.get_config())
            run_units(engine, work, inp, t("worker.job_name", title=job["title"][:20]), on_unit=on_unit, on_progress=on_progress,
                      should_cancel=lambda: job["id"] in self.cancel_ids or self.stopping.is_set())
            self._finish(job, "done")
        except Canceled:
            if self.stopping.is_set() and job["id"] not in self.cancel_ids and not api:
                with self.lock:                     # 服務要關：留在佇列，下次接著做
                    job.update(state="queued", resumed=True, progress=None)
                    self._save(job)
            else:
                self._finish(job, "canceled")
        except RhlError as e:
            self._finish(job, "failed", {"code": e.code, "params": e.params})
        except OSError as e:
            code = "disk_full" if e.errno in (errno.ENOSPC, errno.EDQUOT) else \
                "storage_missing" if not self.lib.available() else "internal"
            self._finish(job, "failed", {"code": code, "params": {"path": str(self.lib.root), "detail": str(e)[:300]}})
        except Exception as e:  # noqa: BLE001
            log.exception("job %s", job["id"])
            self._finish(job, "failed", {"code": "internal", "params": {"detail": f"{type(e).__name__}: {e}"[:300]}})
        finally:
            if not self.stopping.is_set():
                shutil.rmtree(work, ignore_errors=True)
