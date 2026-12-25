"""長時間工作回報進度給監看網頁。

每個工作一個資料夾 runs/<工作代號>/，裡面的 status.json 由工作自己寫、監看網頁只讀。
用法：

    with Job("階段3-前向", stage="前向存 QKV", total=10) as job:
        for i, ch in enumerate(chapters):
            ...
            job.update(done=i + 1, item=ch.id, metrics={"峰值記憶體 GB": 17.2})
            job.add_cost(0.12)          # 只有花錢的工作才用
            job.warn("某段太長，切成兩段")

離開 with 時會自動記成「完成」；發生例外則記成「失敗」並附上錯誤訊息。
"""

from __future__ import annotations

import datetime as _dt
import json
import os
import re
import socket
import subprocess
import sys
import time
import traceback
from pathlib import Path
from typing import Any, Mapping

from .paths import runs_dir, status_push_target
from .store import _atomic_write_bytes

MAX_HISTORY = 500   # 每個指標保留的取樣數
MAX_EVENTS = 50     # 保留最近幾則警告與錯誤
MIN_WRITE_INTERVAL = 2.0  # 秒；太頻繁的更新會合併
PUSH_INTERVAL = 30.0      # 秒；同步到監看機器的間隔


def _now_iso() -> str:
    return _dt.datetime.now(_dt.timezone.utc).astimezone().isoformat(timespec="seconds")


def _slug(name: str) -> str:
    s = re.sub(r"[^\w一-鿿.-]+", "-", name).strip("-")
    return s or "job"


class Job:
    def __init__(self, name: str, *, stage: str = "", total: int | None = None, unit: str = "項",
                 cost_cap_usd: float | None = None, root: str | os.PathLike | None = None):
        stamp = _dt.datetime.now().strftime("%Y%m%d-%H%M%S")
        self.dir = Path(root or runs_dir()) / f"{stamp}_{_slug(name)}"
        self.dir.mkdir(parents=True, exist_ok=True)
        self._last_write = 0.0
        self._push_target = status_push_target()
        self._last_push = 0.0
        self._push_proc: subprocess.Popen | None = None
        self.s: dict[str, Any] = {
            "name": name,
            "stage": stage,
            "state": "執行中",
            "host": socket.gethostname(),
            "pid": os.getpid(),
            "started": _now_iso(),
            "started_ts": time.time(),
            "updated": _now_iso(),
            "updated_ts": time.time(),
            "done": 0,
            "total": total,
            "unit": unit,
            "item": "",
            "eta_seconds": None,
            "cost_usd": 0.0,
            "cost_cap_usd": cost_cap_usd,
            "metrics": {},
            "history": {},
            "events": [],
        }
        self._write(force=True)

    # ---------- 回報 ----------

    def update(self, *, done: int | None = None, total: int | None = None, item: str | None = None,
               stage: str | None = None, metrics: Mapping[str, float] | None = None, force: bool = False) -> None:
        s = self.s
        if total is not None:
            s["total"] = total
        if done is not None:
            s["done"] = done
        if item is not None:
            s["item"] = item
        if stage is not None:
            s["stage"] = stage
        now = time.time()
        if metrics:
            for k, v in metrics.items():
                s["metrics"][k] = v
                h = s["history"].setdefault(k, [])
                h.append([round(now, 1), v])
                del h[:-MAX_HISTORY]
        s["eta_seconds"] = self._eta(now)
        self._write(force=force)

    def add_cost(self, usd: float) -> None:
        self.s["cost_usd"] = round(self.s["cost_usd"] + usd, 6)
        cap = self.s["cost_cap_usd"]
        if cap is not None and self.s["cost_usd"] > cap:
            self.error(f"花費 {self.s['cost_usd']:.2f} 美元超過上限 {cap:.2f}")
            raise CostCapExceeded(self.s["cost_usd"], cap)
        self._write()

    def warn(self, msg: str) -> None:
        self._event("警告", msg)

    def error(self, msg: str) -> None:
        self._event("錯誤", msg)

    def finish(self, state: str = "完成") -> None:
        self.s["state"] = state
        self.s["eta_seconds"] = 0 if state == "完成" else None
        self._write(force=True)

    # ---------- with ----------

    def __enter__(self) -> "Job":
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        if exc_type is None:
            self.finish("完成")
        elif issubclass(exc_type, KeyboardInterrupt):
            self.error("被手動中斷")
            self.finish("中斷")
        else:
            self.error(f"{exc_type.__name__}: {exc}\n" + "".join(traceback.format_tb(tb)[-3:]))
            self.finish("失敗")
        return False

    # ---------- 內部 ----------

    def _eta(self, now: float) -> float | None:
        s = self.s
        if not s["total"] or not s["done"]:
            return None
        elapsed = now - s["started_ts"]
        return max(0.0, elapsed / s["done"] * (s["total"] - s["done"]))

    def _event(self, level: str, msg: str) -> None:
        ev = self.s["events"]
        ev.append({"time": _now_iso(), "level": level, "msg": msg})
        del ev[:-MAX_EVENTS]
        self._write(force=True)

    def _write(self, force: bool = False) -> None:
        now = time.time()
        if not force and now - self._last_write < MIN_WRITE_INTERVAL:
            return
        self.s["updated"] = _now_iso()
        self.s["updated_ts"] = now
        _atomic_write_bytes(self.dir / "status.json",
                            (json.dumps(self.s, ensure_ascii=False) + "\n").encode("utf-8"))
        self._last_write = now
        self._push(final=self.s["state"] != "執行中")

    def _push(self, final: bool = False) -> None:
        """把這個工作的資料夾 rsync 到監看機器。平常不等它跑完；結束時等最多 30 秒，確保最後狀態送到。"""
        if not self._push_target:
            return
        now = time.time()
        busy = self._push_proc is not None and self._push_proc.poll() is None
        if not final and (busy or now - self._last_push < PUSH_INTERVAL):
            return
        cmd = ["rsync", "-a", "--timeout=20", str(self.dir), self._push_target]
        try:
            if final:
                if busy:
                    self._push_proc.wait(timeout=30)
                r = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
                if r.returncode != 0:
                    print(f"[狀態同步失敗] {r.stderr.strip()[:200]}", file=sys.stderr)
            else:
                self._push_proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except (OSError, subprocess.SubprocessError) as e:
            print(f"[狀態同步失敗] {e}", file=sys.stderr)
        self._last_push = now


class CostCapExceeded(RuntimeError):
    def __init__(self, spent: float, cap: float):
        super().__init__(f"花費 {spent:.2f} 美元超過上限 {cap:.2f} 美元，已停止")
        self.spent, self.cap = spent, cap


def read_all(root: str | os.PathLike | None = None) -> list[dict]:
    """讀所有工作的 status.json，新的在前。壞掉的檔案會略過。"""
    root = Path(root or runs_dir())
    out = []
    if not root.exists():
        return out
    for p in root.glob("*/status.json"):
        try:
            s = json.loads(p.read_text("utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        s["id"] = p.parent.name
        out.append(s)
    out.sort(key=lambda s: s.get("started_ts", 0), reverse=True)
    return out
