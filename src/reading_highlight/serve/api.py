"""給外掛用的本機 API（定義 2-9）。JSON 進、JSON 出；同樣的輸入會用快取。

- POST /v1/mark    {"title", "text"}                     → 每個片語的起訖、各種分數、標示級別
- POST /v1/answer  {"question", "reasoning", "answer"}   → 只回傳回答的部分；沒給 reasoning 時標 "approximate"
- GET  /v1/models  已校正、可以用的模型

位置是輸入文字裡的字元編號（以 Unicode 字為單位）；JavaScript 的外掛加 "offsets": "utf16"。
每一行當一段，「# 」開頭或像章名的短行當標題。
"""

from __future__ import annotations

import gzip
import hashlib
import json
import re
import time

import numpy as np

from ..extract.txt import looks_like_heading
from ..i18n import RhlError
from ..mark import MARK_SCHEMA
from ..mark.labels import DEFAULTS, check_settings, labels, scores
from ..mark.lang import check_language, for_analysis
from ..mark.render import _pct_ints, compact_unit, make_page, page_html, page_unit
from ..mark.strategies import METHODS
from ..mark.worker import write_json
from ..model import catalog
from ..score.aggregate import percentile

MAX_CHARS = 200_000
MAX_QUESTION = 300           # 問題當查詢用，太長會超過留給查詢的長度
TIMEOUT = 1800
CACHE_KEEP = 300
LABELS = ("none", "bold", "fade1", "fade2")
_MD_HEAD = re.compile(r"^(#{1,6})\s+(?=\S)")


def _blocks(parts: list[tuple[str, str]]) -> tuple[dict, list[int], list[str]]:
    """[(哪一部分, 文字)] → text.json、每個區塊在原文的起點、每個區塊屬於哪一部分。區塊的字和原文完全相同。"""
    blocks, origin, owner, pos = [], [], [], 0
    for part, text in parts:
        at = 0
        for line in text.split("\n"):
            body = line.strip()
            if body:
                lead = len(line) - len(line.lstrip())
                m = _MD_HEAD.match(body)
                skip = m.end() if m else 0
                body = body[skip:]
                kind = "heading" if m or looks_like_heading(body) else "para"
                if blocks:
                    pos += 1
                blocks.append({"id": len(blocks), "kind": kind, "level": len(m.group(1)) if m else 1 if kind == "heading" else 0,
                               "text": body, "char_start": pos, "char_end": pos + len(body)})
                origin.append(at + lead + skip)
                owner.append(part)
                pos += len(body)
            at += len(line) + 1
    return {"blocks": blocks, "full_text": "\n".join(b["text"] for b in blocks)}, origin, owner


def _field(body: dict, name: str, required: bool = True, limit: int = MAX_CHARS) -> str:
    v = body.get(name)
    if v is None and not required:
        return ""
    if not isinstance(v, str) or (required and not v.strip()):
        raise RhlError("missing_field", field=name)
    if len(v) > limit:
        raise RhlError("text_too_long", 413, field=name, max=limit)
    return v


def handle(app, kind: str, body: dict) -> dict:
    """/v1/mark、/v1/answer 共用。"""
    if not isinstance(body, dict):
        raise RhlError("bad_json")
    if kind == "mark":
        title, text = _field(body, "title", limit=500), _field(body, "text")
        parts, want = [("text", text)], "text"
    else:
        question, answer = _field(body, "question"), _field(body, "answer")
        reasoning = _field(body, "reasoning", required=False)
        title = " ".join(question.split())[:MAX_QUESTION]
        parts, want = [("reasoning", reasoning), ("answer", answer)], "answer"
        text = answer
    settings = body.get("settings") or {}
    if not isinstance(settings, dict):
        raise RhlError("missing_field", field="settings")
    methods = [k for k, m in METHODS.items() if not m.get("extra")]
    S = check_settings({**DEFAULTS, **settings}, methods)
    model = body.get("model") or app.config()["model"]
    if model != app.config()["model"] and not (catalog.find(model) and catalog.installed(model)):
        raise RhlError("model_missing", model=str(model)[:80])
    tj, origin, owner = _blocks(parts)
    if not any(b["kind"] == "para" and o == want for b, o in zip(tj["blocks"], owner)):
        for b, o in zip(tj["blocks"], owner):        # 整份都像標題（很短的回答）：當成內文
            b["kind"], b["level"] = ("para", 0) if o == want else (b["kind"], b["level"])
    lang = check_language(text)
    app.setup.check_doc(lang)
    tj.update(book_title=title, chapter_title="", ancestors=[])
    key = hashlib.sha256(json.dumps([MARK_SCHEMA, kind, model, title, lang, parts], ensure_ascii=False).encode()).hexdigest()[:24]
    compact, cached = _cached(app, key), True
    if compact is None:
        cached = False
        opts = {"with": [], "model": model, "local_only": True, **({"lang": "en"} if lang == "en" else {})}
        r = app.jobs.run_now({"book_title": title, "units": [for_analysis(tj, lang)], "options": opts}, title, TIMEOUT)[0]
        compact = _only(r, {b["id"] for b, o in zip(tj["blocks"], owner) if o == want})
        _store(app, key, compact)
    out = _segments(tj, origin, compact, S, text, body.get("offsets") == "utf16")
    res = {"model": model, "lang": lang, "cached": cached, "settings": S, "segments": out}
    if kind == "answer":
        res["approximate"] = not reasoning.strip()          # 2-10：拿不到推理文字時只是近似
    if body.get("html"):
        res["html"] = _html(title, tj, owner, want, compact, S, model, lang)
    return res


def _only(r: dict, ids: set[int]) -> dict:
    """只留某些區塊的單位，並在這些單位之間重排百分位（回答不和推理過程的字比高低）。"""
    c = compact_unit(r)
    if ids >= {b for b in r["levels"]["phrase"]["block"]}:
        return c
    for name, L in c["lv"].items():
        keep = [i for i, b in enumerate(L["b"]) if b in ids]
        raw = r["levels"][name]
        content = np.array([bool(L["c"][i]) for i in keep], dtype=bool)
        for k in L["p"]:
            v = np.array([np.nan if raw["raw"][k][i] is None else raw["raw"][k][i] for i in keep], dtype=float)
            p = percentile(v, content)
            L["p"][k] = _pct_ints([None if not np.isfinite(x) else float(x) for x in p])
        for k in ("s", "e", "b", "n", "c"):
            L[k] = [L[k][i] for i in keep]
    return c


def _segments(tj: dict, origin: list[int], compact: dict, S: dict, text: str, utf16: bool) -> list[dict]:
    if S["level"] not in compact["lv"]:
        raise RhlError("no_level", level=S["level"], have="、".join(compact["lv"]))
    L = compact["lv"][S["level"]]
    lab, sc = labels(L, S), scores(L, S)
    shift = None
    if utf16:
        shift = [0]
        for c in text:
            shift.append(shift[-1] + (2 if ord(c) > 0xFFFF else 1))
    out = []
    for i in range(len(L["s"])):
        if not L["c"][i]:
            continue
        b = L["b"][i]
        a = origin[b] + L["s"][i] - tj["blocks"][b]["char_start"]
        e = a + L["e"][i] - L["s"][i]
        out.append({"start": shift[a] if shift else a, "end": shift[e] if shift else e, "text": text[a:e], "level": LABELS[lab[i]],
                    "score": round(sc[i] / 1000, 4) if sc[i] >= 0 else None,
                    "scores": {k: (v[i] / 1000 if v[i] >= 0 else None) for k, v in L["p"].items()}})
    return out


def _html(title, tj, owner, want, compact, S, model, lang) -> str:
    keep = {b["id"]: n for n, b in enumerate(b for b, o in zip(tj["blocks"], owner) if o == want)}
    blocks = [b for b in tj["blocks"] if b["id"] in keep]
    first = blocks[0]["char_start"]
    lv = {}
    for name, L in compact["lv"].items():
        lv[name] = {**L, "b": [keep[b] for b in L["b"]], "s": [x - first for x in L["s"]], "e": [x - first for x in L["e"]]}
    page = page_unit("", [], {"blocks": blocks}, {**compact, "lv": lv})
    return page_html(make_page(title, [page], source_name="API", key="api", model=model, lang=lang, settings=S))


def _dir(app):
    return app.lib.require() / "api-cache"


def _cached(app, key: str):
    p = _dir(app) / f"{key}.json.gz"
    try:
        with gzip.open(p, "rt", encoding="utf-8") as f:
            c = json.load(f)
        p.touch()
        return c
    except (OSError, ValueError, EOFError):
        return None


def _store(app, key: str, compact: dict) -> None:
    d = _dir(app)
    d.mkdir(exist_ok=True)
    write_json(d / f"{key}.json.gz", compact)
    old = sorted(d.glob("*.json.gz"), key=lambda p: p.stat().st_mtime)
    for p in old[:-CACHE_KEEP]:
        p.unlink(missing_ok=True)


def models(app) -> dict:
    cur = app.config()["model"]
    here = app.config()["backend"] == "local"
    out = [{"id": m["id"], "license": m["license"], "commercial_use": m["commercial"], "bytes": m["bytes"],
            "memory_gb": m["memory_gb"], "calibrated": True, "installed": catalog.installed(m["id"]) if here else None,
            "current": m["id"] == cur} for m in catalog.MODELS]
    if not catalog.find(cur):
        out.append({"id": cur, "calibrated": False, "installed": catalog.installed(cur) if here else None, "current": True})
    return {"models": out, "time": int(time.time())}
