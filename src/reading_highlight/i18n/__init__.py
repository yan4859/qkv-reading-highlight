"""介面文字：繁體中文和英文，全部集中在同一個資料夾的 strings.json。

    {"鍵": {"zh-Hant": "…", "en": "…"}}

網頁、匯出的單一網頁、錯誤訊息、命令列、Mac App 都讀這一份；程式裡只寫鍵。
訊息裡的 {name} 會換成參數（數字自動加千分位）；{n|chapter|chapters} 依 n 是不是 1 選單複數。
page.js／app.js／Swift 用同樣的規則，改這裡的規則要一起改。
"""

from __future__ import annotations

import json
import locale
import os
import re
from contextvars import ContextVar
from functools import lru_cache
from pathlib import Path

LANGS = ("zh-Hant", "en")
DEFAULT = "zh-Hant"
_FILE = Path(__file__).with_name("strings.json")
_VAR = re.compile(r"\{(\w+)(?:\|([^|{}]*)\|([^|{}]*))?\}")
_lang: ContextVar[str | None] = ContextVar("rhl_lang", default=None)


@lru_cache(maxsize=1)
def table() -> dict[str, dict[str, str]]:
    return json.loads(_FILE.read_text("utf-8"))


def subset(*prefixes: str) -> dict[str, dict[str, str]]:
    """只取某幾種開頭的鍵，嵌進網頁用：{"zh-Hant": {鍵: 文字}, "en": {…}}。"""
    return {lang: {k: v[lang] for k, v in table().items() if k.startswith(prefixes)} for lang in LANGS}


def normalize(tag: str | None) -> str | None:
    """「zh-TW」「zh_TW.UTF-8」→ zh-Hant；「en-US」→ en；其他 → None。"""
    tag = (tag or "").strip().lower().replace("_", "-")
    if tag.startswith("zh"):
        return "zh-Hant"
    if tag.startswith("en"):
        return "en"
    return None


def from_accept_language(header: str | None) -> str:
    """瀏覽器的語言偏好 → 介面語言。兩種都沒有就用英文（不懂中文的人比較可能看得懂）。"""
    items = []
    for i, part in enumerate((header or "").split(",")):
        tag, _, q = part.partition(";q=")
        try:
            items.append((-float(q or 1), i, tag))
        except ValueError:
            continue
    for _, _, tag in sorted(items):
        if (lang := normalize(tag)):
            return lang
    return "en" if header else DEFAULT


def system_lang() -> str:
    """命令列的語言：RHL_LANG → 設定檔 lang → 系統語系。"""
    if (lang := normalize(os.environ.get("RHL_LANG"))):
        return lang
    from ..paths import local_config

    if (lang := normalize(local_config().get("lang"))):
        return lang
    for k in ("LC_ALL", "LC_MESSAGES", "LANG"):
        if (lang := normalize(os.environ.get(k))):
            return lang
    try:
        return normalize(locale.getlocale()[0]) or DEFAULT
    except ValueError:
        return DEFAULT


def set_lang(lang: str | None) -> None:
    _lang.set(normalize(lang))


def current() -> str:
    return _lang.get() or system_lang()


def fill(text: str, params: dict) -> str:
    def rep(m):
        v = params.get(m.group(1))
        if m.group(2) is not None:
            return m.group(2) if v == 1 else m.group(3)
        if v is None:
            return ""
        return f"{v:,}" if isinstance(v, (int, float)) and not isinstance(v, bool) else str(v)
    return _VAR.sub(rep, text)


def t(key: str, /, *, lang: str | None = None, **params) -> str:
    row = table().get(key)
    if row is None:
        return key
    return fill(row[lang or current()], params)


class RhlError(ValueError):
    """給使用者看的錯誤：code 對應 err.<code>，params 填進訊息。文字到顯示的當下才依語言產生。"""

    status = 400

    def __init__(self, code: str, /, status: int | None = None, **params):
        super().__init__(code)
        self.code, self.params = code, params
        if status:
            self.status = status

    def __str__(self) -> str:
        return t(f"err.{self.code}", **self.params)

    def to_json(self) -> dict:
        return {"code": self.code, "params": self.params, "message": str(self)}
