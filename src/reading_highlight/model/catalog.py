"""可以選的模型：大小、授權、要多少記憶體、離線篩選（DRCD）的成績。

只列通過篩選的（定義 2-7、11-3）；0.5B 沒通過所以不列。也可以在設定檔的 model 填別的
Hugging Face 代號，條件是同一種對話格式（Qwen 系列），而且有注意力矩陣。
"""

from __future__ import annotations

import os
from pathlib import Path

MB = 10**6
# bytes：權重大小；memory_gb：實際跑一章大約要的記憶體（實測，和章的長短有關）
MODELS = [
    {"id": "Qwen/Qwen2.5-3B-Instruct", "revision": "aa8e72537993ba99e69dfaafa59ed015b17504d1", "bytes": 6171926992,
     "memory_gb": 7, "license": "Qwen Research", "commercial": False, "hit": 52, "faded": 3.9},
    {"id": "Qwen/Qwen2.5-1.5B-Instruct", "revision": "989aa7980e4cf806f80c7fef2b1adb7bc71aa306", "bytes": 3087467144,
     "memory_gb": 4, "license": "Apache-2.0", "commercial": True, "hit": 44, "faded": 6.6},
    {"id": "Qwen/Qwen3-0.6B", "revision": "c1899de289a04d12100db370d81485cdf75e47ca", "bytes": 1503300328,
     "memory_gb": 2.5, "license": "Apache-2.0", "commercial": True, "hit": 46, "faded": 6.2},
]
EMBED_MODEL = "BAAI/bge-m3"
FILES = ["*.json", "*.safetensors", "merges.txt", "LICENSE*"]
EMBED_FILES = [*FILES, "pytorch_model.bin", "*.model"]     # bge-m3 的權重只有舊格式
STANZA = {"zh-hant": {"package": "gsd_nocharlm", "bytes": 239 * MB, "processors": "tokenize,pos,lemma,depparse"},
          "en": {"package": "default", "bytes": 341 * MB, "processors": "tokenize,mwt,pos,lemma,depparse"}}


def find(model_id: str) -> dict | None:
    return next((m for m in MODELS if m["id"] == model_id), None)


def hub_dir() -> Path:
    """Hugging Face 的快取位置（和官方套件同一套規則，但不用先載入那個套件）。"""
    if (p := os.environ.get("HF_HUB_CACHE")):
        return Path(p).expanduser()
    home = os.environ.get("HF_HOME")
    return (Path(home).expanduser() if home else Path.home() / ".cache" / "huggingface") / "hub"


def installed(model_id: str) -> bool:
    return local_path(model_id) is not None


def local_path(model_id: str) -> Path | None:
    """下載好、檔案齊全的模型在哪個資料夾；沒有就是 None。給的是本機資料夾時直接看那個資料夾。

    載入要用這個位置，不能只給代號：下載的是固定版本，快取裡沒有「main 是哪一版」的紀錄，
    只給代號的話 transformers 會去找 main，明明下載好了卻說沒有。固定的版本優先，其次才是別的完整版本。
    """
    if Path(model_id).is_dir():
        return Path(model_id) if any(Path(model_id).glob("*.safetensors")) else None
    d = hub_dir() / ("models--" + model_id.replace("/", "--")) / "snapshots"
    if not d.is_dir():
        return None
    pinned = (find(model_id) or {}).get("revision")
    for s in sorted(d.iterdir(), key=lambda s: (s.name != pinned, s.name)):
        if not (s / "config.json").exists():
            continue
        index = s / "model.safetensors.index.json"
        if index.exists():
            import json

            need = set(json.loads(index.read_text("utf-8"))["weight_map"].values())
        else:
            need = {"model.safetensors"}
        if all((s / n).exists() for n in need) and (s / "tokenizer.json").exists():
            return s
    return None


def stanza_dir(lang: str) -> Path:
    """斷詞模型的位置：中文在 <資料位置>/stanza，英文分開放 stanza-en（互不影響）。"""
    from ..paths import data_root

    if lang != "en":
        return Path(os.environ.get("RHL_STANZA_DIR") or data_root() / "stanza")
    return Path(os.environ.get("RHL_STANZA_EN_DIR") or data_root() / "stanza-en")


def stanza_installed(lang: str) -> bool:
    d = stanza_dir(lang)
    sub = d / ("en" if lang == "en" else "zh-hant")
    return (d / "resources.json").exists() and all(
        any((sub / p).glob("*.pt")) for p in STANZA[lang]["processors"].split(","))
