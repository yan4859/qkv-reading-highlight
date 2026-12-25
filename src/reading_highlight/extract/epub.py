"""epub 抽取，只用 Python 標準函式庫（zipfile、xml、html.parser）。

不用 EbookLib、PyMuPDF（都是 AGPL，不能放進 MIT 專案）。
支援 EPUB 2（toc.ncx）與 EPUB 3（nav 文件）；兩者都有時用 nav。
"""

from __future__ import annotations

import posixpath
import re
import zipfile
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote
from xml.etree import ElementTree as ET

from .model import Block, Document, TocEntry, clean_text

_NS = {
    "c": "urn:oasis:names:tc:opendocument:xmlns:container",
    "opf": "http://www.idpf.org/2007/opf",
    "dc": "http://purl.org/dc/elements/1.1/",
    "ncx": "http://www.daisy.org/z3986/2005/ncx/",
    "xhtml": "http://www.w3.org/1999/xhtml",
    "epub": "http://www.idpf.org/2007/ops",
}

_BLOCK_TAGS = {"p", "div", "li", "blockquote", "dd", "dt", "td", "th", "pre", "figcaption", "caption",
               "section", "article", "aside", "header", "footer", "td", "tr", "table", "ul", "ol", "dl",
               "body", "br"}
_HEADINGS = {"h1": 1, "h2": 2, "h3": 3, "h4": 4, "h5": 5, "h6": 6}
_SKIP_TAGS = {"script", "style", "rt", "rp", "head", "title", "svg", "math"}
MAX_LEAD_BLOCKS = 3
MAX_LEAD_CHARS = 12
_NOTE_CLASS = re.compile(r"(^|[\s_-])(sup|super|superscript|noteref|footnote\w*|fn)($|[\s_-])", re.I)
_POWER_BASE = re.compile(r"(\d|(?<![A-Za-z])(?:m|cm|mm|km|nm|s|kg|g|ft|in))\s*$")  # 次方前面常見的數字或單位
_FOOTNOTE_MARK = re.compile(r"^\s*[\[［(（]?\s*(\d{1,3}|[a-z]|[*＊†‡])\s*[\]］)）]?\s*$")


_SEG = chr(0)  # 標題裡行內元素的邊界記號


def _join_heading_segments(raw: str) -> str:
    """標題由幾個行內元素拼成時（例：<span>22</span>大推動<span>發展經濟學</span>），
    兩邊都至少 2 個字的邊界補一個空格 →「22 大推動 發展經濟學」；
    「第<span>8</span>章」這種單字片段不補 →「第8章」。"""
    parts = [p for p in raw.split(_SEG) if p.strip()]
    if not parts:
        return ""
    out = parts[0]
    for prev, cur in zip(parts, parts[1:]):
        need = len(prev.strip()) >= 2 and len(cur.strip()) >= 2 and not out.endswith((" ", "\u3000")) \
            and not cur.startswith((" ", "\u3000"))
        out += (" " if need else "") + cur
    return out


class _XhtmlBlocks(HTMLParser):
    """把一份 XHTML 切成區塊：標題、段落。區塊以外的文字也會收成段落，不會漏字。"""

    def __init__(self, source: str):
        super().__init__(convert_charrefs=True)
        self.source = source
        self.blocks: list[Block] = []
        self._buf: list[str] = []
        self._pending_anchors: list[str] = []
        self._heading: int | None = None
        self._heading_depth = 0
        self._skip = 0
        self._sup_buf: list[str] | None = None
        self._sup_depth = 0
        self._sup_tag = "sup"
        self.note_targets: list[str] = []   # 註腳標記連到的位置（href），用來找出註腳本文

    @staticmethod
    def _is_note_like(tag: str, a: dict) -> bool:
        """<span class="super">335</span>、<a epub:type="noteref">1</a> 這類註腳標記。"""
        if tag not in ("span", "a"):
            return False
        if "noteref" in (a.get("epub:type") or ""):
            return True
        return bool(_NOTE_CLASS.search(a.get("class") or ""))

    # 區塊邊界：把目前累積的文字收成一個區塊
    def _flush(self) -> None:
        raw = "".join(self._buf)
        text = clean_text(_join_heading_segments(raw) if self._heading else raw.replace(_SEG, ""),
                          keep_spaces=bool(self._heading))
        self._buf = []
        if not text:
            return
        kind = "heading" if self._heading else "para"
        self.blocks.append(Block(kind=kind, text=text, level=self._heading or 0, source=self.source,
                                 anchors=self._pending_anchors))
        self._pending_anchors = []

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        a = dict(attrs)
        ids = [a[k] for k in ("id", "name") if a.get(k) and (k == "id" or tag == "a")]
        if tag in _SKIP_TAGS:
            self._pending_anchors += ids
            self._skip += 1
            return
        if self._skip:
            return
        # 先把之前的文字收成區塊，再登記這個標籤的錨點，錨點才會落在它自己的區塊上
        if tag in _HEADINGS or (tag in _BLOCK_TAGS and not (tag == "br" and self._heading)):
            self._flush()
        self._pending_anchors += ids
        if self._sup_depth:                       # 已在上標裡：只計算同名標籤的巢狀深度
            if tag == self._sup_tag:
                self._sup_depth += 1
            return
        if tag == "sup" or self._is_note_like(tag, a):
            if tag == "a" and a.get("href") and "#" in a["href"]:
                self.note_targets.append(a["href"])
            self._sup_tag = tag
            self._sup_depth = 1
            self._sup_buf = []
            return
        if tag in _HEADINGS:
            self._heading = _HEADINGS[tag]
            self._heading_depth += 1
        elif self._heading and tag not in _BLOCK_TAGS:
            self._buf.append(_SEG)
        if tag in _HEADINGS:
            pass
        elif tag in _BLOCK_TAGS:
            if tag == "br" and self._heading:
                self._buf.append(" ")
        elif tag == "img" and a.get("alt") and self._heading:
            self._buf.append(a["alt"])  # 標題常用圖片字

    def handle_startendtag(self, tag, attrs):
        # <a id="x"/>、<br/> 這類自我結束的標籤：開了就關，巢狀深度才不會亂掉
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag in _SKIP_TAGS:
            self._skip = max(0, self._skip - 1)
            return
        if self._skip:
            return
        if self._sup_depth and tag == self._sup_tag:
            self._sup_depth = max(0, self._sup_depth - 1)
            if self._sup_depth == 0 and self._sup_buf is not None:
                text = "".join(self._sup_buf)
                before = "".join(self._buf)[-6:]
                is_power = self._sup_tag == "sup" and _POWER_BASE.search(before) and text.strip() in ("2", "3", "-1", "−1")
                if is_power or not _FOOTNOTE_MARK.match(text):   # 註腳編號丟掉；次方（m²、10³）和其他上標保留
                    self._buf.append(text)
                self._sup_buf = None
            return
        if self._heading and tag not in _HEADINGS and tag not in _BLOCK_TAGS:
            self._buf.append(_SEG)
        if tag in _HEADINGS:
            self._flush()
            self._heading_depth = max(0, self._heading_depth - 1)
            if self._heading_depth == 0:
                self._heading = None
        elif tag in _BLOCK_TAGS:
            self._flush()

    def handle_data(self, data):
        if self._skip:
            return
        if self._sup_buf is not None:
            self._sup_buf.append(data)
        else:
            self._buf.append(data)

    def close(self):
        super().close()
        self._flush()
        if self._pending_anchors and self.blocks:
            pass  # 檔尾的錨點沒有後續文字，忽略


def _read(z: zipfile.ZipFile, name: str) -> bytes:
    try:
        return z.read(name)
    except KeyError:
        # 有些 epub 的 href 大小寫或編碼和實際檔名不一致
        lower = {n.lower(): n for n in z.namelist()}
        real = lower.get(name.lower()) or lower.get(unquote(name).lower())
        if real is None:
            raise
        return z.read(real)


def _join(base_dir: str, href: str) -> str:
    return posixpath.normpath(posixpath.join(base_dir, unquote(href))) if base_dir else posixpath.normpath(unquote(href))


def read_epub(path: str | Path) -> Document:
    path = Path(path)
    with zipfile.ZipFile(path) as z:
        container = ET.fromstring(_read(z, "META-INF/container.xml"))
        rootfile = container.find(".//c:rootfile", _NS).get("full-path")
        opf_dir = posixpath.dirname(rootfile)
        opf = ET.fromstring(_read(z, rootfile))

        title = (opf.findtext(".//dc:title", default="", namespaces=_NS) or path.stem).strip()
        language = (opf.findtext(".//dc:language", default="", namespaces=_NS) or "").strip()

        manifest = {}
        nav_href = None
        for item in opf.findall(".//opf:manifest/opf:item", _NS):
            href = _join(opf_dir, item.get("href"))
            manifest[item.get("id")] = (href, item.get("media-type", ""))
            if "nav" in (item.get("properties") or "").split():
                nav_href = href
        spine_el = opf.find(".//opf:spine", _NS)
        ncx_id = spine_el.get("toc") if spine_el is not None else None
        spine = [manifest[i.get("idref")][0] for i in opf.findall(".//opf:spine/opf:itemref", _NS)
                 if i.get("idref") in manifest]

        # 依閱讀順序解析每個檔案
        blocks: list[Block] = []
        file_start: dict[str, int] = {}
        anchor_at: dict[tuple[str, str], int] = {}
        note_links: list[tuple[str, str]] = []
        for href in spine:
            parser = _XhtmlBlocks(href)
            parser.feed(_read(z, href).decode("utf-8", errors="replace"))
            parser.close()
            file_start.setdefault(href, len(blocks))
            for t in parser.note_targets:
                f, _, frag = t.partition("#")
                note_links.append((_join(posixpath.dirname(href), f) if f else href, frag))
            for b in parser.blocks:
                for a in b.anchors:
                    anchor_at.setdefault((href, a), len(blocks))
                blocks.append(b)

        for href, frag in note_links:
            i = anchor_at.get((href, frag))
            if i is not None and blocks[i].kind == "para":
                blocks[i].kind = "note"

        def locate(href_with_frag: str, base: str) -> int | None:
            file, _, frag = href_with_frag.partition("#")
            file = _join(base, file)
            start = file_start.get(file)
            if frag and (file, frag) in anchor_at:
                at = anchor_at[(file, frag)]
                # 目錄常指向章名標題，但章號（「第8章」）是標題前另一個區塊。
                # 這個標題是檔內第一個標題、前面只有幾個很短的區塊時，從檔案開頭算起，章號才不會被算進上一章。
                lead = blocks[start:at] if start is not None else []
                if (0 < len(lead) <= MAX_LEAD_BLOCKS and blocks[at].kind == "heading"
                        and all(b.kind != "heading" and len(b.text) <= MAX_LEAD_CHARS for b in lead)):
                    return start   # 只在「這是檔內第一個標題、前面只有短標籤」時才往前包
                return at
            return start

        toc: list[TocEntry] = []
        if nav_href:
            toc = _toc_from_nav(_read(z, nav_href), posixpath.dirname(nav_href), locate)
        if not toc:
            ncx_href = manifest.get(ncx_id, (None,))[0] if ncx_id else None
            if ncx_href is None:
                ncx_href = next((h for h, t in manifest.values() if t == "application/x-dtbncx+xml"), None)
            if ncx_href:
                toc = _toc_from_ncx(_read(z, ncx_href), posixpath.dirname(ncx_href), locate)

    return Document(title=title, language=language, blocks=blocks, toc=toc, source_format="epub",
                    meta={"epub_version": opf.get("version"), "spine_files": len(spine)})


def _toc_from_ncx(data: bytes, base: str, locate) -> list[TocEntry]:
    root = ET.fromstring(data)

    def build(np_el, level):
        label = clean_text("".join(np_el.find("ncx:navLabel", _NS).itertext()), keep_spaces=True)
        src = np_el.find("ncx:content", _NS).get("src")
        e = TocEntry(title=label, level=level, block_index=locate(src, base))
        e.children = [build(c, level + 1) for c in np_el.findall("ncx:navPoint", _NS)]
        return e

    nav_map = root.find("ncx:navMap", _NS)
    return [build(np_el, 1) for np_el in nav_map.findall("ncx:navPoint", _NS)] if nav_map is not None else []


def _toc_from_nav(data: bytes, base: str, locate) -> list[TocEntry]:
    try:
        root = ET.fromstring(data)
    except ET.ParseError:
        return []
    navs = root.findall(".//xhtml:nav", _NS)
    nav = next((n for n in navs if n.get(f"{{{_NS['epub']}}}type") == "toc"), navs[0] if navs else None)
    if nav is None:
        return []
    ol = nav.find("xhtml:ol", _NS)

    def build_list(ol_el, level):
        out = []
        if ol_el is None:
            return out
        for li in ol_el.findall("xhtml:li", _NS):
            a = li.find("xhtml:a", _NS)
            label_el = a if a is not None else li.find("xhtml:span", _NS)
            if label_el is None:
                continue
            label = clean_text("".join(label_el.itertext()), keep_spaces=True)
            href = a.get("href") if a is not None else None
            e = TocEntry(title=label, level=level, block_index=locate(href, base) if href else None)
            e.children = build_list(li.find("xhtml:ol", _NS), level + 1)
            out.append(e)
        return out

    return build_list(ol, 1)
