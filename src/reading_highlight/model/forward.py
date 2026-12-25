"""模型前向、存 Q／K／V、用存檔接著算查詢。

做法：
- 註冊一個自己的注意力函式「rhl_capture」：照常呼叫 SDPA 算輸出（不開 eager），
  同時把 RoPE 之後的 q、k、v 抄下來。這樣存的就是模型真正用的 Q、K、V。
- 長文分段前向，沿用 KV 快取接著算，結果和一次算完相同（只差浮點誤差），峰值顯存小很多。
- 只跑 model.model（不算 lm_head），避免 2 萬多個 token × 15 萬詞表的 logits 吃掉顯存。

提示詞照 ICR（Chen et al. 2024, "Attention in LLMs Yields Efficient Zero-shot Re-rankers"）：
文章在前、查詢在後，所以同一章的 Q／K／V 存一次，換不同查詢只要接著算查詢那幾個 token。
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import torch

from . import device as D

MODEL_ID = "Qwen/Qwen2.5-3B-Instruct"
MODEL_KEY = "Qwen2.5-3B-Instruct"


def model_key(model_id: str) -> str:
    """挑頭設定檔等用的短名稱：Hugging Face 代號的最後一段。"""
    return model_id.rstrip("/").split("/")[-1]
ATTN_NAME = "rhl_capture"

SYSTEM = "You are Qwen, created by Alibaba Cloud. You are a helpful assistant."
DOC_INTRO = "以下是一篇文章：\n\n"
QUERY_INTRO = "\n\n請在上面的文章裡找出和下面這個查詢有關的資訊。\n查詢："
QUERY_OUTRO = "<|im_end|>\n<|im_start|>assistant\n"
NULL_QUERY = "N/A"   # ICR 的空查詢，用來校正


# 英文書（實驗，D 層）用英文的提示；中文一個字都沒動
EN = {"doc": "Here is an article:\n\n",
      "query": "\n\nFind the information in the article above that is relevant to the following query.\nQuery: "}


def prefix_text(lang: str = "zh") -> str:
    intro = EN["doc"] if lang == "en" else DOC_INTRO
    return f"<|im_start|>system\n{SYSTEM}<|im_end|>\n<|im_start|>user\n{intro}"


# ---------------------------------------------------------------- 抄 Q／K／V 的注意力函式

@dataclass
class Capture:
    """前向時要抄什麼。mode：'store'＝抄新 token 的 q、k、v；'query'＝算查詢 token 對全部位置的注意力。"""
    mode: str = "off"
    q: dict = field(default_factory=dict)        # layer → [chunk 張量]
    k: dict = field(default_factory=dict)
    v: dict = field(default_factory=dict)
    check_pos: list = field(default_factory=list)  # 要留輸出做驗算的絕對位置
    check_out: dict = field(default_factory=dict)  # layer → {pos: 輸出向量}
    offset: int = 0                                 # 這一段的第一個 token 的絕對位置
    query_rows: slice | None = None                 # 'query' 模式：哪幾個查詢 token 要算
    attn: dict = field(default_factory=dict)        # layer → (H, kv_len) float32，查詢 token 已加總
    # 'lookback' 模式：前向的當下就把被回看量加總起來，不存 Q／K／V（處理文件程式用）
    lb_allowed: torch.Tensor | None = None          # (T,) bool：能當注意力接收者／看的人的 token
    lb_sent: torch.Tensor | None = None             # (T,) long：句子編號，-1＝不屬於任何句
    lb_colsum: dict = field(default_factory=dict)   # layer → (H, T) float32：跨句、重新歸一化後的注意力加總
    lb_vnorm: dict = field(default_factory=dict)    # layer → (kvH, T) float32：V 的長度
    lb_budget: int = 1 << 25                        # 一次算的注意力矩陣最多幾個元素（控制顯存）


CAP = Capture()


def _capture_attention(module, query, key, value, attention_mask, **kwargs):
    from transformers.integrations.sdpa_attention import sdpa_attention_forward

    out, w = sdpa_attention_forward(module, query, key, value, attention_mask, **kwargs)
    layer = module.layer_idx
    n = query.shape[2]
    if CAP.mode == "store":
        CAP.q.setdefault(layer, []).append(query[0].detach().to("cpu", non_blocking=False))
        CAP.k.setdefault(layer, []).append(key[0, :, -n:].detach().to("cpu"))
        CAP.v.setdefault(layer, []).append(value[0, :, -n:].detach().to("cpu"))
        for pos in CAP.check_pos:
            if CAP.offset <= pos < CAP.offset + n:
                # out：(B, n, H, D)
                CAP.check_out.setdefault(layer, {})[pos] = out[0, pos - CAP.offset].detach().float().cpu()
    elif CAP.mode == "query":
        rows = CAP.query_rows or slice(0, n)
        kvH = key.shape[1]
        q = query[0, :, rows]                                   # (H, r, D) bf16
        H, r, D = q.shape
        g = H // kvH
        L = key.shape[2]
        # 不複製 k：把 q 依 KV 頭分組，bf16 點積、float32 softmax
        scores = torch.einsum("kgrd,kld->kgrl", q.view(kvH, g, r, D), key[0]).float().view(H, r, L)
        scores *= module.scaling
        pos = torch.arange(L - n, L, device=q.device)[rows]
        mask = torch.arange(L, device=q.device)[None, :] > pos[:, None]
        scores.masked_fill_(mask[None], float("-inf"))
        # 查詢文字的每個 token 對每個位置的注意力，當下就加總，每層只留 (H, L)
        CAP.attn[layer] = torch.softmax(scores, dim=-1).sum(dim=1)
        del scores
    elif CAP.mode == "lookback":
        _lookback_chunk(module, query, key, value)
    return out, w


def _lookback_chunk(module, query, key, value) -> None:
    """這一段新 token 當「看的人」，對它前面所有 token 的注意力，照 signals.lookback 的算法加總。

    和從存檔算的版本是同一個公式：softmax → 只留接收者並重新歸一化 → 只加跨句、看的人有效的部分。
    key 是快取裡到目前為止的全部 token（RoPE 之後），所以不用另外存 Q／K。
    """
    layer = module.layer_idx
    n, L = query.shape[2], key.shape[2]
    off = L - n
    H, kvH, D = query.shape[1], key.shape[1], query.shape[3]
    g = H // kvH
    dev = query.device
    T = CAP.lb_allowed.shape[0]
    if layer not in CAP.lb_colsum:
        CAP.lb_colsum[layer] = torch.zeros(H, T, dtype=torch.float32, device=dev)
        CAP.lb_vnorm[layer] = torch.zeros(kvH, T, dtype=torch.float32, device=dev)
    colsum = CAP.lb_colsum[layer]
    CAP.lb_vnorm[layer][:, off:L] = value[0, :, -n:].float().norm(dim=-1)
    al = CAP.lb_allowed
    st = CAP.lb_sent
    rows = max(8, min(n, CAP.lb_budget // (H * L)))
    k = key[0]                                                     # (kvH, L, D)
    for r0 in range(0, n, rows):
        r1 = min(n, r0 + rows)
        a0, a1 = off + r0, off + r1                                # 絕對位置
        rv = al[a0:a1]
        if not bool(rv.any()):
            continue
        q = query[0, :, r0:r1]                                     # (H, r, D)
        r = r1 - r0
        s = torch.einsum("kgrd,kld->kgrl", q.reshape(kvH, g, r, D), k[:, :a1]).float().view(H, r, a1)
        s *= module.scaling
        causal = torch.arange(a1, device=dev)[None, :] > torch.arange(a0, a1, device=dev)[:, None]
        s.masked_fill_(causal[None], float("-inf"))
        a = torch.softmax(s, dim=-1)
        del s
        a.mul_(al[:a1][None, None, :])
        a.div_(a.sum(-1, keepdim=True).clamp_min(1e-30))
        cross = (st[a0:a1][:, None] != st[:a1][None, :]) & rv[:, None]
        a.mul_(cross[None])
        colsum[:, :a1] += a.sum(dim=1)
        del a, cross


def register_attention() -> None:
    """註冊注意力函式，也要註冊對應的遮罩函式：沒註冊的話 transformers 不建遮罩，
    分段前向（查詢比鍵短）時 SDPA 的 is_causal 會對齊錯位置（實測踩到）。"""
    from transformers import AttentionInterface
    from transformers.masking_utils import AttentionMaskInterface, sdpa_mask

    AttentionInterface.register(ATTN_NAME, _capture_attention)
    AttentionMaskInterface.register(ATTN_NAME, sdpa_mask)


def load_model(model_id: str = MODEL_ID, device: str = "cuda", *, local_only: bool = False):
    """local_only：只用已經下載好的模型。沒下載時直接說，不會自己偷偷下載好幾 GB。"""
    from transformers import AutoModelForCausalLM, AutoTokenizer

    from . import catalog

    register_attention()
    kw = {"local_files_only": True} if local_only else {}
    src = str(catalog.local_path(model_id) or model_id) if local_only else model_id
    tok = AutoTokenizer.from_pretrained(src, **kw)
    model = AutoModelForCausalLM.from_pretrained(src, dtype=D.dtype(device), attn_implementation=ATTN_NAME, **kw)
    model.to(device).eval()
    return tok, model


# ---------------------------------------------------------------- 文章 → token

def model_text(text_json: dict, scored_kinds=("heading", "para")) -> tuple[str, list[tuple[int, int, int]]]:
    """餵給模型的文章文字（只含標題和段落，用換行接起來），以及對照表 [(模型文字起點, full_text 起點, 長度)]。"""
    parts, segs, pos = [], [], 0
    for b in text_json["blocks"]:
        if b["kind"] not in scored_kinds:
            continue
        if parts:
            parts.append("\n")
            pos += 1
        segs.append((pos, b["char_start"], len(b["text"])))
        parts.append(b["text"])
        pos += len(b["text"])
    return "".join(parts), segs


def tokenize_document(tok, text_json: dict, lang: str = "zh") -> dict:
    """回傳 ids、每個 token 在 full_text 的字元範圍（模板 token 是 None）、文章 token 的範圍。"""
    doc, segs = model_text(text_json)
    pre = prefix_text(lang)
    enc = tok(pre + doc, return_offsets_mapping=True, add_special_tokens=False)
    ids, offs = enc["input_ids"], enc["offset_mapping"]
    spans = []
    for a, b in offs:
        a -= len(pre)
        b -= len(pre)
        if b <= 0:
            spans.append(None)
            continue
        a = max(a, 0)
        fs = _to_full(a, segs, start=True)
        fe = _to_full(b, segs, start=False)
        spans.append(None if fs is None or fe is None or fe <= fs else [fs, fe])
    doc_start = next(i for i, s in enumerate(spans) if s is not None)
    return {"ids": ids, "spans": spans, "doc_start": doc_start, "n": len(ids), "prefix_text": pre}


def _to_full(x: int, segs, start: bool):
    """模型文字的位置 → full_text 位置。落在區塊之間的換行時回傳最近的區塊邊界。"""
    for ms, fs, ln in segs:
        if ms <= x <= ms + ln:
            if start and x == ms + ln:
                continue
            return fs + (x - ms)
    return None


# ---------------------------------------------------------------- 前向存檔

def forward_store(model, ids: list[int], chunk: int = 4096, check_n: int = 32, seed: int = 0):
    """分段前向，回傳 (q, k, v 每層一個張量, 驗算用的輸出, 峰值顯存 bytes)。"""
    from transformers import DynamicCache

    n = len(ids)
    g = torch.Generator().manual_seed(seed)
    CAP.__init__(mode="store")
    CAP.check_pos = sorted(set(torch.randint(0, n, (check_n,), generator=g).tolist()) | {n - 1})
    cache = DynamicCache(config=model.config)
    torch.cuda.reset_peak_memory_stats()
    x = torch.tensor([ids], device=model.device)
    with torch.inference_mode():
        for s in range(0, n, chunk):
            CAP.offset = s
            model.model(input_ids=x[:, s:s + chunk], cache=cache, use_cache=True,
                        position_ids=torch.arange(s, min(s + chunk, n), device=model.device)[None])
    peak = torch.cuda.max_memory_allocated()
    q = {l: torch.cat(v, dim=1) for l, v in CAP.q.items()}
    k = {l: torch.cat(v, dim=1) for l, v in CAP.k.items()}
    v = {l: torch.cat(t, dim=1) for l, t in CAP.v.items()}
    checks = CAP.check_out
    CAP.__init__()
    del cache
    torch.cuda.empty_cache()
    return q, k, v, checks, peak


def recompute_rel_error(q: torch.Tensor, k: torch.Tensor, v: torch.Tensor, checks: dict, scaling: float,
                        device: str = "cuda") -> float:
    """用存下的 q、k、v（一層）在指定位置重算注意力輸出，和模型當下的輸出比，回傳最大相對誤差。"""
    H, groups = q.shape[0], q.shape[0] // k.shape[0]
    worst = 0.0
    for pos, ref in checks.items():
        qi = q[:, pos].float().to(device)                                   # (H, D)
        kk = k[:, :pos + 1].float().to(device).repeat_interleave(groups, 0)  # (H, L, D)
        vv = v[:, :pos + 1].float().to(device).repeat_interleave(groups, 0)
        w = torch.softmax(torch.einsum("hd,hld->hl", qi, kk) * scaling, dim=-1)
        out = torch.einsum("hl,hld->hd", w, vv).cpu()
        err = (out - ref).norm() / ref.norm().clamp_min(1e-12)
        worst = max(worst, float(err))
    return worst


# ---------------------------------------------------------------- 不存檔：前向時直接算被回看量

def lookback_n_later(allowed, sent):
    """每個 token 後面、不同句、有效的 token 數（被回看量的分母，定義 2-4）。"""
    import numpy as np

    valid = allowed.astype(np.int64)
    after_all = np.cumsum(valid[::-1])[::-1] - valid
    same_after = np.zeros(len(valid), dtype=np.int64)
    for s in np.unique(sent[sent >= 0]):
        idx = np.where(sent == s)[0]
        v = valid[idx]
        same_after[idx] = np.cumsum(v[::-1])[::-1] - v
    return after_all - same_after


class AdjacentDistance:
    """前向時順便記「相鄰兩個 token」在某幾層的餘弦距離（向量片語用，定義 10-3）。

    layers 用隱藏狀態的編號：0＝詞嵌入、l＝第 l 層的輸出、-1＝最後一層。
    只在 start() 和 stop() 之間記錄：之後接著算查詢、困惑度時不會寫進來。
    """

    def __init__(self, model, layers=(2, -1)):
        L = len(model.model.layers)
        self.layers = [L if x == -1 else x for x in layers]
        self.active = False
        self.hooks = []
        for h in self.layers:
            mod = model.model.embed_tokens if h == 0 else model.model.layers[h - 1]
            self.hooks.append(mod.register_forward_hook(self._hook(h)))

    def _hook(self, h):
        def fn(_m, _i, out):
            if not self.active:
                return
            v = (out[0] if isinstance(out, tuple) else out)[0]
            ptr = self.ptr[h]
            prev = self.last.get(h)
            if prev is not None:
                v = torch.cat([prev[None], v])
                a0 = ptr - 1
            else:
                a0 = ptr
            d = 1 - torch.nn.functional.cosine_similarity(v[:-1].float(), v[1:].float(), dim=-1)
            self.d[h][a0:a0 + len(d)] = d.cpu().numpy()
            self.ptr[h] = a0 + len(d) + 1
            self.last[h] = v[-1].detach().clone()
        return fn

    def start(self, n: int) -> None:
        import numpy as np

        self.d = {h: np.full(max(n - 1, 0), np.nan, dtype=np.float32) for h in self.layers}
        self.ptr = {h: 0 for h in self.layers}
        self.last = {}
        self.active = True

    def stop(self) -> None:
        self.active = False
        self.last = {}

    def remove(self) -> None:
        for h in self.hooks:
            h.remove()


def forward_lookback(model, ids: list[int], allowed, sent, chunk: int = 1024, track: AdjacentDistance | None = None):
    """分段前向，當下算好被回看量；回傳 (每個 token 的被回看量, 留著的 KV 快取, 峰值顯存 bytes)。

    結果和 signals.lookback（從存檔算）是同一個公式：所有層、頭平均的
    「跨句、重新歸一化後的注意力加總 × |V|」，再除以後面不同句的有效 token 數。
    KV 快取留著給標題相關度接著算查詢。
    """
    import numpy as np
    from transformers import DynamicCache

    n = len(ids)
    dev = model.device
    CAP.__init__(mode="lookback")
    CAP.lb_allowed = torch.as_tensor(allowed, device=dev)
    CAP.lb_sent = torch.as_tensor(sent, device=dev)
    cache = DynamicCache(config=model.config)
    D.reset_peak(dev)
    x = torch.tensor([ids], device=dev)
    if track is not None:
        track.start(n)
    try:
        with torch.inference_mode():
            for s in range(0, n, chunk):
                CAP.offset = s
                model.model(input_ids=x[:, s:s + chunk], cache=cache, use_cache=True,
                            position_ids=torch.arange(s, min(s + chunk, n), device=dev)[None])
    finally:
        if track is not None:
            track.stop()
        acc_dev = "cpu" if D.kind(dev) == "mps" else dev      # MPS 沒有 float64，最後的加總改在 CPU 做
        total = torch.zeros(n, dtype=torch.float64, device=acc_dev)
        layers = sorted(CAP.lb_colsum)
        for l in layers:
            H = CAP.lb_colsum[l].shape[0]
            g = H // CAP.lb_vnorm[l].shape[0]
            total += (CAP.lb_colsum[l] * CAP.lb_vnorm[l].repeat_interleave(g, 0)).mean(dim=0).to(acc_dev).double()
    peak = D.peak(dev)
    out = (total / max(len(layers), 1)).cpu().numpy()
    CAP.__init__()
    n_later = lookback_n_later(np.asarray(allowed), np.asarray(sent))
    with np.errstate(divide="ignore", invalid="ignore"):
        out = np.where((n_later > 0) & np.asarray(allowed), out / np.maximum(n_later, 1), np.nan)
    return out.astype(np.float32), cache, peak


# ---------------------------------------------------------------- 用存檔接著算查詢

def build_cache(model, k_layers: dict, v_layers: dict, upto: int | None = None):
    """把存下的 k、v（每層 (kvH, T, D)）放進 KV 快取，之後的查詢就像接在文章後面一樣。"""
    from transformers import DynamicCache

    cache = DynamicCache(config=model.config)
    for l in range(model.config.num_hidden_layers):
        kk = k_layers[l][:, :upto] if upto else k_layers[l]
        vv = v_layers[l][:, :upto] if upto else v_layers[l]
        cache.update(kk[None].to(model.device), vv[None].to(model.device), l)
    return cache


def query_tokens(tok, query: str, lang: str = "zh") -> tuple[list[int], slice]:
    """查詢段的 token，以及其中「查詢文字本身」那幾個 token 的範圍（ICR 只看這幾個 token 的注意力）。"""
    head = tok(EN["query"] if lang == "en" else QUERY_INTRO, add_special_tokens=False)["input_ids"]
    body = tok(query, add_special_tokens=False)["input_ids"]
    tail = tok(QUERY_OUTRO, add_special_tokens=False)["input_ids"]
    return head + body + tail, slice(len(head), len(head) + len(body))


def query_attention(model, cache, doc_len: int, q_ids: list[int], rows: slice) -> torch.Tensor:
    """接在快取後面算查詢，回傳 (層, 頭, 文章長度) 的注意力：查詢文字每個 token 對文章位置的注意力加總。

    算完把快取裁回文章長度，同一份快取可以給下一個查詢用。
    """
    CAP.__init__(mode="query")
    CAP.query_rows = rows
    x = torch.tensor([q_ids], device=model.device)
    pos = torch.arange(doc_len, doc_len + len(q_ids), device=model.device)[None]
    with torch.inference_mode():
        model.model(input_ids=x, cache=cache, use_cache=True, position_ids=pos)
    L = model.config.num_hidden_layers
    out = torch.stack([CAP.attn[l][:, :doc_len] for l in range(L)])  # (L, H, doc_len)
    CAP.__init__()
    cache.crop(-len(q_ids))   # 這版 transformers 只接受負數：拿掉最後幾個 token
    return out


def qkv_bytes_per_token(config) -> int:
    hd = getattr(config, "head_dim", None) or config.hidden_size // config.num_attention_heads
    per_layer = (config.num_attention_heads + 2 * config.num_key_value_heads) * hd * 2
    return per_layer * config.num_hidden_layers


def scaling(config) -> float:
    hd = getattr(config, "head_dim", None) or config.hidden_size // config.num_attention_heads
    return 1.0 / math.sqrt(hd)
