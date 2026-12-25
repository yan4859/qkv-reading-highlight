"""Markdown → 標題、段落。只處理會影響「哪些字要讀」的語法，不是完整的 Markdown 解析器。

程式碼區塊和表格照原樣顯示，但不送模型、不標示（種類 code）；註腳本文是 note。
"""

from __future__ import annotations

import re
from pathlib import Path

from .model import Block, Document, TocEntry, clean_text, outline
from .txt import decode

_ATX = re.compile(r"^ {0,3}(#{1,6})(?:[ \t]+(.*?))?(?:[ \t]+#+)?[ \t]*$")
_SETEXT = re.compile(r"^ {0,3}(=+|-{2,})[ \t]*$")
_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
_LIST = re.compile(r"^\s*(?:[-*+]|\d{1,9}[.)])[ \t]+(?:\[[ xX]\][ \t]+)?")
_QUOTE = re.compile(r"^ {0,3}(?:>[ \t]?)+")
_HR = re.compile(r"^ {0,3}(?:(?:\*[ \t]*){3,}|(?:-[ \t]*){3,}|(?:_[ \t]*){3,})$")
_NOTE = re.compile(r"^ {0,3}\[\^[^\]]+\]:[ \t]*(.*)$")
_REF = re.compile(r"^ {0,3}\[[^\]]+\]:[ \t]*\S+")
_TABLE_SEP = re.compile(r"^\s*\|?[ \t]*:?-{2,}:?[ \t]*(\|[ \t]*:?-{2,}:?[ \t]*)*\|?\s*$")


def inline(s: str) -> str:
    """拿掉行內的標記，只留給人讀的字。"""
    codes: list[str] = []

    def keep(m):
        codes.append(m.group(2).strip())
        return f"\x00{len(codes) - 1}\x00"
    s = re.sub(r"(`+)(.+?)\1", keep, s)
    s = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", s)                                 # 圖片
    s = re.sub(r"\[\^[^\]]+\]", "", s)                                        # 註腳記號
    s = re.sub(r"\[([^\]]+)\]\((?:[^()]|\([^)]*\))*\)", r"\1", s)              # [字](網址)
    s = re.sub(r"\[([^\]]+)\]\[[^\]]*\]", r"\1", s)
    s = re.sub(r"<((?:https?|mailto):[^>]+)>", r"\1", s)
    s = re.sub(r"(?<!\\)(\*\*\*|\*\*|~~|==)(?=\S)(.+?)(?<=\S)\1", r"\2", s)
    s = re.sub(r"(?<![\\\w])(__|_)(?=\S)(.+?)(?<=\S)\1(?!\w)", r"\2", s)
    s = re.sub(r"(?<![\\*])\*(?=[^\s*])(.+?)(?<=[^\s*])\*(?!\*)", r"\1", s)
    s = re.sub(r"\\([!-/:-@\[-`{-~])", r"\1", s)
    return re.sub("\x00(\\d+)\x00", lambda m: codes[int(m.group(1))], s)


def read_markdown(path: str | Path) -> Document:
    path = Path(path)
    raw, enc = decode(path.read_bytes())
    raw = re.sub(r"<!--.*?-->", "", raw.replace("\r\n", "\n").replace("\r", "\n"), flags=re.S)
    lines = raw.split("\n")
    title = ""
    if lines and lines[0].strip() == "---" and "---" in (x.strip() for x in lines[1:60]):     # 檔頭設定
        end = next(i for i, x in enumerate(lines[1:], 1) if x.strip() == "---")
        for x in lines[1:end]:
            m = re.match(r"title\s*:\s*[\"']?(.*?)[\"']?\s*$", x)
            title = m.group(1) if m else title
        lines = lines[end + 1:]

    blocks: list[Block] = []
    buf: list[str] = []

    def add(kind: str, text: str, level: int = 0):
        text = text if kind == "code" else clean_text(inline(text), keep_spaces=kind == "heading")
        if text.strip():
            blocks.append(Block(kind=kind, text=text, level=level, source=path.name))

    def flush():
        if buf:
            add("para", " ".join(buf))
            buf.clear()

    i = 0
    while i < len(lines):
        line = lines[i]
        fence = _FENCE.match(line)
        if fence:
            flush()
            mark, body = fence.group(1), []
            i += 1
            while i < len(lines) and not (lines[i].strip().startswith(mark) and not lines[i].strip().strip(mark[0])):
                body.append(lines[i])
                i += 1
            add("code", "\n".join(body))
            i += 1
            continue
        if "|" in line and i + 1 < len(lines) and "|" in lines[i + 1] and _TABLE_SEP.match(lines[i + 1]):
            flush()
            rows = []
            while i < len(lines) and "|" in lines[i]:
                if not _TABLE_SEP.match(lines[i]):
                    rows.append("　".join(inline(c.strip()) for c in lines[i].strip().strip("|").split("|")))
                i += 1
            add("code", "\n".join(rows))
            continue
        atx = _ATX.match(line)
        if atx:
            flush()
            add("heading", atx.group(2) or "", len(atx.group(1)))
        elif _SETEXT.match(line) and buf and not _LIST.match(buf[0]):
            text = " ".join(buf)
            buf.clear()
            add("heading", text, 1 if "=" in line else 2)
        elif not line.strip() or _HR.match(line):
            flush()
        elif _NOTE.match(line):
            flush()
            add("note", _NOTE.match(line).group(1))
        elif _REF.match(line):
            flush()
        else:
            quoted = _QUOTE.sub("", line)
            if _LIST.match(quoted):
                flush()
                buf.append(_LIST.sub("", quoted, count=1))
            elif quoted.strip():
                buf.append(quoted.strip())
            else:
                flush()
        i += 1
    flush()
    return outline(Document(title=title or path.stem, language="", blocks=blocks, toc=[], source_format="md",
                            meta={"encoding": enc}), own_title=bool(title))
