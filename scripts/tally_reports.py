"""統計 GitHub 上「哪個方法好」的回報（method-report 標籤的 issue）。

    python scripts/tally_reports.py             # 用 gh 讀 yan4859/qkv-reading-highlight
    python scripts/tally_reports.py --file a.json   # 讀存好的 gh issue list --json author,body 結果

閱讀頁的票是累積的，同一個人再回報會包含前一次，所以同一人、同語言、同模型只取最新一份。
"""

from __future__ import annotations

import collections
import json
import re
import subprocess
import sys

REPO = "yan4859/qkv-reading-highlight"
HEAD = re.compile(r"rhl-compare v1 \| lang=(\S+) \| model=(\S+)")
LINE = re.compile(r"^(method|level) (\w+) vs (\w+): (\d{1,4}) / (\d{1,4}) / (\d{1,4})\s*$", re.M)


def tally(issues: list[dict]) -> dict:
    """issues 由新到舊。回傳 {(語言, 模型): {"people": n, "pairs": {(種類, a, b): [a 贏, 差不多, b 贏]}}}"""
    seen, out = set(), {}
    for it in issues:
        body = it.get("body") or ""
        if not (h := HEAD.search(body)):
            continue
        who = (it["author"]["login"], *h.groups())
        rows = {m[:3]: [int(x) for x in m[3:]] for m in LINE.findall(body)}
        if who in seen or not rows:
            continue
        seen.add(who)
        g = out.setdefault(h.groups(), {"people": 0, "pairs": collections.defaultdict(lambda: [0, 0, 0])})
        g["people"] += 1
        for k, v in rows.items():
            g["pairs"][k] = [x + y for x, y in zip(g["pairs"][k], v)]
    return out


def main() -> int:
    if "--file" in sys.argv:
        raw = open(sys.argv[sys.argv.index("--file") + 1], encoding="utf-8").read()
    else:
        raw = subprocess.run(["gh", "issue", "list", "-R", REPO, "--label", "method-report", "--state", "all", "--limit", "1000", "--json", "author,body"],
                             check=True, capture_output=True, text=True).stdout
    got = tally(json.loads(raw))
    if not got:
        print("還沒有回報")
    for (lang, model), g in sorted(got.items()):
        print(f"\n{lang}｜{model}｜{g['people']} 人")
        for (kind, a, b), (x, same, y) in sorted(g["pairs"].items()):
            print(f"  {kind:6} {a:>8} {x:4} 勝｜差不多 {same:4}｜{y:4} 勝 {b}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
