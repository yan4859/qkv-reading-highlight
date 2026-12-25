"""抽出來的文件，不分 epub 或 txt，都整理成這個樣子。

一本書 = 目錄（TocEntry 樹）＋依閱讀順序排好的區塊（Block）。
一章 = 從某個目錄項開始、到下一個同級或更高級目錄項之前的所有區塊。
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

# 中日韓文字（含標點、全形字）。用跳脫碼寫，避免原始碼裡出現看不見的字元。
_CJK = r"\u2e80-\u2fff\u3000-\u303f\u3040-\u30ff\u3100-\u312f\u3200-\u9fff\uf900-\ufaff\uff00-\uffef"
_SPACE_BETWEEN_CJK = re.compile(rf"(?<=[{_CJK}]) +(?=[{_CJK}])")  # 只拿掉半形空白（換行已先收合成空白）
_WS = re.compile("[ \t\r\n\f\v\u00a0\u2028\u2029]+")
_ZERO_WIDTH = dict.fromkeys(map(ord, "\u200b\u200c\u200d\u2060\ufeff"))
_IDEO_SPACE = "\u3000"


def clean_text(s: str, *, keep_spaces: bool = False) -> str:
    """收合空白。

    - 內文（keep_spaces=False）：中文字之間的半形空白（多半是原檔換行造成的）拿掉；
      全形空格（U+3000）是作者刻意放的，保留；英文單字之間保留一個空格。
    - 標題（keep_spaces=True）：空白收合成一個，不拿掉（「第1章 由一個觀點…」）。

    不改任何字元本身（不做全半形轉換、不做繁簡轉換）。
    """
    s = unicodedata.normalize("NFC", s).translate(_ZERO_WIDTH)
    s = _WS.sub(" ", s).strip(" " + _IDEO_SPACE)
    if keep_spaces:
        return re.sub("[ \u3000]{2,}", lambda m: _IDEO_SPACE if _IDEO_SPACE in m.group() else " ", s)
    return _SPACE_BETWEEN_CJK.sub("", s)


# 只有這兩種區塊會進模型、會被標示；note（註腳）與 reference（參考書目）保留、照常顯示，但不算分。
SCORED_KINDS = ("heading", "para")
_REFERENCE_HEADING = re.compile(
    r"^(參考|参考)(書籍|書目|文獻|資料|书籍|书目|文献|资料)|^(延伸|進階|推薦|延伸)閱讀|^(註|注)(釋|释)$|^附(註|注)$|"
    r"^(references|bibliography|further reading|notes)$", re.I)


@dataclass
class Block:
    kind: str          # "heading"、"para"、"note"（註腳本文）、"reference"（參考書目段）、"code"（程式碼、表格）
    text: str
    level: int = 0     # heading 的層級：1 最大；para 為 0
    source: str = ""   # 來自哪個檔（epub 內的路徑）
    anchors: list[str] = field(default_factory=list)  # 這個區塊（含之前未歸屬的）出現的 id，用來對應目錄


@dataclass
class TocEntry:
    title: str
    level: int                 # 1 是最上層
    block_index: int | None    # 這一項從哪個區塊開始；找不到位置時為 None
    children: list["TocEntry"] = field(default_factory=list)

    def walk(self):
        yield self
        for c in self.children:
            yield from c.walk()


@dataclass
class Document:
    title: str
    language: str
    blocks: list[Block]
    toc: list[TocEntry]
    source_format: str
    meta: dict = field(default_factory=dict)

    def flat_toc(self) -> list[TocEntry]:
        return [e for top in self.toc for e in top.walk()]

    def ancestors(self, entry: TocEntry) -> list[TocEntry]:
        """entry 的上層目錄項（由外到內，不含自己）。"""
        path: list[TocEntry] = []

        def dfs(nodes, trail):
            for n in nodes:
                if n is entry:
                    path.extend(trail)
                    return True
                if dfs(n.children, trail + [n]):
                    return True
            return False

        dfs(self.toc, [])
        return path

    def entry_span(self, entry: TocEntry) -> tuple[int, int]:
        """entry 涵蓋的區塊範圍 [start, end)：到下一個「不是它子孫」且有位置的目錄項為止。"""
        if entry.block_index is None:
            raise ValueError(f"目錄項沒有對應到內文位置：{entry.title}")
        flat = self.flat_toc()
        descendants = {id(e) for e in entry.walk()}
        i = next(k for k, e in enumerate(flat) if e is entry)
        end = len(self.blocks)
        for e in flat[i + 1:]:
            if id(e) in descendants:
                continue
            if e.block_index is not None and e.block_index > entry.block_index:
                end = e.block_index
                break
        return entry.block_index, end


def outline(doc: Document, own_title: bool = False) -> Document:
    """從標題區塊的層級做出目錄（Markdown、docx）。

    全文只有一個最上層標題、而且它在最前面時，它其實是文件的標題：拿來當書名，目錄從下一層開始。"""
    heads = [(i, b) for i, b in enumerate(doc.blocks) if b.kind == "heading"]
    if len(heads) > 1:
        top = min(b.level for _, b in heads)
        i0, h0 = heads[0]
        if h0.level == top and sum(b.level == top for _, b in heads) == 1 and i0 == 0:
            heads = heads[1:]
            if not own_title:
                doc.title = h0.text
    elif len(heads) == 1 and heads[0][0] == 0 and not own_title:
        doc.title = heads[0][1].text
    stack: list[TocEntry] = []
    levels: list[int] = []
    for i, b in heads:
        while levels and levels[-1] >= b.level:
            levels.pop()
            stack.pop()
        e = TocEntry(title=b.text, level=len(levels) + 1, block_index=i)
        (stack[-1].children if stack else doc.toc).append(e)
        stack.append(e)
        levels.append(b.level)
    return doc


def mark_references(blocks: list[Block]) -> int:
    """「參考書籍／參考文獻／延伸閱讀／References」標題，到下一個同級或更大的標題之前，都標成 reference。
    回傳標了幾個區塊。"""
    n = 0
    i = 0
    while i < len(blocks):
        b = blocks[i]
        if b.kind == "heading" and _REFERENCE_HEADING.match(b.text.strip()):
            level = b.level or 6
            b.kind = "reference"
            n += 1
            j = i + 1
            while j < len(blocks) and not (blocks[j].kind == "heading" and (blocks[j].level or 6) <= level):
                if blocks[j].kind in ("para", "heading"):
                    blocks[j].kind = "reference"
                    n += 1
                j += 1
            i = j
        else:
            i += 1
    return n


# 書內交叉參照：「1.4 有效性與健全性」這種「節號＋短標題」單獨成段
_CROSS_REF = re.compile(r"^\d{1,2}\.\d{1,2}[ \u3000]\S.{0,30}$")
# ❶–❿、⓫–⓴、➀–➉、➊–➓：書裡常用來當註腳編號的圓圈數字
_CIRCLED = "\u2776-\u277f\u24eb-\u24f4\u2780-\u2793"
_CIRCLED_NOTE = re.compile(rf"^([{_CIRCLED}])[ \u3000]")


def mark_cross_references(blocks: list[Block]) -> int:
    """標題底下全是「節號＋短標題」的段落（至少 2 段），整段（含標題）標成 reference。"""
    n = 0
    i = 0
    while i < len(blocks):
        if blocks[i].kind == "heading":
            j = i + 1
            while j < len(blocks) and blocks[j].kind == "para" and _CROSS_REF.match(blocks[j].text):
                j += 1
            ends = j >= len(blocks) or blocks[j].kind != "para"
            if j - i - 1 >= 2 and ends:
                for b in blocks[i:j]:
                    b.kind = "reference"
                n += j - i
                i = j
                continue
        i += 1
    return n


def mark_circled_notes(blocks: list[Block]) -> int:
    """「❶　摘自…」這種以圓圈數字開頭的段落，若前面內文出現過同一個圓圈數字，就是註腳本文：
    段落標成 note，內文裡對應的註腳記號拿掉（和 <sup> 註腳一樣）。回傳標了幾段。"""
    n = 0
    for i, b in enumerate(blocks):
        m = _CIRCLED_NOTE.match(b.text) if b.kind == "para" else None
        if not m:
            continue
        mark = m.group(1)
        # 往前找最近一個在內文中（不是段首）出現這個記號的區塊
        for k in range(i - 1, -1, -1):
            prev = blocks[k]
            if prev.kind in ("para", "heading") and mark in prev.text[1:] and not _CIRCLED_NOTE.match(prev.text):
                prev.text = prev.text[:1] + prev.text[1:].replace(mark, "", 1)
                b.kind = "note"
                n += 1
                break
    return n
