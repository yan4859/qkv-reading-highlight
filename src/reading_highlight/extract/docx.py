"""Word（docx）→ 標題、段落，只用標準函式庫。

標題看段落樣式：內建的 Heading 1～6（不管 Word 是哪種語言）、樣式或段落的大綱階層。
追蹤修訂裡刪掉的字不算；文字方塊的字會算進去；頁首頁尾、註腳不讀。
"""

from __future__ import annotations

import re
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

from ..i18n import RhlError
from .model import Block, Document, clean_text, outline

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_FALLBACK = "{http://schemas.openxmlformats.org/markup-compatibility/2006}Fallback"
_DC = "{http://purl.org/dc/elements/1.1/}"


def _styles(z: zipfile.ZipFile) -> dict[str, int | str]:
    """樣式代號 → 標題層級（1～6）或 "title"。"""
    try:
        root = ET.fromstring(z.read("word/styles.xml"))
    except (KeyError, ET.ParseError):
        return {}
    out, based = {}, {}
    for s in root.iter(f"{W}style"):
        sid = s.get(f"{W}styleId") or ""
        name = (s.find(f"{W}name").get(f"{W}val") if s.find(f"{W}name") is not None else "").lower()
        if s.find(f"{W}basedOn") is not None:
            based[sid] = s.find(f"{W}basedOn").get(f"{W}val")
        m = re.fullmatch(r"heading ([1-9])", name)
        lvl = s.find(f"{W}pPr/{W}outlineLvl")
        if name == "title":
            out[sid] = "title"
        elif m:
            out[sid] = min(6, int(m.group(1)))
        elif lvl is not None and int(lvl.get(f"{W}val", 9)) < 9:
            out[sid] = min(6, int(lvl.get(f"{W}val")) + 1)
    for sid in based:                       # 使用者自己的樣式：從「標題 1」衍生的也算標題
        x, hop = sid, 0
        while x not in out and x in based and hop < 10:
            x, hop = based[x], hop + 1
        if x in out and sid not in out:
            out[sid] = out[x]
    return out


def _text(p) -> str:
    parts = []

    def walk(el):
        for c in el:
            if c.tag == f"{W}t":
                parts.append(c.text or "")
            elif c.tag in (f"{W}tab", f"{W}br", f"{W}cr"):
                parts.append(" ")
            elif c.tag == f"{W}noBreakHyphen":
                parts.append("-")
            elif c.tag in (f"{W}p", _FALLBACK, f"{W}del", f"{W}moveFrom", f"{W}instrText"):
                continue                     # 裡面的段落（文字方塊）另外處理
            else:
                walk(c)
    walk(p)
    return "".join(parts)


def read_docx(path: str | Path) -> Document:
    path = Path(path)
    try:
        with zipfile.ZipFile(path) as z:
            root = ET.fromstring(z.read("word/document.xml"))
            styles = _styles(z)
            try:
                core = ET.fromstring(z.read("docProps/core.xml")).findtext(f"{_DC}title") or ""
            except (KeyError, ET.ParseError):
                core = ""
    except (zipfile.BadZipFile, KeyError, ET.ParseError, RuntimeError, OSError):
        raise RhlError("bad_docx") from None

    blocks: list[Block] = []
    doc_title = ""

    def paras(el):
        for c in el:
            if c.tag == _FALLBACK or c.tag in (f"{W}del", f"{W}moveFrom"):
                continue
            if c.tag == f"{W}p":
                yield c
            yield from paras(c)

    for p in paras(root):
        sid = p.find(f"{W}pPr/{W}pStyle")
        style = styles.get(sid.get(f"{W}val")) if sid is not None else None
        lvl = p.find(f"{W}pPr/{W}outlineLvl")
        if lvl is not None and int(lvl.get(f"{W}val", 9)) < 9:
            style = min(6, int(lvl.get(f"{W}val")) + 1)
        text = clean_text(_text(p), keep_spaces=style is not None)
        if not text:
            continue
        if style == "title" and not doc_title:
            doc_title = text
        elif style is not None:
            blocks.append(Block(kind="heading", text=text, level=1 if style == "title" else style, source=path.name))
        else:
            blocks.append(Block(kind="para", text=text, source=path.name))
    # 檔案內容資訊裡的標題常是舊檔名或範本名，只有和檔名對得上時才用
    title = doc_title or (core.strip() if core.strip() and core.strip() in path.stem else "") or path.stem
    return outline(Document(title=title, language="", blocks=blocks, toc=[], source_format="docx"),
                   own_title=bool(doc_title))
