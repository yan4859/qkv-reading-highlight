"""資料放在哪裡、設定檔怎麼讀。

資料位置（data_root）：環境變數 RHL_DATA → 專案裡的 data（開發時用）→ 系統慣用的位置
（Mac：~/Library/Application Support/reading-highlight；Linux：~/.local/share/reading-highlight）。

設定檔有兩份，後面的蓋過前面的：
1. 這台電腦的：RHL_CONFIG，或 ~/.config/reading-highlight/config.json
2. 資料位置裡的 config.json
分兩份是因為資料可能在外接碟上：碟沒接的時候，還是要知道模型在哪台電腦跑。
"""

from __future__ import annotations

import copy
import json
import os
import sys
from pathlib import Path

_REPO = Path(__file__).resolve().parents[2]

DEFAULTS: dict = {
    "lang": "auto",                          # 介面語言：auto、zh-Hant、en
    "model": "Qwen/Qwen2.5-3B-Instruct",     # 見 model/catalog.py
    "backend": "local",                      # 模型在哪裡跑：local（這台）或 ssh（別台）
    # runner：加在指令前面的東西，例如登記 GPU 用的排程工具；{label} 會換成工作名稱
    # max_group_tokens：一次讀多長（0＝看記憶體自動決定）；有兩張大小不同的顯示卡時固定它，切法才會一樣
    "local": {"device": "auto", "runner": [], "max_group_tokens": 0},
    "ssh": {"host": "", "repo": "reading-highlight", "jobs": "reading-highlight-data/jobs", "runner": [],
            "max_group_tokens": 0, "sync": True, "monitor": ""},
    # 書櫃：做好的 epub 另外複製一份到這裡。target 是資料夾，或「主機:資料夾」（用 ssh）；空的就不顯示這個功能
    "shelf": {"target": "", "name": "{stem}.epub"},
    # listen：local＝只有這台電腦連得到；tailscale＝再加上自己的 Tailscale 網路
    # hosts：除了 localhost 和 IP 之外，允許用哪些主機名稱連進來；origins：允許哪些網站呼叫 API
    "server": {"port": 8862, "listen": "local", "hosts": [], "origins": [], "max_upload_mb": 200},
}


def default_data_dir() -> Path:
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "reading-highlight"
    base = os.environ.get("XDG_DATA_HOME")
    return (Path(base) if base else Path.home() / ".local" / "share") / "reading-highlight"


def data_root() -> Path:
    env = os.environ.get("RHL_DATA")
    if env:
        return Path(env).expanduser()
    repo_data = _REPO / "data"
    if (_REPO / "pyproject.toml").exists() and (repo_data.exists() or repo_data.is_symlink()):
        return repo_data
    return default_data_dir()


def chapters_dir() -> Path:
    return data_root() / "chapters"


def runs_dir() -> Path:
    return data_root() / "runs"


def require_data_root() -> Path:
    """確認資料位置存在且可寫。外接碟沒接時，捷徑會指向不存在的地方，這裡會講清楚。"""
    root = data_root()
    if not root.exists():
        target = os.readlink(root) if root.is_symlink() else None
        hint = f"（捷徑指向 {target}，外接碟可能沒接上）" if target else ""
        raise FileNotFoundError(f"找不到資料位置 {root}{hint}")
    if not os.access(root, os.W_OK):
        raise PermissionError(f"資料位置不能寫入：{root}")
    return root


def user_config_path() -> Path:
    env = os.environ.get("RHL_CONFIG")
    return Path(env).expanduser() if env else Path.home() / ".config" / "reading-highlight" / "config.json"


def _read_json(p: Path) -> dict:
    try:
        d = json.loads(p.read_text("utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _merge(base: dict, over: dict) -> dict:
    out = dict(base)
    for k, v in over.items():
        out[k] = _merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def local_config() -> dict:
    """設定檔裡實際寫的東西（兩份合併，不含預設值）。沒有就是空的。"""
    return _merge(_read_json(user_config_path()), _read_json(data_root() / "config.json"))


def load_config() -> dict:
    """完整的設定：預設值＋設定檔。"""
    return _merge(copy.deepcopy(DEFAULTS), local_config())


def save_config(changes: dict) -> None:
    """改設定，寫回資料位置的 config.json（只寫改到的鍵）。"""
    p = data_root() / "config.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps(_merge(_read_json(p), changes), ensure_ascii=False, indent=2) + "\n", "utf-8")
    tmp.replace(p)


def status_push_target() -> str | None:
    """工作進度要同步到哪裡（rsync 目的地，例如「主機:資料夾/runs/」）。

    環境變數 RHL_STATUS_PUSH 優先，其次是設定檔的 status_push；都沒有就不同步。
    """
    return os.environ.get("RHL_STATUS_PUSH") or local_config().get("status_push") or None
