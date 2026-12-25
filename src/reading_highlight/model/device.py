"""在哪裡跑模型：NVIDIA（cuda）、Apple 晶片（mps）、只有 CPU。

cuda 的算法和分段方式是參考標準（分數逐字相同的那一套）；mps、cpu 用同樣的公式，
只有浮點誤差的差別。這裡只放「和裝置有關」的事：選裝置、量記憶體、判斷記憶體不夠。
"""

from __future__ import annotations

import os
import sys

import torch

GB = 2**30


def pick(want: str = "auto") -> str:
    if want and want != "auto":
        return want
    if torch.cuda.is_available():
        return "cuda"
    if torch.backends.mps.is_available():
        return "mps"
    return "cpu"


def kind(dev) -> str:
    return torch.device(dev).type


def dtype(dev) -> torch.dtype:
    # CPU 上的 bf16 多半是模擬的，慢很多；用 float32
    return torch.float32 if kind(dev) == "cpu" else torch.bfloat16


def empty_cache(dev) -> None:
    k = kind(dev)
    if k == "cuda":
        torch.cuda.empty_cache()
    elif k == "mps":
        torch.mps.empty_cache()


def reset_peak(dev) -> None:
    if kind(dev) == "cuda":
        torch.cuda.reset_peak_memory_stats()


def peak(dev) -> int:
    k = kind(dev)
    if k == "cuda":
        return torch.cuda.max_memory_allocated()
    if k == "mps":
        return int(torch.mps.driver_allocated_memory())     # MPS 沒有峰值計數，用目前配置的量代替
    return 0


def is_oom(e: BaseException) -> bool:
    return isinstance(e, (torch.cuda.OutOfMemoryError, MemoryError)) or \
        (isinstance(e, RuntimeError) and "out of memory" in str(e).lower())


def ram_total() -> int:
    return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")


def ram_available() -> int:
    """現在還能用多少記憶體而不用動到交換區。"""
    if sys.platform == "darwin":
        import re
        import subprocess

        try:
            out = subprocess.run(["vm_stat"], capture_output=True, text=True, timeout=5).stdout
            page = int(re.search(r"page size of (\d+)", out).group(1))
            n = {k: int(v) for k, v in re.findall(r"^Pages ([a-z ]+):\s+(\d+)\.", out, re.M)}
            return page * (n.get("free", 0) + n.get("inactive", 0) + n.get("speculative", 0) + n.get("purgeable", 0))
        except (OSError, ValueError, AttributeError, subprocess.SubprocessError):
            return ram_total() // 2
    try:
        with open("/proc/meminfo") as f:
            for line in f:
                if line.startswith("MemAvailable"):
                    return int(line.split()[1]) * 1024
    except OSError:
        pass
    return ram_total() // 2


def memory_total(dev) -> int:
    """模型加上計算最多能用到多少。mps／cpu 和其他程式共用記憶體，只敢用一部分。"""
    k = kind(dev)
    if k == "cuda":
        return torch.cuda.get_device_properties(dev).total_memory
    # 用總量的一半，不看當下剩多少：同一章每次的切法才會一樣
    return ram_total() // 2
