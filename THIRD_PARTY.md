# Third-party software, models and data

Nothing below is included in this repository. Dependencies are installed by `uv`, and models are downloaded when you ask for them.

## Python packages

| Package | License |
|---|---|
| [numpy](https://numpy.org) | BSD-3-Clause |
| [pyarrow](https://arrow.apache.org) | Apache-2.0 |
| [safetensors](https://github.com/huggingface/safetensors) | Apache-2.0 |
| [torch](https://pytorch.org) | BSD-3-Clause and others |
| [transformers](https://github.com/huggingface/transformers) | Apache-2.0 |
| [stanza](https://github.com/stanfordnlp/stanza) | Apache-2.0 |
| [sentence-transformers](https://www.sbert.net) | Apache-2.0 |
| [opencc-python-reimplemented](https://github.com/yichen0831/opencc-python) | Apache-2.0 |

## Models

| Model | License |
|---|---|
| [Qwen2.5-3B-Instruct](https://huggingface.co/Qwen/Qwen2.5-3B-Instruct) | Qwen Research License, **non-commercial** |
| [Qwen2.5-1.5B-Instruct](https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct) | Apache-2.0 |
| [Qwen3-0.6B](https://huggingface.co/Qwen/Qwen3-0.6B) | Apache-2.0 |
| [bge-m3](https://huggingface.co/BAAI/bge-m3) (optional) | MIT |
| [Stanza Chinese and English models](https://huggingface.co/stanfordnlp) | Apache-2.0; trained on treebanks with their own terms |

If you need commercial use, choose one of the Apache-2.0 models.

## Data

`src/reading_highlight/heads/*.json` lists which attention heads to use for each model. They were selected with [DRCD](https://github.com/DRCKnowledgeTeam/DRCD) (CC BY-SA 3.0). No DRCD text is included.
