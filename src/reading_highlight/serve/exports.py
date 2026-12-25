"""匯出：epub（改原書的複本）、單一網頁、一次多個版本；放上書櫃。

標示位置和閱讀頁完全相同：兩邊吃同一份百分位、同一套規則（labels.py 和 page.js 逐項對照測試）。
"""

from __future__ import annotations

import hashlib
import json
import shlex
import shutil
import subprocess
import zipfile
from pathlib import Path

from ..i18n import RhlError, t
from ..mark import MARK_SCHEMA
from ..mark.epub_out import mark_epub
from ..mark.labels import DEFAULTS, check_settings
from ..mark.render import page_html
from .library import Library, safe_name

# 現成的版本（定義 13-2、13-6）：1 是基準，其他每個只改一件事。名稱在 i18n 的 preset.<代號>
PRESETS: dict[str, dict] = {
    "standard": {},
    "vphrase": {"level": "vphrase"},
    "sentence": {"level": "sentence"},
    "bold": {"fade": 0},
    "fade": {"bold": 0, "fade": 25},
    "title": {"method": "icr_sel"},
    "merged": {"merge": 10},
}


def version_settings(doc: dict, v) -> tuple[str, dict]:
    """一個版本：現成的代號，或 {"name", "settings"}（目前畫面上的設定）。回傳 (名稱, 設定)。"""
    if isinstance(v, str):
        if v not in PRESETS:
            raise RhlError("bad_request", detail="version")
        return f"{list(PRESETS).index(v) + 1} {t('preset.' + v)}", {**DEFAULTS, **PRESETS[v]}
    if not isinstance(v, dict):
        raise RhlError("bad_request", detail="version")
    return safe_name(str(v.get("name") or t("export.current")), 60), {**DEFAULTS, **doc["settings"], **(v.get("settings") or {})}


def export(lib: Library, doc: dict, vid: str, fmt: str, settings: dict, label: str = "", ui: str | None = None) -> tuple[Path, str, dict]:
    """做一個檔案，回傳 (檔案, 給使用者看的檔名, 統計)。同樣的內容做過就直接用。"""
    if fmt not in ("epub", "html"):
        raise RhlError("bad_request", detail="format")
    if fmt == "epub" and doc["format"] != "epub":
        raise RhlError("epub_needs_epub")
    v = doc["variants"][vid]
    page = lib.page(doc, vid)
    S = check_settings(settings, [m["id"] for m in page["methods"]])
    if S["level"] not in page["units"][0]["lv"]:
        raise RhlError("no_level", level=S["level"], have="、".join(page["units"][0]["lv"]))
    sig = json.dumps([MARK_SCHEMA, fmt, vid, sorted(v["units"].items()), S, ui if fmt == "html" else ""], sort_keys=True)
    folder = lib.doc_dir(doc["id"]) / "exports"
    folder.mkdir(exist_ok=True)
    out = folder / f"{hashlib.sha256(sig.encode()).hexdigest()[:16]}.{fmt}"
    stem = safe_name(Path(doc["name"]).stem if doc["format"] == "epub" else doc["title"])
    name = f"{stem}{' ' + label if label else t('export.suffix')}.{fmt}"
    if fmt == "html":
        lib.check_space()
        page["settings"] = S
        tmp = out.with_name(out.name + ".tmp")
        tmp.write_text(page_html(page, ui), "utf-8")
        tmp.replace(out)
        return out, name, {}
    info = out.with_suffix(".json")
    if out.exists() and info.exists():
        return out, name, json.loads(info.read_text("utf-8"))
    lib.check_space(doc["size"] * 2)
    parsed, units = lib.parsed(doc)
    stats = mark_epub(lib.source(doc), out, parsed, [units[u["i"] - 1] for u in page["units"]], page["units"], S)
    info.write_text(json.dumps(stats, ensure_ascii=False), "utf-8")
    return out, name, stats


def bundle(lib: Library, doc: dict, files: list[tuple[Path, str]]) -> tuple[Path, str]:
    """好幾個版本 → 一個 zip。"""
    out = lib.doc_dir(doc["id"]) / "exports" / "versions.zip"
    lib.check_space(sum(p.stat().st_size for p, _ in files))
    tmp = out.with_name(out.name + ".tmp")
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_STORED) as z:
        for p, name in files:
            z.write(p, name)
    tmp.replace(out)
    return out, f"{safe_name(Path(doc['name']).stem)}{t('export.zip_suffix')}.zip"


# ---------------------------------------------------------------- 書櫃

def shelf_target(cfg: dict) -> str:
    return ((cfg.get("shelf") or {}).get("target") or "").strip()


def put_on_shelf(cfg: dict, book: str, files: list[tuple[Path, str]]) -> list[str]:
    """放進書櫃：一本書一個資料夾，裡面是各版本（定義 13-4）。只新增或更新自己的檔，不碰別的。"""
    target = shelf_target(cfg)
    if not target:
        raise RhlError("no_shelf")
    folder = safe_name(book) if book else "."       # 命令列的 --shelf 直接放在最上層（定義 8-3）
    host, sep, path = target.partition(":")
    names = [safe_name(n, 200) for _, n in files]
    if not sep or "/" in host:                      # 這台電腦的資料夾
        base = Path(target).expanduser()
        if not base.is_dir():
            raise RhlError("shelf_missing", 503, path=str(base))
        d = base / folder
        d.mkdir(exist_ok=True)
        for (src, _), n in zip(files, names):
            tmp = d / f".{n}.tmp"
            shutil.copyfile(src, tmp)
            tmp.replace(d / n)
        return names
    if host.startswith("-"):
        raise RhlError("no_shelf")
    dest = path.rstrip("/") + (f"/{folder}" if book else "")
    opts = ["-o", "BatchMode=yes", "-o", "ConnectTimeout=10"]
    try:
        # 書櫃的上層一定要先存在：外接碟沒掛上時不能在空的掛載點底下生出資料夾
        p = subprocess.run(["ssh", *opts, host, f"test -d {shlex.quote(path)} && mkdir -p {shlex.quote(dest)}"],
                           capture_output=True, text=True, timeout=30)
        if p.returncode == 0:
            for (src, _), n in zip(files, names):
                p = subprocess.run(["scp", "-q", *opts, str(src), f"{host}:{dest}/{n}"], capture_output=True, text=True, timeout=600)
                if p.returncode:
                    break
    except (OSError, subprocess.TimeoutExpired) as e:
        raise RhlError("shelf_missing", 503, path=target, detail=str(e)[:200]) from None
    if p.returncode:
        raise RhlError("shelf_missing", 503, path=target, detail=p.stderr.strip()[-200:])
    return names
