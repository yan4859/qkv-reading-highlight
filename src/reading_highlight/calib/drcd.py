"""DRCD 挑頭（QRHead 式）和離線篩選（定義 2-7、4-5）。

DRCD 是 CC BY-SA，執行時才下載，不進 repo（第 13 題）。

- 挑頭：訓練集固定種子隨機 1,000 題。每題把段落當文章、問題當查詢，照 ICR 算每個頭的校正後注意力，
  看它落在答案片段上的量；1,000 題平均，取最高的 TOP_K 個頭（QRHead，Wu et al. 2025 的做法，答案片段代替金標文件）。
- 篩選：測試集全部 3,493 題。每段照正式流程斷詞、打分、標示（2-5、2-6），算
  命中率＝答案片段裡至少有一個片語被加粗的題目比例；
  誤淡化率＝答案片段蓋到的片語全部被淡化的題目比例。
"""

from __future__ import annotations

import json
import random
from pathlib import Path

import numpy as np

TOP_K = 16
SELECT_N = 1000
SELECT_SEED = 1216


def load_questions(path: Path) -> list[dict]:
    """攤平成一題一筆：{qid, title, context, question, answer, answer_start, para_key}。"""
    data = json.loads(Path(path).read_text("utf-8"))["data"]
    out = []
    for art in data:
        for pi, para in enumerate(art["paragraphs"]):
            ctx = para["context"]
            for qa in para["qas"]:
                ans = qa["answers"][0]
                s = ans["answer_start"]
                if ctx[s:s + len(ans["text"])] != ans["text"]:
                    continue   # 位置對不上的題目略過（計數在報告裡）
                out.append({"qid": qa["id"], "title": art["title"], "context": ctx, "question": qa["question"],
                            "answer": ans["text"], "answer_start": s, "para_key": para.get("id") or f"{art['id']}_{pi}"})
    return out


def sample_select(questions: list[dict], n: int = SELECT_N, seed: int = SELECT_SEED) -> list[dict]:
    return random.Random(seed).sample(questions, min(n, len(questions)))


def pseudo_text_json(title: str, context: str) -> dict:
    return {"book_title": title, "chapter_title": title,
            "blocks": [{"id": 0, "kind": "para", "level": 0, "text": context, "char_start": 0, "char_end": len(context)}],
            "full_text": context, "stats": {}}


def answer_mask(spans: list, a0: int, a1: int) -> np.ndarray:
    return np.array([sp is not None and sp[0] < a1 and sp[1] > a0 for sp in spans], dtype=bool)


def phrase_overlap(phrases: list[dict], a0: int, a1: int) -> np.ndarray:
    return np.array([p["start"] < a1 and p["end"] > a0 for p in phrases], dtype=bool)


def labels_with_tiebreak(score: np.ndarray, content: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    """2-6 的標示，同分用固定種子隨機打破（避免基準的大量同分都落在段落尾巴）。"""
    from ..score.aggregate import paragraph_labels

    jitter = rng.random(len(score)) * 1e-9 * (np.nanstd(score) if np.isfinite(score).any() else 1.0)
    groups = np.zeros(len(score), dtype=np.int64)
    s = np.where(np.isfinite(score), score + jitter, np.nan)
    return paragraph_labels(s, groups, content)


def outcome(labels: np.ndarray, overlap: np.ndarray, content: np.ndarray) -> tuple[bool, bool]:
    m = overlap & content
    if not m.any():
        return False, False
    hit = bool((labels[m] == "bold").any())
    faded = bool(np.isin(labels[m], ["fade1", "fade2"]).all())
    return hit, faded
