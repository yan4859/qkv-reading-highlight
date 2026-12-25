"""假的運算程式：和真的 worker 走同一套檔案協定、同一個後段，只是斷詞和分數用簡單規則算（不載入模型）。

分數由文字內容決定，所以同一章每次都一樣。文字裡放記號可以模擬各種狀況：
【顯存不夠】【當掉】【磁碟滿】：跑到那一章就出事；設了 RHL_FAKE_ONCE（資料夾）時只出事一次。
RHL_FAKE_DELAY：每章花幾秒。RHL_FAKE_LOG：每算一章記一行，用來檢查有沒有重複算。
"""
import errno
import hashlib
import os
import re
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from reading_highlight.mark.worker import WorkerError, finish_unit, main  # noqa: E402

TOKEN = re.compile(r"[A-Za-z0-9’'-]+|[\u3400-\u9fff\U00020000-\U0003ffff]{1,2}|\S")


def h(*parts) -> float:
    return int.from_bytes(hashlib.md5("|".join(map(str, parts)).encode()).digest()[:4], "big") / 2**32


def parse(u: dict) -> dict:
    blocks = []
    for b in u["blocks"]:
        if b["kind"] not in ("heading", "para"):
            continue
        sents, pos = [], 0
        for part in re.split(r"(?<=[。！？!?])|(?<=\.)\s", b["text"]):
            if not part:
                continue
            a = b["text"].index(part, pos)
            pos = a + len(part)
            ws = [{"id": i + 1, "text": m.group(), "start": b["char_start"] + a + m.start(), "end": b["char_start"] + a + m.end(),
                   "upos": "NOUN" if m.group()[0].isalnum() else "PUNCT", "xpos": "NN"} for i, m in enumerate(TOKEN.finditer(part))]
            if not ws:
                continue

            def group(n):
                out = []
                for w in ws:
                    punct = w["upos"] == "PUNCT"
                    if out and not punct and not out[-1]["punct"] and len(out[-1]["word_ids"]) < n:
                        out[-1]["end"] = w["end"]
                        out[-1]["word_ids"].append(w["id"])
                    else:
                        out.append({"start": w["start"], "end": w["end"], "word_ids": [w["id"]], "punct": punct})
                return out
            sents.append({"start": ws[0]["start"], "end": ws[-1]["end"], "words": ws, "phrases": group(2), "vphrases": group(3)})
        blocks.append({"block_id": b["id"], "kind": b["kind"], "sentences": sents})
    return {"blocks": blocks}


def trouble(text: str) -> None:
    for mark in ("【顯存不夠】", "【當掉】", "【磁碟滿】"):
        if mark not in text:
            continue
        once = os.environ.get("RHL_FAKE_ONCE")
        if once:
            flag = Path(once) / hashlib.md5(mark.encode()).hexdigest()
            if flag.exists():
                continue
            flag.touch()
        if mark == "【顯存不夠】":
            raise MemoryError
        if mark == "【當掉】":
            print("Segmentation fault", flush=True)
            os._exit(139)
        raise OSError(errno.ENOSPC, "No space left on device")


def run(inp, *, log, progress, sink):
    delay = float(os.environ.get("RHL_FAKE_DELAY", "0"))
    opts, units = inp["options"], inp["units"]
    if opts.get("model") == "missing/model":
        raise WorkerError("model_missing", model="missing/model")
    progress("nlp", 0, len(units), "")
    for i, u in enumerate(units):
        progress("model", i, len(units), u["chapter_title"])
        end = time.time() + delay
        while time.time() < end:
            time.sleep(0.02)
        trouble(u["full_text"])
        nj = parse(u)
        sig = {k: np.full(len(u["full_text"]), np.nan) for k in ("icr_sel", "lookback", "freq", "titlechar", *opts.get("with", []))}
        for b in nj["blocks"]:
            for s in b["sentences"]:
                for w in s["words"]:
                    for k, v in sig.items():
                        if w["upos"] != "PUNCT" and h("skip", k, w["text"]) > 0.03:
                            v[w["start"]:w["end"]] = h(k, w["text"], u["book_title"], u["chapter_title"], opts.get("goal", "") if k == "icr_sel" else "")
        if os.environ.get("RHL_FAKE_LOG"):
            with open(os.environ["RHL_FAKE_LOG"], "a") as f:
                f.write(f"{u['book_title']}|{u['chapter_title']}|{opts.get('goal', '')}\n")
        sink(i, finish_unit(u, nj, sig, {"groups": 1, "tokens": len(u["full_text"]), "queries": 1, "chunks": [], "peak_vram_bytes": 0}))
        progress("model", i + 1, len(units), u["chapter_title"])
    return {"schema": 2, "model": opts.get("model"), "options": opts, "timing": {}, "units": []}


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:], runner=run))
