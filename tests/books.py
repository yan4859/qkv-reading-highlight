"""測試用的書，內容都是自己寫的短文。"""
from __future__ import annotations

import html
import zipfile
from pathlib import Path

CHAPTERS = [
    ("第一章　潮汐從哪裡來", [
        "站在海邊的人很早就發現，海水每天漲落兩次。古代的漁夫靠經驗記下時間，卻說不出原因。",
        "真正的原因是月球的引力。月球拉住地球靠近它的那一側海水，讓那裡微微隆起；背對月球的另一側也會隆起，因為地球本身被拉得比那邊的海水更多。",
        "地球自轉的時候，同一片海岸會先後經過這兩個隆起，所以一天有兩次漲潮。太陽也有引力，只是距離太遠，效果不到月球的一半。"]),
    ("第二章　大潮與小潮", [
        "新月和滿月的時候，太陽、月球和地球排成一直線，兩股引力疊在一起，漲潮特別高，稱為大潮。",
        "上弦月和下弦月的時候，太陽和月球的方向互相垂直，引力彼此抵消一部分，潮差最小，稱為小潮。",
        "漁村的老人說「初一十五看大水」，說的就是這件事。這句話不是迷信，而是幾百年觀察的結果。"]),
    ("第三章　海灣的形狀", [
        "同樣的月球，為什麼有些海灣的潮差只有半公尺，有些卻超過十公尺？關鍵在地形。",
        "喇叭形的海灣會把湧進來的海水擠向越來越窄的盡頭，水沒有地方去，只好往上升。",
        "如果海灣來回晃動的節奏剛好和潮汐接近，水位還會一次比一次高，就像推鞦韆時推在對的時間點。"]),
]
EN_CHAPTERS = [
    ("Chapter 1 Why Bread Rises", [
        "Bread rises because yeast is alive. When warm water wakes the yeast, it begins to eat the sugar in the flour and breathes out carbon dioxide.",
        "The gas doesn't escape at once. Kneading stretches two proteins into a long, elastic net called gluten, and that net traps the bubbles.",
        "If the dough is too cold, the yeast works slowly; if it is too hot, the yeast dies and the loaf stays flat."]),
    ("Chapter 2 The Role of Salt", [
        "Salt is more than a flavor. It slows the yeast down, which gives the dough time to develop a deeper taste.",
        "A baker who forgets the salt will notice that the well-risen dough is sticky and tears easily, since salt also tightens the gluten."]),
]


def xhtml(title: str, body: str, head: str = "") -> str:
    return ('<?xml version="1.0" encoding="utf-8"?>\n<html xmlns="http://www.w3.org/1999/xhtml">'
            f"<head><title>{html.escape(title)}</title>{head}</head><body>{body}</body></html>")


def make_epub(path: Path, chapters=CHAPTERS, title: str = "海水的節奏", lang: str = "zh-TW", *, toc: bool = True,
              extra: dict | None = None, bodies: list[str] | None = None) -> Path:
    names = [f"c{i + 1}.xhtml" for i in range(len(bodies or chapters))]
    if bodies is None:
        bodies = [f'<h1 id="t">{html.escape(t)}</h1>' + "".join(f"<p>{html.escape(p)}</p>" for p in ps) for t, ps in chapters]
    nav = "".join(f'<li><a href="{n}">{html.escape(t)}</a></li>' for n, (t, _) in zip(names, chapters)) if toc else ""
    opf = ('<?xml version="1.0" encoding="utf-8"?>\n<package xmlns="http://www.idpf.org/2007/opf" version="3.0">'
           f'<metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>{html.escape(title)}</dc:title><dc:language>{lang}</dc:language></metadata><manifest>'
           + ('<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>' if toc else "")
           + "".join(f'<item id="i{i}" href="{n}" media-type="application/xhtml+xml"/>' for i, n in enumerate(names))
           + "</manifest><spine>" + "".join(f'<itemref idref="i{i}"/>' for i in range(len(names))) + "</spine></package>")
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        z.writestr("META-INF/container.xml", '<?xml version="1.0"?><container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
                   '<rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles></container>')
        z.writestr("OEBPS/content.opf", opf)
        if toc:
            z.writestr("OEBPS/nav.xhtml", '<?xml version="1.0" encoding="utf-8"?>\n<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops">'
                       f'<head><title>nav</title></head><body><nav epub:type="toc"><ol>{nav}</ol></nav></body></html>')
        for n, b in zip(names, bodies):
            z.writestr(f"OEBPS/{n}", xhtml(title, b))
        for n, data in (extra or {}).items():
            z.writestr(n, data)
    return path


W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'


def make_docx(path: Path, body: str | None = None, core: str = "") -> Path:
    def p(text, style=""):
        s = f'<w:pPr><w:pStyle w:val="{style}"/></w:pPr>' if style else ""
        return f"<w:p>{s}<w:r><w:t>{html.escape(text)}</w:t></w:r></w:p>"
    if body is None:
        body = p("海水的節奏", "a3") + "".join(p(t, "1") + "".join(p(x) for x in ps) for t, ps in CHAPTERS)
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr("word/document.xml", f'<w:document {W}><w:body>{body}</w:body></w:document>')
        z.writestr("word/styles.xml", f'<w:styles {W}><w:style w:styleId="a3"><w:name w:val="Title"/></w:style>'
                   '<w:style w:styleId="1"><w:name w:val="heading 1"/></w:style>'
                   '<w:style w:styleId="mine"><w:name w:val="我的標題"/><w:basedOn w:val="1"/></w:style></w:styles>')
        if core:
            z.writestr("docProps/core.xml", f'<cp:coreProperties xmlns:cp="x" xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>{core}</dc:title></cp:coreProperties>')
    return path


def markdown(front: bool = False) -> str:
    out = "---\ntitle: 海水的節奏\n---\n" if front else "# 海水的節奏\n\n"
    return out + "\n\n".join(f"## {t}\n\n" + "\n\n".join(ps) for t, ps in CHAPTERS)


def text(headings: bool = True) -> str:
    return "\n\n".join((f"{t}\n\n" if headings else "") + "\n\n".join(ps) for t, ps in CHAPTERS)
