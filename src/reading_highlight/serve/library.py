"""書庫：每份文件一個資料夾，結果一章一個檔。

    <資料位置>/library/<文件代號>/source.epub、doc.json、exports/
    <資料位置>/units/<前兩碼>/<單位代號>.json.gz

- 文件代號＝檔案內容的雜湊：同一本書重複上傳是同一份；同名但內容不同是兩份。
- 單位代號＝「送進模型的文字＋所有會影響分數的選項」的雜湊：同一本書加選其他章、
  換讀者目標再換回來，算過的都不用重算。
- 結果組（variant）：同一份文件用不同選項（讀者目標、多算的方法…）算出來的結果並存，可以切換。
"""

from __future__ import annotations

import datetime as _dt
import gzip
import hashlib
import json
import os
import re
import shutil
import threading
import unicodedata
import uuid
from collections import OrderedDict
from pathlib import Path

from .. import paths
from ..i18n import RhlError
from ..mark import MARK_SCHEMA
from ..mark.labels import DEFAULTS, check_settings
from ..mark.lang import SUPPORTED, check_language, for_analysis
from ..mark.render import compact_unit, make_page, page_unit
from ..mark.strategies import EXTRA_METHODS, METHODS
from ..mark.units import split_units, unit_text
from ..mark.worker import write_json
from ..score.signals_text import GOAL_MAX_CHARS

DOC_SCHEMA = 1
MIN_FREE = 50 * 2**20
_ID = re.compile(r"^[0-9a-f]{16}$")


def now() -> str:
    return _dt.datetime.now().astimezone().isoformat(timespec="seconds")


def safe_name(s: str, max_bytes: int = 150) -> str:
    """使用者給的名字 → 可以當檔名的字：拿掉路徑符號、控制字元，太長就截短。"""
    s = unicodedata.normalize("NFC", s or "")
    s = "".join("_" if c in '/\\:*?"<>|' or unicodedata.category(c) in ("Cc", "Cf", "Cs") else c for c in s)
    s = re.sub(r"\s+", " ", s).strip(" .")
    while len(s.encode("utf-8")) > max_bytes:
        s = s[:-1]
    return s.strip(" .") or "document"


def clean_title(s: str | None) -> str:
    return " ".join((s or "").split())[:200]


class Library:
    def __init__(self, root: Path | None = None):
        self._root = root
        self.lock = threading.RLock()
        self.changed = threading.Condition()
        self.rev = 1
        self._parsed: OrderedDict[str, tuple] = OrderedDict()

    # ------------------------------------------------------------ 位置

    @property
    def root(self) -> Path:
        return self._root or paths.data_root()

    def available(self) -> bool:
        """資料位置在不在、能不能寫（外接碟可能沒接）。系統慣用的位置第一次用時自動建立。"""
        r = self.root
        try:
            if not r.exists():
                if r != paths.default_data_dir() and not os.environ.get("RHL_DATA_CREATE"):
                    return False
                r.mkdir(parents=True, exist_ok=True)
            return os.access(r, os.W_OK)
        except OSError:
            return False

    def require(self) -> Path:
        if not self.available():
            raise RhlError("storage_missing", 503, path=str(self.root))
        return self.root

    def touch(self) -> None:
        """有東西變了，叫醒正在等更新的網頁。"""
        with self.changed:
            self.rev += 1
            self.changed.notify_all()

    def doc_dir(self, doc_id: str) -> Path:
        if not _ID.match(doc_id or ""):
            raise RhlError("no_doc", 404)
        return self.root / "library" / doc_id

    def check_space(self, need: int = 0) -> None:
        if shutil.disk_usage(self.require()).free < need + MIN_FREE:
            raise RhlError("disk_full", 507)

    # ------------------------------------------------------------ 加入文件

    def incoming(self) -> Path:
        d = self.require() / "incoming"
        d.mkdir(exist_ok=True)
        return d / uuid.uuid4().hex

    def add_file(self, tmp: Path, name: str, title: str = "") -> tuple[dict, bool]:
        """收下一個上傳好的檔（會搬走）。回傳 (文件, 是不是本來就有)。讀不了就丟錯、檔案刪掉。
        title：貼上的文字自己給的標題；同一段文字換標題算另一份。"""
        from ..extract.chapters import load

        try:
            name = clean_title(name.replace("\\", "/").split("/")[-1]) or "document"
            h = hashlib.sha256(title.encode())
            with open(tmp, "rb") as f:
                while chunk := f.read(1 << 20):
                    h.update(chunk)
            doc_id = h.hexdigest()[:16]
            with self.lock:
                old = self.get(doc_id, missing_ok=True)
                if old:
                    return old, True
            suffixed = tmp.with_name(tmp.name + (Path(name).suffix.lower()[:10] or ".txt"))
            tmp.replace(suffixed)
            tmp = suffixed
            parsed = load(tmp, name)
            return self._store(doc_id, tmp, name, parsed, title), False
        finally:
            tmp.unlink(missing_ok=True)

    def add_text(self, title: str, text: str) -> tuple[dict, bool]:
        """直接貼上的文字：一定要給標題（沒有標題就沒有查詢，標示會很差）。"""
        title = clean_title(title)
        if not text.strip():
            raise RhlError("empty_text")
        if not title:
            raise RhlError("need_title")
        tmp = self.incoming()
        self.check_space(len(text) * 4)
        looks_md = bool(re.search(r"^#{1,6} \S", text, re.M))      # 有「# 標題」就照 Markdown 讀
        tmp.write_text(text, "utf-8")
        return self.add_file(tmp, safe_name(title) + (".md" if looks_md else ".txt"), title)

    def _store(self, doc_id: str, tmp: Path, name: str, parsed, title: str = "") -> dict:
        sample = "".join(b.text for b in parsed.blocks if b.kind == "para")
        lang = check_language(sample)
        units = split_units(parsed)
        doc = {
            "schema": DOC_SCHEMA, "id": doc_id, "name": name, "title": title or clean_title(parsed.title) or Path(name).stem,
            "format": parsed.source_format, "lang": lang, "size": tmp.stat().st_size, "added": now(),
            "has_headings": any(b.kind == "heading" for b in parsed.blocks),
            "units": [{"i": u.index, "title": u.title, "anc": u.ancestors, "chars": u.chars, "paras": u.paragraphs}
                      for u in units],
            "settings": {}, "variants": {},
        }
        with self.lock:
            old = self.get(doc_id, missing_ok=True)      # 兩邊同時上傳同一本
            if old:
                return old
            self.check_space(doc["size"])
            staging = self.root / "incoming" / f"{doc_id}-{uuid.uuid4().hex[:6]}"
            (staging / "exports").mkdir(parents=True)
            tmp.replace(staging / f"source.{parsed.source_format}")
            write_json(staging / "doc.json", doc)
            final = self.doc_dir(doc_id)
            final.parent.mkdir(exist_ok=True)
            if final.exists():
                shutil.rmtree(final)                     # 沒有 doc.json 的半套資料夾
            staging.replace(final)                       # 一次到位：不會留下半份文件
            self._parsed[doc_id] = (parsed, units)
        self.touch()
        return doc

    # ------------------------------------------------------------ 讀、改、刪

    def get(self, doc_id: str, missing_ok: bool = False) -> dict | None:
        p = self.doc_dir(doc_id) / "doc.json"
        try:
            return json.loads(p.read_text("utf-8"))
        except (OSError, ValueError):
            if missing_ok:
                return None
            self.require()
            raise RhlError("no_doc", 404) from None

    def all(self) -> list[dict]:
        out = []
        for p in (self.root / "library").glob("*/doc.json"):
            try:
                out.append(json.loads(p.read_text("utf-8")))
            except (OSError, ValueError):
                continue
        return sorted(out, key=lambda d: d.get("added", ""), reverse=True)

    def save(self, doc: dict) -> None:
        write_json(self.doc_dir(doc["id"]) / "doc.json", doc)
        self.touch()

    def update(self, doc_id: str, *, title: str | None = None, name: str | None = None, lang: str | None = None,
               settings: dict | None = None, opened: str | None = None) -> dict:
        with self.lock:
            doc = self.get(doc_id)
            if title is not None:
                if not clean_title(title):
                    raise RhlError("need_title")
                doc["title"] = clean_title(title)
            if name is not None:
                doc["name"] = name
            if lang is not None:
                if lang not in SUPPORTED:
                    raise RhlError("bad_request", detail="lang")
                doc["lang"] = lang
            if settings is not None:
                doc["settings"] = check_settings(settings, list(METHODS))
            if opened is not None and opened in doc["variants"]:
                doc["opened"] = opened
            self.save(doc)
            return doc

    def delete(self, doc_id: str) -> None:
        """原檔、匯出檔、分數快取一起清掉（別的文件還在用的快取留著）。佇列裡的工作由呼叫的人先取消。"""
        with self.lock:
            doc = self.get(doc_id)
            mine = {k for v in doc["variants"].values() for k in v["units"].values()}
            others = {k for d in self.all() if d["id"] != doc_id for v in d["variants"].values() for k in v["units"].values()}
            trash = self.root / "incoming" / f"del-{uuid.uuid4().hex}"
            trash.parent.mkdir(exist_ok=True)
            self.doc_dir(doc_id).replace(trash)          # 先改名再刪：刪到一半斷電也不會剩半份
            shutil.rmtree(trash, ignore_errors=True)
            for k in mine - others:
                self.unit_path(k).unlink(missing_ok=True)
            self._parsed.pop(doc_id, None)
        self.touch()

    def parsed(self, doc: dict):
        """(抽好的文件, 單位)。最近幾份留在記憶體。"""
        from ..extract.chapters import load

        with self.lock:
            hit = self._parsed.get(doc["id"])
            if hit:
                self._parsed.move_to_end(doc["id"])
                return hit
        parsed = load(self.source(doc), doc["name"])
        hit = (parsed, split_units(parsed))
        with self.lock:
            self._parsed[doc["id"]] = hit
            while len(self._parsed) > 4:
                self._parsed.popitem(last=False)
        return hit

    def source(self, doc: dict) -> Path:
        return self.doc_dir(doc["id"]) / f"source.{doc['format']}"

    # ------------------------------------------------------------ 結果組與單位

    def options(self, doc: dict, raw: dict, model: str) -> dict:
        """使用者選的處理方式 → 會影響分數的選項（決定是哪一個結果組）。"""
        goal = " ".join(str(raw.get("goal") or "").split())
        if len(goal) > GOAL_MAX_CHARS:
            raise RhlError("goal_too_long", max=GOAL_MAX_CHARS)
        extra = raw.get("with") or []
        if not isinstance(extra, list) or any(x not in EXTRA_METHODS for x in extra):
            raise RhlError("bad_request", detail="with")
        return {"title": doc["title"], "lang": doc["lang"], "goal": goal, "with": sorted(set(extra)),
                "refs": bool(raw.get("refs")), "model": model}

    def variant(self, doc: dict, opts: dict) -> str:
        blob = json.dumps(opts, sort_keys=True, ensure_ascii=False)
        return hashlib.sha256(blob.encode()).hexdigest()[:8]

    def texts(self, doc: dict, opts: dict, indexes: list[int]) -> list[dict]:
        parsed, units = self.parsed(doc)
        return [unit_text(parsed, units[i - 1], book_title=opts["title"], include_references=opts["refs"]) for i in indexes]

    def unit_key(self, text_json: dict, opts: dict) -> str:
        content = {"schema": MARK_SCHEMA, "book": text_json["book_title"], "chapter": text_json["chapter_title"],
                   "blocks": [[b["kind"], b["level"], b["text"]] for b in text_json["blocks"]],
                   **{k: opts[k] for k in ("lang", "goal", "with", "model")}}
        return hashlib.sha256(json.dumps(content, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:24]

    def current_key(self, doc_id: str, vid: str, index: int) -> str | None:
        """這一章現在應該是哪個 key；文件或結果組已經不在就是 None。"""
        with self.lock:
            doc = self.get(doc_id, missing_ok=True)
            if not doc or vid not in doc["variants"]:
                return None
            opts = doc["variants"][vid]["opts"]
            return self.unit_key(self.texts(doc, opts, [index])[0], opts)

    def unit_path(self, key: str) -> Path:
        return self.root / "units" / key[:2] / f"{key}.json.gz"

    def load_unit(self, key: str) -> dict | None:
        try:
            with gzip.open(self.unit_path(key), "rt", encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError, EOFError):
            return None

    def store_unit(self, doc_id: str, vid: str, index: int, key: str, result: dict | None) -> bool:
        """存一章的結果並登記到結果組。文件在這期間被刪掉就不存。"""
        with self.lock:
            doc = self.get(doc_id, missing_ok=True)
            if not doc or vid not in doc["variants"]:
                return False
            if result is not None:
                p = self.unit_path(key)
                p.parent.mkdir(parents=True, exist_ok=True)
                write_json(p, compact_unit(result))
            doc["variants"][vid]["units"][str(index)] = key
            self.save(doc)
            return True

    def plan(self, doc_id: str, raw: dict, indexes: list[int], model: str) -> tuple[str, list[int]]:
        """登記結果組，回傳 (結果組, 還沒算的單位)。快取裡已經有的直接掛上去。"""
        with self.lock:
            doc = self.get(doc_id)
            n = len(doc["units"])
            idx = sorted({i for i in indexes if isinstance(i, int) and not isinstance(i, bool)})
            if not idx or idx[0] < 1 or idx[-1] > n:
                raise RhlError("no_units", n=n)
            opts = self.options(doc, raw, model)
            vid = self.variant(doc, opts)
            v = doc["variants"].setdefault(vid, {"opts": opts, "created": now(), "units": {}})
            missing = []
            for i, tj in zip(idx, self.texts(doc, opts, idx)):
                k = self.unit_key(tj, opts)
                if v["units"].get(str(i)) == k and self.unit_path(k).exists():
                    continue
                if self.unit_path(k).exists():
                    v["units"][str(i)] = k
                else:
                    v["units"].pop(str(i), None)
                    missing.append(i)
            doc["opened"] = vid
            self.save(doc)
            return vid, missing

    def drop_empty_variant(self, doc_id: str, vid: str) -> None:
        """取消或失敗、一章都沒算出來的結果組不留。"""
        with self.lock:
            doc = self.get(doc_id, missing_ok=True)
            if doc and vid in doc["variants"] and not doc["variants"][vid]["units"]:
                del doc["variants"][vid]
                if doc.get("opened") == vid:
                    doc["opened"] = next(iter(doc["variants"]), None)
                self.save(doc)

    def analysis_input(self, doc: dict, opts: dict, indexes: list[int]) -> dict:
        """給 worker 的輸入。簡體在這裡轉成繁體分析，存下來的位置照樣適用原文。"""
        from ..mark.lang import to_traditional

        texts = [for_analysis(tj, opts["lang"]) for tj in self.texts(doc, opts, indexes)]
        hans = opts["lang"] == "zh-hans"
        return {"book_title": opts["title"], "units": texts,
                "options": {"with": opts["with"], "model": opts["model"], "local_only": True,
                            **({"goal": to_traditional(opts["goal"]) if hans else opts["goal"]} if opts["goal"] else {}),
                            **({"lang": "en"} if opts["lang"] == "en" else {})}}

    # ------------------------------------------------------------ 閱讀頁

    def pick_variant(self, doc: dict, vid: str | None) -> str:
        for v in (vid, doc.get("opened")):
            if v and doc["variants"].get(v, {}).get("units"):
                return v
        for v, x in doc["variants"].items():
            if x["units"]:
                return v
        raise RhlError("nothing_done", 409)

    def page(self, doc: dict, vid: str, app: dict | None = None, settings: dict | None = None) -> dict:
        v = doc["variants"][vid]
        _, units = self.parsed(doc)
        idx = sorted(int(i) for i in v["units"])
        pages = []
        for i, tj in zip(idx, self.texts(doc, v["opts"], idx)):
            c = self.load_unit(v["units"][str(i)])
            if c is None:
                continue                     # 快取檔不見了（被手動刪掉）：當作還沒算
            pages.append(page_unit(units[i - 1].title, units[i - 1].ancestors, tj, c, index=i))
        if not pages:
            raise RhlError("nothing_done", 409)
        return make_page(v["opts"]["title"], pages, source_name=doc["name"], key=f"{doc['id']}-{vid}",
                         model=v["opts"]["model"], lang=doc["lang"], app=app, goal=v["opts"]["goal"],
                         settings=settings if settings is not None else {**DEFAULTS, **doc["settings"]})
