"""標示策略的登記表。策略的產出只有一種東西：每個字一個分數。

兩層：
- 訊號（signal）：某個「計算者」（Provider）替每個字算出的分數，例如標題相關度、詞頻。
- 方法（method）：使用者選的標示方法＝用哪幾種訊號、各多少權重。

共用的後段（對齊到詞／片語／句 → 章內百分位 → 粗／淡級別 → 網頁或 epub）只讀這裡的定義，
不知道任何一種訊號是怎麼算的。加一種策略只要：在 METHODS 加一筆、（需要新訊號時）用 @provider 登記計算者。
網頁把方法定義一起嵌進資料，page.js 照同一份定義算，不另外寫公式。

名稱和說明在 i18n 的 method.<id>.name／.desc、signal.<id>。
"""

from __future__ import annotations

from typing import Callable

# w：訊號 → 權重。mix：兩種訊號的比例可以用滑桿調時，滑桿對應的設定鍵（第一種訊號佔幾 %）。
# tie：同分時照位置（"pos"）或固定的隨機順序（"rand"，詞頻這類同分很多的用，免得粗體都擠在段首）。
# extra：要另外勾選才算。hidden：只有接上了才看得到，不列在選單。
METHODS: dict[str, dict] = {
    "attn": {"w": [["icr_sel", 50], ["lookback", 50]], "mix": "wIcr", "tie": "pos"},      # 定義 2-5
    "icr_sel": {"w": [["icr_sel", 100]], "tie": "rand"},
    "freq": {"w": [["freq", 100]], "tie": "rand"},
    "titlechar": {"w": [["titlechar", 100]], "tie": "rand"},
    "embed": {"w": [["embed", 100]], "tie": "rand", "extra": True},
    "cppl": {"w": [["cppl", 100]], "tie": "rand", "extra": True},
    "gptsm": {"w": [["gptsm", 100]], "tie": "rand", "extra": True, "hidden": True},         # 要花錢，成品裡不跑
}
SIGNALS = ["icr_sel", "lookback", "freq", "titlechar", "embed", "cppl", "gptsm"]   # 給人看的順序
EXTRA_METHODS = tuple(k for k, m in METHODS.items() if m.get("extra") and not m.get("hidden"))


def weights(method: str, S: dict) -> list[tuple[str, float]]:
    """這個方法在目前設定下，每種訊號的權重（0～1，加起來是 1）。"""
    return weights_of(METHODS[method], S)


def weights_of(m: dict, S: dict) -> list[tuple[str, float]]:
    if m.get("mix") and len(m["w"]) == 2:
        w = S[m["mix"]] / 100
        return [(m["w"][0][0], w), (m["w"][1][0], 1 - w)]
    return [(k, v / 100) for k, v in m["w"]]


def methods_for(signals) -> list[dict]:
    """這份分數能用的方法（需要的訊號都有），網頁和 epub 用的同一份定義。"""
    have = set(signals)
    return [{"id": k, "w": m["w"], "tie": m["tie"], **({"mix": m["mix"]} if m.get("mix") else {})}
            for k, m in METHODS.items() if all(s in have for s, _ in m["w"])]


# ---------------------------------------------------------------- 計算者

class Provider:
    """算某幾種訊號。worker 對每個單位呼叫 unit()，拿回 {訊號: 每個字的分數（NaN＝沒有）}。

    after=True 的在主模型釋放顯存之後才跑（它自己要載另一個模型）。
    """
    name = ""
    after = False

    def __init__(self, ctx):
        self.ctx = ctx

    def setup(self) -> None: ...

    def unit(self, i: int) -> dict: ...

    def close(self) -> None: ...


_PROVIDERS: dict[str, tuple[Callable, tuple[str, ...], str | None]] = {}


def provider(name: str, signals: tuple[str, ...], when: str | None = None):
    """登記計算者。when：選項 with 裡有這個字才跑；None＝每次都跑。"""
    def deco(cls):
        cls.name = name
        _PROVIDERS[name] = (cls, signals, when)
        return cls
    return deco


def providers_for(extra) -> list[Callable]:
    from . import providers  # noqa: F401 — 匯入時登記

    extra = set(extra)
    return [cls for cls, _, when in _PROVIDERS.values() if when is None or when in extra]
