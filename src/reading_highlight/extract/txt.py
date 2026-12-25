"""純文字抽取。

純文字沒有標題標記，所以用「短的一行＋章節樣式」猜標題（例如「第三章\u3000…」「Chapter 3」「3、…」）。
段落以空行分隔；整份檔都沒有空行時，每一行當一段。
"""

from __future__ import annotations

import re
from pathlib import Path

from .model import Block, Document, TocEntry, clean_text

_ENCODINGS = ("utf-8-sig", "utf-16", "big5", "gb18030")
HEADING_MAX_CHARS = 40
_NUM = r"[0-9０-９一二三四五六七八九十百零〇兩]+"
HEADING_PATTERNS = [
    re.compile(rf"^(第{_NUM}[章篇部卷講讲課课箱回節节]|序章|序言|前言|導論|导论|結語|结语|後記|后记|尾聲|尾声)"),
    re.compile(r"^(chapter|part|section)\s+[0-9ivxlc]+\b", re.I),
    re.compile(r"^[0-9０-９]{1,3}\s*[、.．](?![0-9０-９])\s*\S"),  # 「1.1」這種小節編號不算
]


def decode(data: bytes) -> tuple[str, str]:
    for enc in _ENCODINGS:
        try:
            text = data.decode(enc)
        except UnicodeDecodeError:
            continue
        if enc == "utf-16" and not data[:2] in (b"\xff\xfe", b"\xfe\xff"):
            continue
        return text, enc
    return data.decode("utf-8", errors="replace"), "utf-8(取代無法解碼的字)"


def looks_like_heading(line: str) -> bool:
    line = line.strip()
    return 0 < len(line) <= HEADING_MAX_CHARS and any(p.match(line) for p in HEADING_PATTERNS)


def read_txt(path: str | Path) -> Document:
    path = Path(path)
    raw, enc = decode(path.read_bytes())
    lines = raw.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    has_blank = any(not l.strip() for l in lines)

    blocks: list[Block] = []
    buf: list[str] = []

    def flush():
        text = clean_text(" ".join(buf))
        buf.clear()
        if text:
            blocks.append(Block(kind="para", text=text, source=path.name))

    for line in lines:
        if looks_like_heading(line):
            flush()
            blocks.append(Block(kind="heading", text=clean_text(line, keep_spaces=True), level=1, source=path.name))
        elif not line.strip():
            flush()
        else:
            buf.append(line)
            if not has_blank:
                flush()
    flush()

    toc = [TocEntry(title=b.text, level=1, block_index=i) for i, b in enumerate(blocks) if b.kind == "heading"]
    return Document(title=path.stem, language="", blocks=blocks, toc=toc, source_format="txt",
                    meta={"encoding": enc})
