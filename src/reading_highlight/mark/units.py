"""文件 → 一章一章（定義 7-3、7-5）。

「整本」的切法：以正文章所在的那一層目錄（找不到就用最上層）為準，
這一層和更上層的每個目錄項都是一個切點，兩個切點之間就是一個單位。
所以前言、附錄、PART 的導言也都會各自成為一個單位；沒有段落的（例如只有書名頁）略過。
第一個切點之前如果有段落，成為「（開頭）」單位。
完全沒有目錄（例如沒有標題的 txt）就是整份一個單位，查詢只用書名／檔名（7-5）。

單位的 text.json 和 chapters.ChapterText 的格式相同，後面的程式可以共用。
"""

from __future__ import annotations

from dataclasses import dataclass

from ..extract.chapters import ChapterText, main_chapters
from ..extract.model import Document
from ..i18n import RhlError

FRONT = "（開頭）"   # 第一個目錄項之前的內容；只是顯示用的名稱，不放進查詢


@dataclass
class Unit:
    index: int              # 從 1 算起，給使用者挑章用
    title: str
    ancestors: list[str]
    start: int              # 區塊範圍 [start, end)
    end: int
    paragraphs: int
    chars: int              # 會進模型的字數（標題＋段落）


def chapter_level(doc: Document) -> int | None:
    flat = [e for e in doc.flat_toc() if e.block_index is not None]
    if not flat:
        return None
    chapters = main_chapters(doc)
    return chapters[0].level if chapters else min(e.level for e in flat)


def split_units(doc: Document) -> list[Unit]:
    level = chapter_level(doc)
    cuts: dict[int, object] = {}
    if level is not None:
        for e in doc.flat_toc():
            if e.block_index is None or e.level > level:
                continue
            # 同一個位置有好幾個目錄項（例如 PART 和它的第一章）時，用比較深的那個當單位名稱
            old = cuts.get(e.block_index)
            if old is None or e.level > old.level:
                cuts[e.block_index] = e
    starts = sorted(cuts)
    ranges: list[tuple[int, int, str, list[str]]] = []
    if not starts or starts[0] > 0:
        first_end = starts[0] if starts else len(doc.blocks)
        ranges.append((0, first_end, "" if not starts else FRONT, []))
    for i, s in enumerate(starts):
        e = starts[i + 1] if i + 1 < len(starts) else len(doc.blocks)
        entry = cuts[s]
        ranges.append((s, e, entry.title, [a.title for a in doc.ancestors(entry)]))
    units = []
    for s, e, title, anc in ranges:
        blocks = doc.blocks[s:e]
        paras = sum(1 for b in blocks if b.kind == "para")
        if not paras:
            continue
        chars = sum(len(b.text) for b in blocks if b.kind in ("heading", "para"))
        units.append(Unit(len(units) + 1, title, anc, s, e, paras, chars))
    return units


def unit_text(doc: Document, unit: Unit, *, book_title: str | None = None,
              include_references: bool = False) -> dict:
    """一個單位的 text.json。

    include_references：參考資料去留實驗（6-6）用，把註腳、參考書目也當段落送進模型。
    """
    blocks, parts, pos = [], [], 0
    for i, b in enumerate(doc.blocks[unit.start:unit.end]):
        if parts:
            pos += 1  # 換行
        kind = b.kind
        if include_references and kind in ("note", "reference"):
            kind = "para"
        blocks.append({"id": i, "kind": kind, "level": b.level, "text": b.text,
                       "char_start": pos, "char_end": pos + len(b.text),
                       **({"orig_kind": b.kind} if kind != b.kind else {})})
        parts.append(b.text)
        pos += len(b.text)
    ct = ChapterText(book_title=book_title or doc.title, chapter_title="" if unit.title == FRONT else unit.title, ancestors=unit.ancestors,
                     blocks=blocks, full_text="\n".join(parts), toc_children=[])
    return ct.to_json()


def parse_selection(spec: str | None, n: int) -> list[int]:
    """「1,3-5」→ [1, 3, 4, 5]。None 或空白＝全部。超出範圍會報錯。"""
    if not spec or not spec.strip():
        return list(range(1, n + 1))
    out: list[int] = []
    for part in spec.replace("，", ",").split(","):
        part = part.strip()
        if not part:
            continue
        a, _, b = part.partition("-")
        if not a.strip().isdecimal() or not (b.strip() or a.strip()).isdecimal():
            raise RhlError("bad_request", detail=part[:40])
        rng = range(int(a), int(b or a) + 1)
        for i in rng:
            if not 1 <= i <= n:
                raise RhlError("no_unit", i=i, n=n)
            if i not in out:
                out.append(i)
    return out
