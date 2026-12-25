"""signals.py 裡不需要 torch 的部分：網頁伺服器不用為了這些載入模型套件。"""

from __future__ import annotations

import unicodedata

GOAL_MAX_CHARS = 200     # 讀者目標太長會擠掉標題，也可能超過留給查詢的長度


def is_punct_text(s: str) -> bool:
    s = s.strip()
    return not s or all(unicodedata.category(c)[0] in "PZS" or c.isspace() for c in s)
