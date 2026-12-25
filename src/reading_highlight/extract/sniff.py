"""看內容判斷檔案是什麼，不看副檔名（改錯副檔名也讀得到），不支援的講清楚原因和怎麼辦。"""

from __future__ import annotations

import re
import zipfile
from pathlib import Path

from ..i18n import RhlError

MAX_UNPACKED = 2 * 2**30        # 解開後的總大小上限（擋壓縮炸彈）
MAX_TEXT_BYTES = 50 * 2**20
_IMAGES = (b"\x89PNG", b"\xff\xd8\xff", b"GIF8", b"BM", b"II*\x00", b"MM\x00*")
_ARCHIVES = (b"Rar!", b"7z\xbc\xaf", b"\x1f\x8b", b"BZh", b"\xfd7zXZ")
# 字型混淆不是 DRM：這兩種加密演算法只打亂內嵌字型
_FONT_ONLY = ("http://www.idpf.org/2008/embedding", "http://ns.adobe.com/pdf/enc#RC")


def sniff(path: Path) -> str:
    """回傳 epub、docx、md、txt；其他的丟 RhlError。"""
    size = path.stat().st_size
    if size == 0:
        raise RhlError("empty_file")
    with open(path, "rb") as f:
        head = f.read(4096)
    if head[:4] == b"%PDF" or b"%PDF-" in head[:1024]:
        raise RhlError("pdf")
    if head.startswith(_IMAGES) or (head[:4] == b"RIFF" and head[8:12] == b"WEBP") or head[4:12] in (b"ftypheic", b"ftypavif", b"ftypmif1"):
        raise RhlError("image")
    if head[60:68] in (b"BOOKMOBI", b"TEXtREAd") or head.startswith(b"TPZ") or b"CONT\x02\x00" == head[:6]:
        raise RhlError("kindle")
    if head.startswith(b"\xd0\xcf\x11\xe0"):
        raise RhlError("old_office")
    if head.startswith(b"{\\rtf"):
        raise RhlError("rtf")
    if head.startswith(_ARCHIVES):
        raise RhlError("archive")
    if head.startswith(b"PK"):
        return _zip_kind(path)
    if path.suffix.lower() in (".epub", ".docx"):
        raise RhlError("bad_epub" if path.suffix.lower() == ".epub" else "bad_docx")
    if size > MAX_TEXT_BYTES:
        raise RhlError("text_too_big", mb=MAX_TEXT_BYTES // 2**20)
    utf16 = head[:2] in (b"\xff\xfe", b"\xfe\xff")
    if (b"\x00" in head and not utf16) or sum(c < 9 or 13 < c < 27 for c in head) > len(head) * 0.02 and not utf16:
        raise RhlError("binary")
    if re.match(rb"\s*(<\?xml|<!doctype html|<html)", head, re.I):
        raise RhlError("html_file")
    return "md" if path.suffix.lower() in (".md", ".markdown", ".mdown") else "txt"


def _zip_kind(path: Path) -> str:
    try:
        with zipfile.ZipFile(path) as z:
            infos = z.infolist()
            names = {i.filename for i in infos}
            if sum(i.file_size for i in infos) > MAX_UNPACKED:
                raise RhlError("too_big_unpacked")
            mimetype = z.read("mimetype")[:60].strip() if "mimetype" in names else b""
            if "META-INF/container.xml" in names or mimetype == b"application/epub+zip":
                if "META-INF/container.xml" not in names:
                    raise RhlError("bad_epub")
                if _has_drm(z, names):
                    raise RhlError("drm")
                return "epub"
            if "word/document.xml" in names:
                return "docx"
            if any(n.startswith(("xl/", "ppt/")) for n in names) or mimetype.startswith(b"application/vnd.oasis"):
                raise RhlError("other_office")
    except RhlError:
        raise
    except Exception:  # noqa: BLE001 — 壞掉的壓縮檔會丟出各種例外
        raise RhlError("bad_docx" if path.suffix.lower() == ".docx" else "bad_epub" if path.suffix.lower() == ".epub"
                       else "archive") from None
    raise RhlError("bad_epub" if path.suffix.lower() == ".epub" else "archive")


def _has_drm(z: zipfile.ZipFile, names: set[str]) -> bool:
    if "META-INF/rights.xml" in names or "META-INF/sinf.xml" in names or "META-INF/license.lcpl" in names:
        return True
    if "META-INF/encryption.xml" not in names:
        return False
    xml = z.read("META-INF/encryption.xml").decode("utf-8", "replace")
    algos = re.findall(r"EncryptionMethod[^>]*Algorithm\s*=\s*[\"']([^\"']+)", xml)
    return any(a not in _FONT_ONLY for a in algos) or ("EncryptedData" in xml and not algos)
