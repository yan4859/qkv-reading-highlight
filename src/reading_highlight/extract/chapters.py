"""從目錄挑出「正文的章」，以及把一章存成章節資料夾的 text.json。"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from ..store import ChapterStore
from ..i18n import RhlError
from .docx import read_docx
from .epub import read_epub
from .markdown import read_markdown
from .model import SCORED_KINDS, Document, TocEntry, mark_circled_notes, mark_cross_references, mark_references
from .sniff import sniff
from .txt import read_txt

TEXT_SCHEMA = 1
_NUM = r"[0-9０-９一二三四五六七八九十百零〇兩]+"
# 「正文的章」的樣式。序章、前言、推薦序、附錄等不算。
CHAPTER_PATTERNS = [
    re.compile(rf"^第\s*{_NUM}\s*[章篇講讲課课箱回]"),
    re.compile(r"^(chapter|lesson)\s*[0-9ivxlc]+\b", re.I),
    re.compile(r"^[0-9０-９]{1,3}\s*[、.．](?![0-9０-９])\s*\S"),  # 「1.1」這種小節編號不算
    re.compile(r"^[0-9０-９]{1,3}\s+\S"),
]


def load(path: str | Path, name: str | None = None) -> Document:
    """讀一份文件。name：原本的檔名（存檔時改過名字的時候，書名和副檔名照原本的）。

    讀不了的一律丟 RhlError，訊息看得懂；壞掉的檔案不會把程式弄當。"""
    path = Path(path)
    kind = sniff(path)
    try:
        doc = {"epub": read_epub, "docx": read_docx, "md": read_markdown, "txt": read_txt}[kind](path)
    except RhlError:
        raise
    except Exception as e:  # noqa: BLE001 — 檔案內容不可信，解析時什麼例外都可能
        if kind == "epub":
            raise RhlError("bad_epub") from e
        raise RhlError("bad_file", detail=f"{type(e).__name__}") from e
    if name and doc.title == path.stem:
        doc.title = Path(name).stem or doc.title
    if not any(b.kind == "para" for b in doc.blocks):
        raise RhlError("no_text" if kind == "epub" else "empty_text")
    doc.meta["reference_blocks"] = mark_references(doc.blocks) + mark_cross_references(doc.blocks)
    doc.meta["circled_notes"] = mark_circled_notes(doc.blocks)
    return doc


def is_chapter_title(title: str) -> bool:
    return any(p.match(title.strip()) for p in CHAPTER_PATTERNS)


def main_chapters(doc: Document) -> list[TocEntry]:
    """正文的章：在目錄中「符合章節樣式的項目最多」的那一層，且有對應到內文位置的項目。

    例：甲書是 PART → 第 N 章，章在第 2 層；乙書是第 N 箱在第 1 層、1.1 小節在第 2 層，
    因為「第 N 箱」也符合樣式但小節「1.1」不符合，所以挑第 1 層。
    """
    flat = [e for e in doc.flat_toc() if e.block_index is not None]
    by_level: dict[int, list[TocEntry]] = {}
    for e in flat:
        if is_chapter_title(e.title):
            by_level.setdefault(e.level, []).append(e)
    if not by_level:
        return []
    level = max(by_level, key=lambda lv: (len(by_level[lv]), -lv))
    return by_level[level]


def pick_first_and_middle(chapters: list[TocEntry], fits=None) -> list[tuple[TocEntry, str]]:
    """正文第一章＋中段一章（第 (n+1)//2 章，從 1 算起），回傳 (章, 挑選理由)。

    fits(章) 回傳 False 的章（例如超過模型長度上限）不選：
    第一章放不下就往後找第一個放得下的；中段章放不下就改挑最接近中段、放得下的章（距離相同時挑前面的）。
    """
    fits = fits or (lambda e: True)
    n = len(chapters)
    if not n:
        return []
    picked: list[tuple[TocEntry, str]] = []
    first = next((i for i in range(n) if fits(chapters[i])), None)
    if first is not None:
        picked.append((chapters[first], "正文第一章" if first == 0 else f"正文第一章放不下，改用第 {first + 1} 章"))
    mid = (n + 1) // 2 - 1
    order = sorted(range(n), key=lambda i: (abs(i - mid), i))
    cand = next((i for i in order if i != first and fits(chapters[i])), None)
    if cand is not None and n > 1:
        why = f"中段章（第 {mid + 1} 章，共 {n} 章）" if cand == mid else \
            f"中段章第 {mid + 1} 章放不下，改用最接近中段的第 {cand + 1} 章（共 {n} 章）"
        picked.append((chapters[cand], why))
    return picked


@dataclass
class ChapterText:
    book_title: str
    chapter_title: str
    ancestors: list[str]      # 上層目錄（例如 PART 名稱），由外到內
    blocks: list[dict]        # {id, kind, level, text, char_start, char_end}；kind 見 model.SCORED_KINDS
    full_text: str            # 各區塊以換行相接；char_start/char_end 指向這裡
    toc_children: list[dict]  # 這一章底下的目錄項 {title, level, block_id}

    def scored_text(self) -> str:
        """只含會進模型的區塊（標題、段落），以換行相接。"""
        return "\n".join(b["text"] for b in self.blocks if b["kind"] in SCORED_KINDS)

    def to_json(self) -> dict:
        return {
            "schema": TEXT_SCHEMA,
            "book_title": self.book_title,
            "chapter_title": self.chapter_title,
            "ancestors": self.ancestors,
            "toc_children": self.toc_children,
            "blocks": self.blocks,
            "full_text": self.full_text,
            "stats": {
                "chars": len(self.full_text),
                "paragraphs": sum(1 for b in self.blocks if b["kind"] == "para"),
                "headings": sum(1 for b in self.blocks if b["kind"] == "heading"),
                "notes": sum(1 for b in self.blocks if b["kind"] == "note"),
                "references": sum(1 for b in self.blocks if b["kind"] == "reference"),
                "scored_chars": sum(len(b["text"]) for b in self.blocks if b["kind"] in SCORED_KINDS),
            },
        }


def chapter_text(doc: Document, entry: TocEntry) -> ChapterText:
    start, end = doc.entry_span(entry)
    blocks, parts, pos = [], [], 0
    for i, b in enumerate(doc.blocks[start:end]):
        if parts:
            pos += 1  # 換行
        blocks.append({"id": i, "kind": b.kind, "level": b.level, "text": b.text,
                       "char_start": pos, "char_end": pos + len(b.text)})
        parts.append(b.text)
        pos += len(b.text)
    children = []
    for c in entry.walk():
        if c is entry:
            continue
        bid = c.block_index - start if c.block_index is not None and start <= c.block_index < end else None
        children.append({"title": c.title, "level": c.level - entry.level, "block_id": bid})
    return ChapterText(
        book_title=doc.title,
        chapter_title=entry.title,
        ancestors=[a.title for a in doc.ancestors(entry)],
        blocks=blocks,
        full_text="\n".join(parts),
        toc_children=children,
    )


def save_chapter(root: str | Path, chapter_id: str, source_path: str | Path, doc: Document,
                 entry: TocEntry, *, chapter_number: int, chapters_total: int, reason: str,
                 extra_source: dict | None = None) -> ChapterStore:
    from ..store import sha256_file

    source_path = Path(source_path)
    ct = chapter_text(doc, entry)
    store = ChapterStore.create(root, chapter_id, {
        "book_title": doc.title,
        "file": source_path.name,
        "file_sha256": sha256_file(source_path),
        "format": doc.source_format,
        "language": doc.language,
        "chapter_title": entry.title,
        "chapter_number": chapter_number,
        "chapters_total": chapters_total,
        "picked_because": reason,
        **(extra_source or {}),
    })
    store.write_json("text.json", ct.to_json(), step="抽文字",
                     params={"extractor": f"{doc.source_format}-stdlib", "text_schema": TEXT_SCHEMA, **doc.meta})
    return store
