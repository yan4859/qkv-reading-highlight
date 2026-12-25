"""英文書（實驗，工作單第 28 條）：單字不切開、片語規則、整條流程；中文的規則不經過這裡。"""
from __future__ import annotations

import io
import re
import zipfile

import pytest
from books import CHAPTERS, EN_CHAPTERS, make_epub
from server import Live
from test_chain_basic import expected, marked

from reading_highlight.mark.labels import DEFAULTS
from reading_highlight.mark.lang import document_language
from reading_highlight.nlp.phrases_en import MAX_CONTENT, MAX_WORDS, build_phrases_en, merge_tokens


def toks(text: str, spec: list[tuple]) -> list[dict]:
    """[(token 文字, [(upos, deprel, head), …])] → 斷詞器的格式。"""
    out, pos, n = [], 0, 0
    for tok, words in spec:
        a = text.index(tok, pos)
        pos = a + len(tok)
        ws = []
        for upos, rel, head in words:
            n += 1
            ws.append({"id": n, "upos": upos, "xpos": "", "deprel": rel, "head": head})
        out.append({"start": a, "end": pos, "words": ws})
    return out


def phrases(text, spec):
    ws = merge_tokens(text, toks(text, spec))
    return [w["text"] for w in ws], [text[p["start"]:p["end"]] for p in build_phrases_en(ws)]


def test_contractions_and_negation_stay_whole():
    words, ph = phrases("The gas doesn't escape at once.", [
        ("The", [("DET", "det", 2)]), ("gas", [("NOUN", "nsubj", 5)]), ("doesn't", [("AUX", "aux", 5), ("PART", "advmod", 5)]), ("escape", [("VERB", "root", 0)]),
        ("at", [("ADP", "case", 7)]), ("once", [("ADV", "advmod", 5)]), (".", [("PUNCT", "punct", 5)])])
    assert words == ["The", "gas", "doesn't", "escape", "at", "once", "."]
    assert ph == ["The gas", "doesn't escape", "at once", "."]          # 否定詞和動詞在一起，不會單獨被淡掉


def test_hyphens_slashes_numbers_quotes():
    P = [("PUNCT", "punct", 1)]
    text = '"The well-risen, state-of-the-art and/or $4.50 loaf\'s 50% off," she said.'
    pieces = re.findall(r"\w+(?:\.\d+)?|[^\w\s]", text)
    spec = [(p, [("NOUN", "dep", 1)] if p[0].isalnum() else P) for p in pieces]
    words = [w["text"] for w in merge_tokens(text, toks(text, spec))]
    assert words == ['"', "The", "well-risen", ",", "state-of-the-art", "and/or", "$4.50", "loaf's", "50%", "off", ",", '"', "she", "said", "."]


def test_noun_phrases_prepositions_and_length():
    _, ph = phrases("She gave up after the first very warm week of June", [
        ("She", [("PRON", "nsubj", 2)]), ("gave", [("VERB", "root", 0)]), ("up", [("ADP", "compound:prt", 2)]), ("after", [("ADP", "case", 9)]), ("the", [("DET", "det", 9)]),
        ("first", [("ADJ", "amod", 9)]), ("very", [("ADV", "advmod", 8)]), ("warm", [("ADJ", "amod", 9)]), ("week", [("NOUN", "obl", 2)]), ("of", [("ADP", "case", 11)]), ("June", [("PROPN", "nmod", 9)])])
    assert ph == ["She", "gave up", "after the first very warm week", "of June"]
    n = 9
    text = " ".join(f"big{i}" for i in range(n)) + " house"
    ws = merge_tokens(text, toks(text, [(f"big{i}", [("ADJ", "amod", n + 1)]) for i in range(n)] + [("house", [("NOUN", "root", 0)])]))
    ph = build_phrases_en(ws)
    assert all(len(p["word_ids"]) <= MAX_WORDS and len(p["word_ids"]) <= MAX_CONTENT for p in ph)
    assert "".join(text[p["start"]:p["end"]] for p in ph).replace(" ", "") == text.replace(" ", "")


def test_language_detection_for_mixed_books():
    en, zh = " ".join(p for _, ps in EN_CHAPTERS for p in ps), "".join(p for _, ps in CHAPTERS for p in ps)
    assert document_language(en) == "en" and document_language(zh) == "zh-hant"
    assert document_language(zh + " The theory of attachment, Bowlby 1969.") == "zh-hant"     # 中文書裡夾英文
    assert document_language(en + "麵包") == "en" and document_language("Bread rises because the yeast is alive.") == "en"
    assert document_language("Der Teig geht auf, weil die Hefe lebt und den Zucker im Mehl frisst. " * 4) == "other"


@pytest.fixture
def live(tmp_path):
    s = Live(tmp_path / "data")
    yield s
    s.stop()


def test_28_english_book_whole_flow(live, tmp_path):
    src = make_epub(tmp_path / "bread.epub", EN_CHAPTERS, title="The Life of Bread", lang="en")
    doc = live.upload(src)
    assert doc["lang"] == "en" and [u["title"] for u in doc["units"]] == [t for t, _ in EN_CHAPTERS]
    live.run(doc["id"])
    page = live.page(doc["id"])
    assert page["lang"] == "en"
    for S in ({}, {"level": "word", "bold": 30}, {"level": "sentence"}):
        _, _, data = live.export(doc["id"], format="epub", versions=[{"settings": S}])
        assert list(marked(data).values()) == expected(page, {**DEFAULTS, **S})
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            raw = z.read("OEBPS/c1.xhtml").decode()
        assert not re.search(r'<span class="rhl-\w+">\s|\s</span>', raw)                      # 標示的頭尾不包空白
        assert not re.search(r"\w<span|</span>\w", raw)                                       # 沒有切在單字中間
    # 自動判斷錯了可以自己改；中文書的語言沒有被影響
    assert live.call("POST", f"/api/docs/{doc['id']}", {"lang": "zh-hant"})["doc"]["lang"] == "zh-hant"
    r = live.call("POST", "/v1/mark", {"title": "Bread", "text": EN_CHAPTERS[0][1][0]})
    assert r["lang"] == "en" and r["segments"]
