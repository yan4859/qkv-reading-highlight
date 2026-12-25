"""產生單一網頁（定義 6-2、6-3、7-7、7-8）。

網頁裡放的是每個單位在章內的百分位（詞、片語、句三層），標示級別由網頁的程式即時算：
滑桿、方法、單位、每句粗體上限一改，畫面就跟著變，不用重跑模型。
CSS 和 JS 在同一個資料夾的 page.css、page.js、compare.js（盲比），產生時直接塞進網頁，所以只有一個檔案。
"""

from __future__ import annotations

import datetime as _dt
import html
import json
from pathlib import Path

from .. import i18n
from .levels import LEVELS
from .strategies import SIGNALS, methods_for

HERE = Path(__file__).resolve().parent



def _pct_ints(vals: list) -> list[int]:
    return [-1 if v is None else int(round(v * 1000)) for v in vals]


def compact_unit(r: dict) -> dict:
    """worker 的一個單位 → 網頁和 epub 用的精簡版：各層的位置＋整數百分位。書庫存的就是這個。"""
    lv = {}
    for name in LEVELS:
        if name in r["levels"]:
            L = r["levels"][name]
            lv[name] = {"s": L["start"], "e": L["end"], "b": L["block"], "n": L["sent"], "c": L["content"],
                        "p": {k: _pct_ints(L["pct"][k]) for k in SIGNALS if k in L["pct"]}}
    return {"lv": lv, "tokens": r.get("tokens"), "groups": r.get("groups")}


def page_unit(title: str, ancestors: list[str], text_json: dict, compact: dict, index: int | None = None) -> dict:
    blocks = [[b.get("orig_kind", b["kind"]), b.get("level") or 0, b["text"], b["kind"]] for b in text_json["blocks"]]
    return {"title": title, "anc": ancestors, "blocks": blocks, **compact, **({"i": index} if index else {})}


def make_page(book: str, page_units: list[dict], *, source_name: str, key: str, model: str | None = None,
              cmd: str | None = None, lang: str = "zh-hant", app: dict | None = None, settings: dict | None = None,
              goal: str = "") -> dict:
    """整頁的資料。app：由服務開的網頁才有（書庫、匯出、切換結果）；單獨的網頁檔沒有。"""
    have = set(page_units[0]["lv"]["phrase"]["p"]) if page_units else set()
    signals = [s for s in SIGNALS if all(s in u["lv"]["phrase"]["p"] for u in page_units)] if have else []
    return {"book": book, "source": source_name, "key": key, "model": model, "cmd": cmd, "lang": lang, "goal": goal,
            "generated": _dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
            "signals": signals, "methods": methods_for(signals), "units": page_units,
            **({"app": app} if app else {}), **({"settings": settings} if settings else {})}


def page_data(book_title: str, units, inp: dict, res: dict, *, source_name: str, key: str,
              cmd: str | None = None, lang: str = "zh-hant") -> dict:
    pages = [page_unit(u.title, u.ancestors, tj, compact_unit(r)) for u, tj, r in zip(units, inp["units"], res["units"])]
    return make_page(book_title, pages, source_name=source_name, key=key, model=res.get("model"), cmd=cmd, lang=lang,
                     goal=inp.get("options", {}).get("goal") or "")


def render_html(book_title: str, units, inp: dict, res: dict, *, source_name: str, key: str,
                cmd: str | None = None, ui: str | None = None, lang: str = "zh-hant") -> str:
    return page_html(page_data(book_title, units, inp, res, source_name=source_name, key=key, cmd=cmd, lang=lang), ui)


def script_json(obj) -> str:
    """放進 <script> 的 JSON：< 全部跳脫，書裡有 </script> 或 <!-- 也不會跑出來。"""
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c") \
        .replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")


def page_html(data: dict, ui: str | None = None) -> str:
    """ui：介面語言；None＝照瀏覽器的語言，讀者可以在頁面上切換。"""
    css = (HERE / "page.css").read_text("utf-8")
    js = (HERE.parent / "i18n" / "i18n.js").read_text("utf-8") + "\n" + (HERE / "compare.js").read_text("utf-8") + "\n" + (HERE / "page.js").read_text("utf-8")
    strings = script_json({"ui": ui, "t": i18n.subset("page.", "cmp.", "method.", "signal.", "level.", "preset.", "unit.", "lang.",
                                                      *(("err.", "app.") if data.get("app") else ()))})
    title = html.escape(f"{data['book']}{i18n.t('page.title_suffix', lang=ui)}")
    doc_lang = "en" if data.get("lang") == "en" else "zh-Hans" if data.get("lang") == "zh-hans" else "zh-Hant"
    return (f"<!DOCTYPE html>\n<html lang=\"{doc_lang}\">\n<head>\n<meta charset=\"utf-8\">\n"
            f"<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">\n<title>{title}</title>\n"
            f"<style>\n{css}\n</style>\n</head>\n<body>\n"
            f"<div id=\"app\"></div>\n"
            f"<script type=\"application/json\" id=\"rhl-data\">{script_json(data)}</script>\n"
            f"<script>\nwindow.RHL_I18N={strings};\n{js}\n</script>\n</body>\n</html>\n")
