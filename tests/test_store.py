import json

import pytest
import torch

from reading_highlight.store import ChapterStore, open_chapters


@pytest.fixture
def ch(tmp_path):
    return ChapterStore.create(tmp_path, "睡眠-01", {"book": "斯坦福的完美睡眠法", "chapter_index": 1})


def test_create_and_reopen(tmp_path, ch):
    again = ChapterStore(tmp_path / "睡眠-01")
    m = again.manifest
    assert m["chapter_id"] == "睡眠-01"
    assert m["source"]["book"] == "斯坦福的完美睡眠法"
    assert m["schema_version"] == 1
    with pytest.raises(FileExistsError):
        ChapterStore.create(tmp_path, "睡眠-01", {})


def test_bad_id_and_escape(tmp_path, ch):
    with pytest.raises(ValueError):
        ChapterStore.create(tmp_path, "../x", {})
    with pytest.raises(ValueError):
        ch.write_json("../outside.json", {}, step="t")
    with pytest.raises(ValueError):
        ch.write_json("manifest.json", {}, step="t")


def test_json_roundtrip_and_manifest(ch):
    text = {"title": "第一章", "paragraphs": [{"id": 0, "text": "睡眠不足的長期影響"}]}
    ch.write_json("text.json", text, step="抽文字", params={"format": "epub"})
    assert ch.read_json("text.json") == text
    m = ch.manifest
    assert m["files"]["text.json"]["step"] == "抽文字"
    assert len(m["files"]["text.json"]["sha256"]) == 64
    assert m["steps"]["抽文字"]["params"] == {"format": "epub"}
    # 中文直接存，不轉成 \\u 跳脫，人可以直接讀
    assert "睡眠不足" in (ch.path / "text.json").read_text("utf-8")


def test_table_roundtrip(ch):
    rows = [{"phrase_id": i, "text": t, "score": s} for i, (t, s) in enumerate([("研究人員", 0.9), ("發現了", 0.2)])]
    ch.write_table("scores/qwen/phrase.parquet", rows, step="打分數")
    t = ch.read_table("scores/qwen/phrase.parquet")
    assert t.to_pylist() == rows
    t2 = ch.read_table("scores/qwen/phrase.parquet", columns=["score"])
    assert t2.column_names == ["score"]


def test_bf16_tensors_exact_and_partial_read(ch):
    g = torch.Generator().manual_seed(0)
    q = torch.randn(28, 300, 128, generator=g).to(torch.bfloat16)   # [頭, token, 維度]
    k = torch.randn(4, 300, 128, generator=g).to(torch.bfloat16)
    ch.write_tensors("qkv/qwen/layer_00.safetensors", {"q": q, "k": k}, step="前向",
                     metadata={"model": "Qwen2.5-7B-Instruct"})
    got = ch.read_tensors("qkv/qwen/layer_00.safetensors")
    assert got["q"].dtype == torch.bfloat16
    assert torch.equal(got["q"], q) and torch.equal(got["k"], k)
    only_k = ch.read_tensors("qkv/qwen/layer_00.safetensors", keys=["k"])
    assert list(only_k) == ["k"]
    part = ch.read_tensor_rows("qkv/qwen/layer_00.safetensors", "q", 100, 150)
    assert torch.equal(part, q[:, 100:150, :])


def test_verify_detects_change_and_loss(ch):
    ch.write_json("a.json", {"x": 1}, step="t")
    ch.write_json("b.json", {"y": 2}, step="t")
    assert ch.verify() == []
    (ch.path / "a.json").write_text(json.dumps({"x": 2}), "utf-8")
    (ch.path / "b.json").unlink()
    problems = ch.verify()
    assert "內容被改過：a.json" in problems and "遺失：b.json" in problems


def test_no_tmp_left_and_open_chapters(tmp_path, ch):
    ch.write_json("text.json", {"a": 1}, step="t")
    ChapterStore.create(tmp_path, "經濟-05", {})
    assert not list(tmp_path.rglob("*.tmp"))
    assert [c.path.name for c in open_chapters(tmp_path)] == ["睡眠-01", "經濟-05"]
    assert open_chapters(tmp_path / "nope") == []
