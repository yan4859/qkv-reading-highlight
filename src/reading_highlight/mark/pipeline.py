"""命令列的整個流程：rhl mark 書.epub（定義 7-1～7-8）、rhl epub 書.epub（定義 8-1～8-3）。

讀文件 → 偵測語言 → 列出認到的單位給你確認 → （有快取就沿用）跑模型（這台或別台，看設定檔）→ 存分數 → 產生網頁或 epub。
"""

from __future__ import annotations

import datetime as _dt
import gzip
import hashlib
import json
import os
import shlex
import sys
from pathlib import Path

from . import MARK_SCHEMA
from ..i18n import t
from .lang import check_language, for_analysis, to_traditional
from .strategies import EXTRA_METHODS
from .units import parse_selection, split_units, unit_text


def cache_key(file_sha: str, opts: dict) -> str:
    blob = json.dumps({"schema": MARK_SCHEMA, "file": file_sha, **opts}, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(blob.encode()).hexdigest()[:20]


def storage_dirs() -> tuple[Path | None, Path]:
    """(資料位置裡的 marks 或 None, 暫存位置)。資料碟沒接時分數先放暫存位置（7-8 的詮釋）。"""
    from ..paths import data_root, default_data_dir

    base = Path.home() / "Library" / "Caches" if sys.platform == "darwin" else \
        Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    fallback = base / "reading-highlight" / "marks"
    root = data_root()
    try:
        if not root.exists() and root == default_data_dir():
            root.mkdir(parents=True)
        if root.exists() and os.access(root, os.W_OK):
            return root / "marks", fallback
    except OSError:
        pass
    return None, fallback


def find_cached(key: str) -> Path | None:
    ssd, local = storage_dirs()
    for base in (ssd, local):
        if base and (base / key / "result.json.gz").exists():
            return base / key
    return None


def save_result(key: str, inp: dict, res: dict, manifest: dict) -> tuple[Path, bool]:
    """存進資料位置（碟沒接就存暫存位置），回傳 (資料夾, 是否存進資料位置)。"""
    ssd, local = storage_dirs()
    base = ssd or local
    d = base / key
    d.mkdir(parents=True, exist_ok=True)
    with gzip.open(d / "input.json.gz", "wt", encoding="utf-8") as f:
        json.dump(inp, f, ensure_ascii=False)
    with gzip.open(d / "result.json.gz", "wt", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, separators=(",", ":"))
    (d / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), "utf-8")
    return d, ssd is not None


def load_cached(d: Path) -> tuple[dict, dict]:
    with gzip.open(d / "input.json.gz", "rt", encoding="utf-8") as f:
        inp = json.load(f)
    with gzip.open(d / "result.json.gz", "rt", encoding="utf-8") as f:
        res = json.load(f)
    return inp, res


def mark(path: str | Path, *, chapters: str | None = None, title: str | None = None,
         with_methods: list[str] | None = None, include_references: bool = False, host: str | None = None,
         out: str | Path | None = None, yes: bool = False, force: bool = False, list_only: bool = False,
         epub: dict | None = None, shelf: bool = False, goal: str = "", lang: str | None = None,
         log=print, ask=input) -> Path | None:
    """epub 是標示設定（labels.DEFAULTS 的鍵）時輸出 epub，否則輸出網頁。host：這次改送到這台（ssh）。"""
    from ..extract.chapters import load
    from ..paths import DEFAULTS, load_config
    from ..store import sha256_file
    from .engine import run_all
    from .render import render_html

    path = Path(path).expanduser().resolve()
    if not path.is_file():
        raise FileNotFoundError(t("err.no_file", path=str(path)))
    doc = load(path)
    lang = check_language("".join(b.text for b in doc.blocks if b.kind == "para"), lang)
    units = split_units(doc)
    if not units:
        log(t("err.empty_text"))
        return None
    book_title = title or doc.title
    has_headings = any(b.kind == "heading" for b in doc.blocks)
    log(t("cli.found", title=book_title, format=doc.source_format, n=len(units)))
    for u in units:
        name = {"": t("unit.whole"), "（開頭）": t("unit.front")}.get(u.title, u.title)
        anc = "／".join(u.ancestors)
        log(t("cli.unit", i=f"{u.index:>3}", name=name + (f"（{anc}）" if anc else ""), chars=u.chars, paras=u.paragraphs))
    if not has_headings:
        log(t("cli.no_headings", title=book_title))
    if list_only:
        return None
    if epub is not None and doc.source_format != "epub":
        log(t("err.epub_needs_epub"))
        return None
    picked = parse_selection(chapters, len(units))
    chosen = [units[i - 1] for i in picked]
    log(t("cli.will_do", n=len(chosen), chars=sum(u.chars for u in chosen)))

    cfg = load_config()
    if host:
        cfg["backend"], cfg["ssh"]["host"] = "ssh", host
    extra = sorted(set(with_methods or []) & set(EXTRA_METHODS))
    goal = " ".join(goal.split())
    opts = {"units": [[u.start, u.end] for u in chosen], "title": book_title, "with": extra,
            "include_references": include_references,
            # 只有和原本的預設不同時才放進快取代號，以前算過的才會照樣沿用
            **({"goal": goal} if goal else {}), **({"lang": lang} if lang != "zh-hant" else {}),
            **({"model": cfg["model"]} if cfg["model"] != DEFAULTS["model"] else {})}
    file_sha = sha256_file(path)
    key = cache_key(file_sha, opts)
    cached = None if force else find_cached(key)
    if not cached and not yes:            # 算過的不用問：不會動到模型
        ans = ask(t("cli.ask_start")).strip().lower()
        if ans not in ("", "y", "yes", "是", "好"):
            log(t("cli.not_started"))
            return None
    if cached:
        log(t("cli.cached", path=str(cached)))
        inp, res = load_cached(cached)
        saved_dir = cached
    else:
        texts = [unit_text(doc, u, book_title=book_title, include_references=include_references) for u in chosen]
        hans = lang == "zh-hans"
        run_opts = {"with": extra, **({"goal": to_traditional(goal) if hans else goal} if goal else {}),
                    **({"lang": "en"} if lang == "en" else {}),
                    **({"model": cfg["model"]} if cfg["model"] != DEFAULTS["model"] else {})}
        inp = {"book_title": book_title, "units": texts, "options": run_opts}
        sent = {**inp, "units": [for_analysis(tj, lang) for tj in texts],
                "options": {**run_opts, "local_only": True}}
        res = run_all(cfg, sent, t("worker.job_name", title=book_title[:20]), log=log, on_progress=_printer(cfg, log))
        manifest = {"file": path.name, "file_sha256": file_sha, "format": doc.source_format, "options": opts,
                    "unit_titles": [u.title for u in chosen], "created": _dt.datetime.now().isoformat(timespec="seconds"),
                    "schema": MARK_SCHEMA, "model": res.get("model"), "timing": res.get("timing")}
        saved_dir, on_data = save_result(key, inp, res, manifest)
        log(t("cli.saved", path=str(saved_dir)))
        if not on_data:
            log(t("cli.saved_fallback"))

    if epub is not None:
        return _write_epub(path, doc, chosen, inp, res, key, book_title, epub, out, shelf, cfg, log)
    # 網頁上「複製產生 epub 的指令」用的開頭（8-2）：同一份分數要用同樣的範圍和選項
    cmd = ["rhl", "epub", str(path)]
    if chapters:
        cmd += ["--chapters", chapters]
    if title:
        cmd += ["--title", title]
    if extra:
        cmd += ["--with", *extra]
    if include_references:
        cmd += ["--include-references"]
    if goal:
        cmd += ["--goal", goal]
    out_path = Path(out).expanduser() if out else path.with_name(f"{path.stem}{t('export.suffix')}.html")
    html = render_html(book_title, chosen, inp, res, source_name=path.name, key=key, lang=lang,
                       cmd=shlex.join(cmd) if doc.source_format == "epub" else None)
    out_path.write_text(html, "utf-8")
    log(t("cli.wrote_html", path=str(out_path), mb=f"{out_path.stat().st_size / 2**20:.1f}"))
    return out_path


def _printer(cfg: dict, log):
    """本機跑的時候把進度印出來（ssh 後端會直接轉印那邊的記錄檔）。"""
    last = [None]

    def show(p: dict) -> None:
        line = t(f"phase.{p['phase']}", done=p["done"], total=p["total"], item=p.get("item") or "")
        if line != last[0] and cfg["backend"] == "local":
            last[0] = line
            log("  " + line)
    return show


def _write_epub(path: Path, doc, chosen, inp, res, key, book_title, settings, out, shelf, cfg, log) -> Path | None:
    from .epub_out import mark_epub
    from .labels import check_settings
    from .render import page_data

    data = page_data(book_title, chosen, inp, res, source_name=path.name, key=key)
    S = check_settings(settings, [m["id"] for m in data["methods"]])
    out_path = Path(out).expanduser() if out else path.with_name(f"{path.stem}{t('export.suffix')}.epub")
    stats = mark_epub(path, out_path, doc, chosen, data["units"], S)
    log(t("cli.epub_settings", method=t(f"method.{S['method']}.name"), level=t(f"level.{S['level']}"), bold=S["bold"], fade=S["fade"]))
    log(t("cli.epub_stats", bold=stats["bold"], fade1=stats["fade1"], fade2=stats["fade2"], files=stats["files"], spans=stats["spans"]))
    if stats["blocks_unaligned"]:
        log(t("cli.epub_unaligned", n=stats["blocks_unaligned"], ex="；".join(stats["unaligned_examples"])))
    log(t("cli.wrote_epub", path=str(out_path), mb=f"{out_path.stat().st_size / 2**20:.1f}"))
    if shelf:
        from ..serve.exports import put_on_shelf, shelf_target

        if not shelf_target(cfg):
            log(t("err.no_shelf"))
            return out_path
        name = (cfg["shelf"].get("name") or "{stem}.epub").replace("{stem}", path.stem)
        put_on_shelf(cfg, "", [(out_path, name)])
        log(t("cli.on_shelf", path=f"{shelf_target(cfg)}{name}"))
    return out_path
