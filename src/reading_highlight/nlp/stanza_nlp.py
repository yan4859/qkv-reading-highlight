"""Stanza 繁體斷詞、詞性、依存句法，再合成片語。

nlp.json 的格式（字元位置都是 text.json 的 full_text 座標）：

    {"model": "stanza zh-hant <版本>", "blocks": [
        {"block_id": 3, "kind": "para", "sentences": [
            {"start": 120, "end": 151,
             "words": [{"id": 1, "text": "經濟", "upos": "NOUN", "xpos": "NN", "deprel": "compound",
                        "head": 2, "start": 120, "end": 122}, ...],
             "phrases": [{"start": 120, "end": 123, "word_ids": [1, 2], "punct": false}, ...]}]}]}

只處理 SCORED_KINDS（標題和段落）；註腳、參考書目不進模型（定義 1-3）。
"""

from __future__ import annotations

import os

from ..extract.model import SCORED_KINDS
from .phrases import MAX_CHARS, build_phrases

PROCESSORS = "tokenize,pos,lemma,depparse"


def default_stanza_dir() -> str:
    from ..paths import data_root

    return os.environ.get("RHL_STANZA_DIR") or str(data_root() / "stanza")


def make_pipeline(stanza_dir: str | None = None, use_gpu: bool = True, lang: str = "zh-hant"):
    import stanza

    if lang == "en":
        from ..model.catalog import STANZA
        from ..model.catalog import stanza_dir as where

        return stanza.Pipeline("en", dir=stanza_dir or str(where("en")), processors=STANZA["en"]["processors"],
                               use_gpu=use_gpu, download_method=None, verbose=False)
    return stanza.Pipeline("zh-hant", dir=stanza_dir or default_stanza_dir(), processors=PROCESSORS,
                           use_gpu=use_gpu, download_method=None, verbose=False)


def analyze_texts(nlp, texts: list[str]) -> list[list[dict]]:
    """每段文字 → 句子清單（位置相對於該段文字）。"""
    import stanza

    docs = nlp([stanza.Document([], text=t) for t in texts]) if texts else []
    out = []
    for d in docs:
        sents = []
        for s in d.sentences:
            words = []
            for w in s.words:
                # Stanza 的多詞 token 很少見於中文；位置取 token 的
                start = w.start_char if w.start_char is not None else w.parent.start_char
                end = w.end_char if w.end_char is not None else w.parent.end_char
                words.append({"id": w.id, "text": w.text, "upos": w.upos, "xpos": w.xpos,
                              "deprel": w.deprel, "head": w.head, "start": start, "end": end})
            if not words:
                continue
            sents.append({"start": words[0]["start"], "end": words[-1]["end"], "words": words,
                          "phrases": build_phrases(words, MAX_CHARS)})
        out.append(sents)
    return out


def analyze_texts_en(nlp, texts: list[str]) -> list[list[dict]]:
    """英文：token 合回讀者眼中的單字，再照英文規則合成片語（phrases_en.py）。"""
    import stanza

    from .phrases_en import build_phrases_en, merge_tokens

    docs = nlp([stanza.Document([], text=t) for t in texts]) if texts else []
    out = []
    for text, d in zip(texts, docs):
        sents = []
        for s in d.sentences:
            tokens = [{"start": t.start_char, "end": t.end_char,
                       "words": [{"id": w.id, "upos": w.upos, "xpos": w.xpos, "deprel": w.deprel, "head": w.head} for w in t.words]}
                      for t in s.tokens]
            words = merge_tokens(text, tokens)
            if words:
                sents.append({"start": words[0]["start"], "end": words[-1]["end"], "words": words, "phrases": build_phrases_en(words)})
        out.append(sents)
    return out


def _shift(sentences: list[dict], offset: int) -> list[dict]:
    for s in sentences:
        s["start"] += offset
        s["end"] += offset
        for w in s["words"]:
            w["start"] += offset
            w["end"] += offset
        for p in s["phrases"]:
            p["start"] += offset
            p["end"] += offset
    return sentences


def analyze_chapter(nlp, text_json: dict, lang: str = "zh-hant") -> dict:
    import stanza

    blocks = [b for b in text_json["blocks"] if b["kind"] in SCORED_KINDS]
    results = (analyze_texts_en if lang == "en" else analyze_texts)(nlp, [b["text"] for b in blocks])
    out_blocks = []
    for b, sents in zip(blocks, results):
        out_blocks.append({"block_id": b["id"], "kind": b["kind"], "sentences": _shift(sents, b["char_start"])})
    return {"model": f"stanza {lang} {stanza.__version__}", "processors": PROCESSORS,
            "phrase_max_chars": MAX_CHARS, "blocks": out_blocks}
