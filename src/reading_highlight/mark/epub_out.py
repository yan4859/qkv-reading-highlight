"""epub 輸出（定義 8-1～8-3）：複製原書，只在要加粗／淡化的片語外面包 <span>，再加一小段樣式。

插圖、封面、目錄、原本的排版都不動。做法：

1. 每個 XHTML 掃一遍，得到「看得到的字」和它在原檔裡的位置（實體 &amp; 這類算一個字）。
2. 抽文字時的每個區塊（extract/epub.py 切的）依序對上這串字：區塊的字一個一個往後找，
   空白、註腳編號這些抽文字時丟掉的字會被跳過。對不上的區塊不標，最後報告有幾個。
3. 標示級別照網頁的算法（labels.py）算，片語跨過 <em> 這類標籤時拆成幾段包。
4. 寫成新的 epub，再用同一個抽取程式讀回來，字必須和原書一字不差，否則不輸出。

淡化用透明度（opacity），不用灰色字：有些閱讀器會把字色全部蓋成黑色（例如
`*{color:inherit !important}`），透明度則跟著閱讀器自己的字色和底色走，深色模式也一樣。
透明度最低到「黑字白底、白字黑底都還有 4.5:1」（定義 19），淡化程度滑桿整體縮放。
"""

from __future__ import annotations

import html
import re
import unicodedata
import zipfile
from dataclasses import dataclass
from pathlib import Path

from ..extract.epub import _read
from ..i18n import RhlError
from .labels import BOLD, FADE1, FADE2, labels

_SKIP = {"script", "style", "rt", "rp", "head", "title", "svg", "math"}
_WS = set(" \t\r\n\f\v   ")
_ZW = set("​‌‍⁠﻿")
_TOKEN = re.compile(
    r"<!--.*?-->|<!\[CDATA\[.*?\]\]>|<\?.*?\?>|<![^>]*>"
    r"|<(/?)([A-Za-z][^\s/>]*)((?:[^>\"']|\"[^\"]*\"|'[^']*')*?)(/?)>",
    re.S)
_ENTITY = re.compile(r"&(#\d+|#[xX][0-9a-fA-F]+|[A-Za-z][A-Za-z0-9]*);")
FIRST_CHAR_WINDOW = 6000   # 找區塊第一個字時最多往後看幾個字（中間可能隔著圖片說明、被跳過的區塊）
NEXT_CHAR_WINDOW = 40      # 區塊裡相鄰兩個字之間最多跳過幾個字（換行、註腳編號、零寬字元）
CLASS = {BOLD: "rhl-b", FADE1: "rhl-f1", FADE2: "rhl-f2"}


@dataclass
class Ch:
    ch: str
    start: int    # 在原檔字串裡的位置
    end: int
    seg: int      # 第幾段連續文字（兩個標籤之間）


def text_stream(raw: str) -> list[Ch]:
    """XHTML 裡看得到的字，依序。<head>、<script>、<style>、<rt> 這類不算（和抽文字時一樣）。"""
    out: list[Ch] = []
    skip, pos, seg = 0, 0, 0

    def add_text(a: int, b: int) -> None:
        nonlocal seg
        if skip or a >= b:
            return
        seg += 1
        i = a
        for m in _ENTITY.finditer(raw, a, b):
            for k in range(i, m.start()):
                out.append(Ch(raw[k], k, k + 1, seg))
            dec = html.unescape(m.group(0))
            if dec != m.group(0) and len(dec) == 1:
                out.append(Ch(dec, m.start(), m.end(), seg))
            else:
                for k in range(m.start(), m.end()):
                    out.append(Ch(raw[k], k, k + 1, seg))
            i = m.end()
        for k in range(i, b):
            out.append(Ch(raw[k], k, k + 1, seg))

    for m in _TOKEN.finditer(raw):
        add_text(pos, m.start())
        pos = m.end()
        close, tag, _, selfclose = m.group(1), m.group(2), m.group(3), m.group(4)
        if tag is None:
            continue
        name = tag.lower().split(":")[-1]
        if name in _SKIP and not selfclose:
            skip = max(0, skip - 1) if close else skip + 1
    add_text(pos, len(raw))
    return _compose(out)


def _compose(chars: list[Ch]) -> list[Ch]:
    """e＋組合用長音符號（兩個字）→ ē（一個字），抽文字時做過 NFC，這裡也要一樣才對得上。"""
    out: list[Ch] = []
    for c in chars:
        if out and unicodedata.combining(c.ch) and out[-1].seg == c.seg and out[-1].end == c.start:
            merged = unicodedata.normalize("NFC", out[-1].ch + c.ch)
            if len(merged) == 1:
                out[-1] = Ch(merged, out[-1].start, c.end, c.seg)
                continue
        out.append(c)
    return out


def _norm(c: str) -> str:
    return unicodedata.normalize("NFC", c)


def align_block(text: str, stream: list[Ch], pos: int) -> tuple[list[int | None], int] | None:
    """把一個區塊的字對到 stream 上。成功時回傳 (每個字對到 stream 的第幾個, 對完後的位置)；失敗回傳 None。"""
    mapping: list[int | None] = []
    n = len(stream)
    first = True
    for c in text:
        if c == " ":                      # 抽文字時收合或補上的空白：原檔可能有、也可能沒有
            while pos < n and stream[pos].ch in _WS:
                pos += 1
            mapping.append(None)
            continue
        limit = min(n, pos + (FIRST_CHAR_WINDOW if first else NEXT_CHAR_WINDOW))
        j = pos
        while j < limit and _norm(stream[j].ch) != c:
            j += 1
        if j >= limit:
            return None
        mapping.append(j)
        pos = j + 1
        first = False
    return mapping, pos


def map_file(raw: str, texts: list[str]) -> tuple[list[list[int | None] | None], list[Ch]]:
    """同一個檔裡依序的區塊文字 → 每個區塊的對應（對不上的是 None）。"""
    stream = text_stream(raw)
    pos, out = 0, []
    for t in texts:
        r = align_block(t, stream, pos)
        if r is None:
            out.append(None)
            continue
        mapping, pos = r
        out.append(mapping)
    return out, stream


def wrap_ranges(mapping: list[int | None], stream: list[Ch], a: int, b: int) -> list[tuple[int, int]]:
    """區塊裡第 a～b 個字 → 原檔裡要包起來的幾段 (start, end)；遇到標籤或沒對到的字就斷開。"""
    out: list[tuple[int, int]] = []
    prev = None
    for k in range(a, b):
        j = mapping[k]
        if j is None:
            prev = None
            continue
        c = stream[j]
        if prev is not None and j == prev + 1 and stream[prev].seg == c.seg:
            out[-1] = (out[-1][0], c.end)
        else:
            out.append((c.start, c.end))
        prev = j
    # 只包住看得到的字：頭尾的空白不包
    return [(s, e) for s, e in out if e > s]


def apply_inserts(raw: str, spans: list[tuple[int, int, str]], css: str) -> str:
    ins: list[tuple[int, int, str]] = []
    for s, e, cls in spans:
        ins.append((s, 1, f'<span class="{cls}">'))
        ins.append((e, 0, "</span>"))
    ins.sort(key=lambda x: (x[0], x[1]))
    parts, last = [], 0
    for p, _, t in ins:
        parts.append(raw[last:p])
        parts.append(t)
        last = p
    parts.append(raw[last:])
    out = "".join(parts)
    m = re.search(r"</head\s*>", out, re.I)
    if m:
        out = out[:m.start()] + f'<style type="text/css">{css}</style>' + out[m.start():]
    return out


# ---------------------------------------------------------------- 顏色

def _lin(v: float) -> float:
    v /= 255
    return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4


def _lum(c) -> float:
    return 0.2126 * _lin(c[0]) + 0.7152 * _lin(c[1]) + 0.0722 * _lin(c[2])


def _contrast(a, b) -> float:
    x, y = _lum(a), _lum(b)
    return (max(x, y) + 0.05) / (min(x, y) + 0.05)


def _limit(fg, bg) -> float:
    """字往底色混到多少（0～1）還有 4.5:1。和 page.js 的 T_LIMIT 同一套算法。"""
    mix = lambda t: tuple(round(f + (b - f) * t) for f, b in zip(fg, bg))
    lo, hi = 0.0, 1.0
    for _ in range(40):
        m = (lo + hi) / 2
        lo, hi = (m, hi) if _contrast(mix(m), bg) >= 4.5 else (lo, m)
    while lo > 0 and _contrast(mix(lo), bg) < 4.5:
        lo -= 0.001
    return lo


# 閱讀器常見的字色／底色：深灰字白底（#111／#fff）、純黑白、深色模式、網頁版的米白底
_PAIRS = [((17, 17, 17), (255, 255, 255)), ((0, 0, 0), (255, 255, 255)), ((255, 255, 255), (17, 17, 17)),
          ((230, 230, 230), (0, 0, 0)), ((29, 28, 26), (251, 250, 246))]
T_LIMIT = min(_limit(fg, bg) for fg, bg in _PAIRS)


def style_css(S: dict) -> str:
    t = T_LIMIT * S["strength"] / 100
    return (f".rhl-b{{font-weight:{S['weight']} !important}}"
            f".rhl-f1{{opacity:{1 - t / 2:.3f} !important}}"
            f".rhl-f2{{opacity:{1 - t:.3f} !important}}")


# ---------------------------------------------------------------- 整本

def write_epub(src: Path, dst: Path, doc, unit_blocks: dict[int, list[tuple[int, int, int]]], S: dict) -> dict:
    """unit_blocks：文件區塊編號 → [(區塊內起點, 終點, 標示級別)]。回傳統計。"""
    from ..extract.epub import read_epub

    css = style_css(S)
    by_file: dict[str, list[int]] = {}
    for i, b in enumerate(doc.blocks):
        by_file.setdefault(b.source, []).append(i)
    stats = {"blocks_marked": 0, "blocks_unaligned": 0, "spans": 0, "files": 0, "unaligned_examples": []}
    replaced: dict[str, bytes] = {}
    originals: dict[str, bytes] = {}
    with zipfile.ZipFile(src) as z:
        names = {n.lower(): n for n in z.namelist()}
        for href, idxs in by_file.items():
            if not any(i in unit_blocks for i in idxs):
                continue
            try:
                raw = _read(z, href).decode("utf-8")
            except UnicodeDecodeError:
                stats["blocks_unaligned"] += sum(1 for i in idxs if i in unit_blocks)
                continue
            maps, stream = map_file(raw, [doc.blocks[i].text for i in idxs])
            spans: list[tuple[int, int, str]] = []
            for i, mp in zip(idxs, maps):
                items = unit_blocks.get(i)
                if not items:
                    continue
                if mp is None:
                    stats["blocks_unaligned"] += 1
                    if len(stats["unaligned_examples"]) < 5:
                        stats["unaligned_examples"].append(doc.blocks[i].text[:30])
                    continue
                stats["blocks_marked"] += 1
                for a, b, lab in items:
                    for s, e in wrap_ranges(mp, stream, a, b):
                        spans.append((s, e, CLASS[lab]))
            if not spans:
                continue
            real = names.get(href.lower()) or href
            replaced[real] = apply_inserts(raw, spans, css).encode("utf-8")
            originals[real] = raw.encode("utf-8")
            stats["spans"] += len(spans)
            stats["files"] += 1

        tmp = dst.with_name(dst.name + ".tmp")
        infos = z.infolist()
        infos.sort(key=lambda x: x.filename != "mimetype")      # mimetype 一定要第一個、不壓縮
        with zipfile.ZipFile(tmp, "w") as zo:
            for info in infos:
                data = replaced.get(info.filename) or z.read(info)
                ni = zipfile.ZipInfo(info.filename, date_time=info.date_time)
                ni.external_attr = info.external_attr
                ni.compress_type = zipfile.ZIP_STORED if info.filename == "mimetype" else zipfile.ZIP_DEFLATED
                zo.writestr(ni, data)

    # 讀回來檢查：字必須一字不差
    try:
        back = read_epub(tmp)
        a = [b.text for b in back.blocks]
        o = [b.text for b in read_epub(src).blocks]
        if a != o:
            k = next(i for i, (x, y) in enumerate(zip(a, o)) if x != y) if len(a) == len(o) else -1
            raise RhlError("epub_check", 500, block=k)
        _check_xml(replaced, originals)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise
    tmp.replace(dst)
    return stats


def mark_epub(src: Path, dst: Path, doc, units, page_units: list[dict], S: dict) -> dict:
    """照設定算每個單位的標示級別，寫成 epub。units 和 page_units 依序對應（同一份資料也餵給網頁）。"""
    unit_blocks: dict[int, list[tuple[int, int, int]]] = {}
    counts = [0, 0, 0, 0]
    for u, pu in zip(units, page_units):
        L = pu["lv"][S["level"]]
        starts, pos = [], 0
        for b in pu["blocks"]:
            starts.append(pos)
            pos += len(b[2]) + 1
        for i, lv in enumerate(labels(L, S)):
            counts[lv] += 1
            if lv:
                bi = L["b"][i]
                a = L["s"][i] - starts[bi]
                unit_blocks.setdefault(u.start + bi, []).append((a, a + (L["e"][i] - L["s"][i]), lv))
    return {**write_epub(src, dst, doc, unit_blocks, S), "bold": counts[BOLD], "fade1": counts[FADE1], "fade2": counts[FADE2]}


def _check_xml(replaced: dict[str, bytes], originals: dict[str, bytes]) -> None:
    """改過的 XHTML 必須還是合法的 XML（原本合法的話）。"""
    from xml.etree import ElementTree as ET

    for name, data in replaced.items():
        try:
            ET.fromstring(originals[name])
        except ET.ParseError:
            continue                      # 原本就不是合法 XML（例如用了 &nbsp;），閱讀器本來就當 HTML 讀
        try:
            ET.fromstring(data)
        except ET.ParseError as e:
            raise RhlError("epub_check", 500, block=name) from e
