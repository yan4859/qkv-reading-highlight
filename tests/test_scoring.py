"""階段 2、4、5 的純邏輯測試（不需要模型、不需要 GPU）。"""

import numpy as np

from reading_highlight.calib import drcd as D
from reading_highlight.model.forward import _to_full, model_text
from reading_highlight.nlp.phrases import build_phrases, char_units, check_phrases
from reading_highlight.score import aggregate as A
from reading_highlight.score.signals import heading_paths, is_punct_text, title_char_match, word_frequency


def W(i, text, upos, xpos, deprel, head, start):
    return {"id": i, "text": text, "upos": upos, "xpos": xpos, "deprel": deprel, "head": head,
            "start": start, "end": start + len(text)}


# 「我們已經買了三本很厚的新書。」Stanza 實際的分析
SENT = [W(1, "我們", "PRON", "PRP", "nsubj", 3, 0), W(2, "已經", "ADV", "RB", "advmod", 3, 2),
        W(3, "買", "VERB", "VV", "root", 0, 4), W(4, "了", "AUX", "AS", "aux", 3, 5),
        W(5, "三", "NUM", "CD", "nummod", 9, 6), W(6, "本", "NOUN", "NNB", "clf", 5, 7),
        W(7, "很厚", "ADJ", "JJ", "amod", 9, 8), W(8, "的", "SCONJ", "DEC", "mark:rel", 7, 10),
        W(9, "新書", "NOUN", "NN", "obj", 3, 11), W(10, "。", "PUNCT", ".", "punct", 3, 13)]
TEXT = "我們已經買了三本很厚的新書。"


def phrase_texts(words, text):
    return [text[p["start"]:p["end"]] for p in build_phrases(words)]


def test_function_words_attach_and_modifiers_merge():
    assert phrase_texts(SENT, TEXT) == ["我們", "已經", "買了", "三本很厚的新書", "。"]


def test_suffix_and_compound():
    text = "英國經濟學家"
    words = [W(1, "英國", "PROPN", "NNP", "nmod", 4, 0), W(2, "經濟", "NOUN", "NN", "compound", 3, 2),
             W(3, "學", "PART", "SFN", "compound", 4, 4), W(4, "家", "PART", "SFN", "root", 0, 5)]
    assert phrase_texts(words, text) == ["英國經濟學家"]


def test_max_eight_units_and_latin_words_count_as_one():
    assert char_units("Theory of") == 2
    assert char_units("經濟學家") == 4
    # 9 個字的複合名詞不能合成一個片語
    text = "一二三四五六七八九"
    words = [W(1, "一二三四五", "NOUN", "NN", "compound", 2, 0), W(2, "六七八九", "NOUN", "NN", "root", 0, 5)]
    assert phrase_texts(words, text) == ["一二三四五", "六七八九"]


def test_check_phrases_rebuilds_text():
    phrases = build_phrases(SENT)
    st = check_phrases(TEXT, [{"start": 0, "end": len(TEXT), "phrases": phrases}])
    assert st["rebuilt_ok"] and st["over_max_merged"] == 0 and st["phrases"] == 4


def text_json():
    blocks = [{"id": 0, "kind": "heading", "level": 1, "text": "第1章 稀少", "char_start": 0, "char_end": 6},
              {"id": 1, "kind": "para", "level": 0, "text": "甲乙丙。", "char_start": 7, "char_end": 11},
              {"id": 2, "kind": "note", "level": 0, "text": "註", "char_start": 12, "char_end": 13},
              {"id": 3, "kind": "heading", "level": 2, "text": "機會成本", "char_start": 14, "char_end": 18},
              {"id": 4, "kind": "para", "level": 0, "text": "丁戊。", "char_start": 19, "char_end": 22}]
    full = "第1章 稀少\n甲乙丙。\n註\n機會成本\n丁戊。"
    return {"book_title": "書", "chapter_title": "第1章", "blocks": blocks, "full_text": full}


def test_heading_paths():
    p = heading_paths(text_json())
    assert p[0] == "書"
    assert p[1] == "書 › 第1章 稀少"
    assert p[4] == "書 › 第1章 稀少 › 機會成本"
    assert 2 not in p   # 註腳不進模型


def test_model_text_skips_notes_and_maps_back():
    tj = text_json()
    doc, segs = model_text(tj)
    assert "註" not in doc
    i = doc.index("丁")
    assert tj["full_text"][_to_full(i, segs, start=True)] == "丁"


def test_percentile_and_labels():
    v = np.array([5.0, 1.0, 3.0, np.nan, 3.0])
    p = A.percentile(v, np.ones(5, dtype=bool))
    assert np.isnan(p[3]) and p[0] > p[2] == p[4] > p[1]
    # 20 個片語的段：2 粗、3 淡 1、3 淡 2
    final = np.arange(20, dtype=float)
    lab = A.paragraph_labels(final, np.zeros(20, dtype=int), np.ones(20, dtype=bool))
    assert list(lab).count("bold") == 2 and set(lab[18:]) == {"bold"}
    assert list(lab).count("fade2") == 3 and set(lab[:3]) == {"fade2"}
    assert list(lab).count("fade1") == 3 and set(lab[3:6]) == {"fade1"}
    # 3 個片語的段：至少 1 個粗體（和 20% 上限衝突時取至少 1 個）
    lab = A.paragraph_labels(np.array([1.0, 2.0, 3.0]), np.zeros(3, dtype=int), np.ones(3, dtype=bool))
    assert list(lab).count("bold") == 1 and lab[2] == "bold"


def test_tokens_to_chars_and_mean():
    c = A.tokens_to_chars(np.array([1.0, 3.0]), [[0, 2], [1, 3]], 4)
    assert c[0] == 1 and c[1] == 2 and c[2] == 3 and np.isnan(c[3])
    assert A.mean_over(c, 0, 4) == 2


def test_baselines():
    words = [{"text": "資源", "upos": "NOUN"}, {"text": "的", "upos": "PART"}, {"text": "資源", "upos": "NOUN"}]
    assert list(word_frequency("", words)) == [2, 0, 2]
    tc = title_char_match("成本高。", {0: "機會成本"}, np.zeros(4, dtype=int))
    assert list(tc[:3]) == [1, 1, 0] and np.isnan(tc[3])
    assert is_punct_text("。\n") and not is_punct_text("a")


def test_drcd_outcome():
    content = np.array([True, True, True, False])
    overlap = np.array([False, True, True, False])
    assert D.outcome(np.array(["none", "bold", "fade1", "none"]), overlap, content) == (True, False)
    assert D.outcome(np.array(["bold", "fade1", "fade2", "none"]), overlap, content) == (False, True)
    assert list(D.answer_mask([None, [0, 2], [2, 4]], 1, 2)) == [False, True, False]
