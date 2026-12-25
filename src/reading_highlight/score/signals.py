"""四種分數和兩個基準（定義第 3 題、2-4、4-3、4-4）。

全部先算到「token」或「字元」層，之後在 aggregate.py 對齊到字、詞、片語、句四層。

- 標題相關度（ICR，Chen et al. 2024）：查詢接在文章後面，看查詢文字的 token 對文章每個位置的注意力，
  減掉空查詢「N/A」的注意力（校正）。每個頭分開存，挑過頭的版本只取 DRCD 挑出的頭（QRHead，Zhang et al. 2025）。
  查詢＝每段自己的標題路徑「書名 › 章名 › 小節名」（4-3）。
- 被回看量（H2O，Zhang et al. 2023 的累積注意力）：後面的 token 對這個 token 的注意力總和，
  只算跨句的（2-4），除以後面的字數，乘上 V 的長度。
- 匯點排除（4-4）：開頭 4 個 token、模板 token、標點和換行不當注意力的接收者；剩下的注意力重新歸一化。
- 嵌入相似度：bge-m3 密集向量，片語和它的標題路徑的餘弦相似度。
- 對比困惑度（LongLLMLingua，Jiang et al. 2024）：同一小節的文字，前面加上查詢和不加查詢，
  每個 token 的 log 機率差（加了查詢更好預測＝和查詢有關）。
- 基準：詞頻（實詞在本章出現的次數）、標題字比對（字有沒有出現在標題路徑裡）。
"""

from __future__ import annotations


import numpy as np
import torch

from .signals_text import GOAL_MAX_CHARS, is_punct_text  # noqa: F401 — is_punct_text 給別處用

N_SINK = 4   # 4-4：StreamingLLM 的開頭 4 個 token
CONTENT_UPOS = {"NOUN", "PROPN", "VERB", "ADJ", "NUM", "ADV", "X"}


# ---------------------------------------------------------------- 文章結構

def heading_paths(text_json: dict, scored_kinds=("heading", "para")) -> dict[int, str]:
    """每個區塊的標題路徑（4-3）。標題區塊用它上一層的路徑（自己不放進自己的查詢）。"""
    book = text_json["book_title"]
    stack: list[tuple[int, str]] = []
    paths = {}
    first = next((b for b in text_json["blocks"] if b["kind"] in scored_kinds), None)
    chapter_prefix = [] if first is not None and first["kind"] == "heading" else [text_json["chapter_title"]]
    for b in text_json["blocks"]:
        if b["kind"] not in scored_kinds:
            continue
        if b["kind"] == "heading":
            lvl = b.get("level") or 1
            while stack and stack[-1][0] >= lvl:
                stack.pop()
            paths[b["id"]] = _join_path([book, *chapter_prefix, *(t for _, t in stack)])
            stack.append((lvl, b["text"]))
        else:
            paths[b["id"]] = _join_path([book, *chapter_prefix, *(t for _, t in stack)])
    return paths


def _join_path(parts) -> str:
    """空的部分不放（例如沒有章名的整份 txt：路徑只剩書名，定義 7-5）。"""
    return " › ".join(p for p in parts if p)


def with_goal(path: str, goal: str, lang: str = "zh") -> str:
    """讀者目標（實驗）接在標題路徑後面當查詢：「書名 › 章名；想更了解生物學觀點」。"""
    goal = " ".join(goal.split())[:GOAL_MAX_CHARS]
    return f"{path}{'; ' if lang == 'en' else '；'}{goal}" if goal else path


def token_tables(text_json: dict, nlp_json: dict, toks: dict) -> dict:
    """token 層的對照：所屬區塊、句子編號、能不能當注意力的接收者（非匯點）。"""
    full = text_json["full_text"]
    n = toks["n"]
    char_block = np.full(len(full) + 1, -1, dtype=np.int64)
    char_sent = np.full(len(full) + 1, -1, dtype=np.int64)
    for b in text_json["blocks"]:
        char_block[b["char_start"]:b["char_end"]] = b["id"]
    sid = 0
    for b in nlp_json["blocks"]:
        for s in b["sentences"]:
            char_sent[s["start"]:s["end"]] = sid
            sid += 1
    block = np.full(n, -1, dtype=np.int64)
    sent = np.full(n, -1, dtype=np.int64)
    allowed = np.zeros(n, dtype=bool)
    for i, sp in enumerate(toks["spans"]):
        if sp is None:
            continue
        a, b = sp
        block[i] = char_block[a]
        sent[i] = char_sent[a]
        allowed[i] = i >= N_SINK and not is_punct_text(full[a:b])
    return {"block": block, "sent": sent, "allowed": allowed, "n_sentences": sid}


# ---------------------------------------------------------------- 被回看量

def lookback(load_layer, n_layers: int, allowed: np.ndarray, sent: np.ndarray, scale: float,
             device: str = "cuda", block_rows: int = 256) -> np.ndarray:
    """load_layer(l) → (q (H,T,D), k (kvH,T,D), v (kvH,T,D))。回傳每個 token 的被回看量（所有層、頭平均）。"""
    T = allowed.shape[0]
    al = torch.as_tensor(allowed, device=device)
    st = torch.as_tensor(sent, device=device)
    rows_valid = al.clone()   # 看的人：非匯點、非標點的文章 token
    # 每個 token 後面、不同句、有效的 token 數
    valid = allowed.astype(np.int64)
    after_all = np.cumsum(valid[::-1])[::-1] - valid
    same_after = np.zeros(T, dtype=np.int64)
    for s in np.unique(sent[sent >= 0]):
        idx = np.where(sent == s)[0]
        v = valid[idx]
        same_after[idx] = np.cumsum(v[::-1])[::-1] - v
    n_later = after_all - same_after
    total = torch.zeros(T, dtype=torch.float64, device=device)
    count = 0
    for l in range(n_layers):
        q, k, v = load_layer(l)
        H, kvH = q.shape[0], k.shape[0]
        g = H // kvH
        q = q.to(device)
        k = k.to(device).repeat_interleave(g, 0)
        vnorm = v.to(device).float().norm(dim=-1).repeat_interleave(g, 0)   # (H, T)
        colsum = torch.zeros(H, T, dtype=torch.float32, device=device)
        for r0 in range(0, T, block_rows):
            r1 = min(T, r0 + block_rows)
            rv = rows_valid[r0:r1]
            if not bool(rv.any()):
                continue
            s = torch.einsum("hrd,hcd->hrc", q[:, r0:r1], k[:, :r1]).float() * scale
            causal = torch.arange(r1, device=device)[None, :] > torch.arange(r0, r1, device=device)[:, None]
            s.masked_fill_(causal[None], float("-inf"))
            a = torch.softmax(s, dim=-1)
            a = a * al[:r1][None, None, :]
            a = a / a.sum(-1, keepdim=True).clamp_min(1e-30)
            cross = (st[r0:r1][:, None] != st[:r1][None, :]) & rv[:, None]
            colsum[:, :r1] += (a * cross[None]).sum(dim=1)
            del s, a
        per_head = colsum * vnorm
        total += per_head.mean(dim=0).double()
        count += 1
        del q, k, v, colsum, per_head
    out = (total / count).cpu().numpy()
    with np.errstate(divide="ignore", invalid="ignore"):
        out = np.where((n_later > 0) & allowed, out / np.maximum(n_later, 1), np.nan)
    return out.astype(np.float32)


# ---------------------------------------------------------------- 標題相關度（ICR，每個頭分開）

def _normalize(attn: torch.Tensor, allowed: torch.Tensor) -> torch.Tensor:
    a = attn * allowed[None, None, :]
    return a / a.sum(-1, keepdim=True).clamp_min(1e-30)


def icr_heads(model, tok, cache, T: int, token_block: np.ndarray, allowed: np.ndarray,
              block_query: dict[int, str], lang: str = "zh") -> np.ndarray:
    """回傳 (T, 層×頭) 的校正後注意力：每個 token 用它所屬區塊的查詢。非接收者是 NaN。"""
    from ..model.forward import NULL_QUERY, query_attention, query_tokens

    al = torch.as_tensor(allowed, device=model.device)
    ids, rows = query_tokens(tok, NULL_QUERY, lang)
    null = _normalize(query_attention(model, cache, T, ids, rows), al)
    L, H = null.shape[:2]
    out = np.full((T, L * H), np.nan, dtype=np.float32)
    by_query: dict[str, list[int]] = {}
    for bid, q in block_query.items():
        by_query.setdefault(q, []).append(bid)
    for q, bids in by_query.items():
        ids, rows = query_tokens(tok, q, lang)
        a = _normalize(query_attention(model, cache, T, ids, rows), al) - null   # (L, H, T)
        mask = np.isin(token_block, bids) & allowed
        idx = np.where(mask)[0]
        if len(idx):
            out[idx] = a[:, :, idx].reshape(L * H, -1).T.float().cpu().numpy()
    return out


# ---------------------------------------------------------------- 對比困惑度

def token_logprobs(model, ids: list[int], score_from: int, chunk: int = 2048, head_chunk: int = 512) -> np.ndarray:
    """每個位置 i ≥ score_from 的 log p(ids[i] | ids[:i])。分段前向，lm_head 也分段算。"""
    from transformers import DynamicCache

    cache = DynamicCache(config=model.config)
    x = torch.tensor([ids], device=model.device)
    hs = []
    with torch.inference_mode():
        for s in range(0, len(ids), chunk):
            e = min(len(ids), s + chunk)
            o = model.model(input_ids=x[:, s:e], cache=cache, use_cache=True,
                            position_ids=torch.arange(s, e, device=model.device)[None])
            h = o.last_hidden_state[0]
            lo = max(score_from - 1, s)
            if lo < e:
                hs.append((lo, h[lo - s:]))
        out = np.full(len(ids), np.nan, dtype=np.float32)
        for start, h in hs:
            for c in range(0, h.shape[0], head_chunk):
                hh = h[c:c + head_chunk]
                pos = start + c   # hh[0] 預測 pos+1
                logits = model.lm_head(hh).float()
                lp = torch.log_softmax(logits, dim=-1)
                tgt_idx = torch.arange(pos + 1, min(pos + 1 + hh.shape[0], len(ids)), device=model.device)
                if len(tgt_idx) == 0:
                    continue
                tgt = x[0, tgt_idx]
                vals = lp[: len(tgt_idx)].gather(1, tgt[:, None])[:, 0]
                out[tgt_idx.cpu().numpy()] = vals.cpu().numpy()
    del cache
    return out


def contrastive_ppl(model, tok, text_json: dict, block_query: dict[int, str],
                    scored_kinds=("heading", "para"), lang: str = "zh") -> np.ndarray:
    """回傳字元層的分數（full_text 長度，沒算到的是 NaN）：log p(x | 查詢, 前文) − log p(x | 前文)。

    以「同一個查詢的連續區塊」為一節，前文只有這一節（LongLLMLingua 把查詢放在文字前面）。
    """
    from ..model.forward import prefix_text

    full = text_json["full_text"]
    char_score = np.full(len(full), np.nan, dtype=np.float32)
    sections: list[tuple[str, list[dict]]] = []
    for b in text_json["blocks"]:
        if b["kind"] not in scored_kinds:
            continue
        q = block_query[b["id"]]
        if sections and sections[-1][0] == q:
            sections[-1][1].append(b)
        else:
            sections.append((q, [b]))
    pre = tok(prefix_text(lang), add_special_tokens=False)["input_ids"]
    for q, blocks in sections:
        seg = "\n".join(b["text"] for b in blocks)
        enc = tok(seg, return_offsets_mapping=True, add_special_tokens=False)
        sid, offs = enc["input_ids"], enc["offset_mapping"]
        qids = tok(f"Query: {q}\n\n" if lang == "en" else f"查詢：{q}\n\n", add_special_tokens=False)["input_ids"]
        lp0 = token_logprobs(model, pre + sid, len(pre))[len(pre):]
        lp1 = token_logprobs(model, pre + qids + sid, len(pre) + len(qids))[len(pre) + len(qids):]
        diff = lp1 - lp0
        # 片段位置 → full_text
        starts, pos = [], 0
        for b in blocks:
            starts.append((pos, b["char_start"], len(b["text"])))
            pos += len(b["text"]) + 1
        acc = np.zeros(len(full)); cnt = np.zeros(len(full))
        for (a, e), d in zip(offs, diff):
            for ms, fs, ln in starts:
                if ms <= a < ms + ln:
                    fa, fe = fs + a - ms, fs + min(e, ms + ln) - ms
                    acc[fa:fe] += d
                    cnt[fa:fe] += 1
                    break
        m = cnt > 0
        char_score[m] = (acc[m] / cnt[m]).astype(np.float32)
    return char_score


# ---------------------------------------------------------------- 嵌入

def embed_phrases(embedder, text: str, phrases: list[dict], block_query: dict[int, str]) -> np.ndarray:
    """phrases：{start, end, block_id, punct}。回傳每個片語和它的標題路徑的餘弦相似度（標點是 NaN）。"""
    idx = [i for i, p in enumerate(phrases) if not p["punct"]]
    texts = [text[phrases[i]["start"]:phrases[i]["end"]] for i in idx]
    queries = sorted(set(block_query.values()))
    qv = embedder.encode(queries, normalize_embeddings=True, batch_size=32, convert_to_numpy=True)
    qmap = {q: qv[i] for i, q in enumerate(queries)}
    pv = embedder.encode(texts, normalize_embeddings=True, batch_size=256, convert_to_numpy=True)
    out = np.full(len(phrases), np.nan, dtype=np.float32)
    for j, i in enumerate(idx):
        out[i] = float(pv[j] @ qmap[block_query[phrases[i]["block_id"]]])
    return out


# ---------------------------------------------------------------- 基準

def word_frequency(text: str, words: list[dict], fold: bool = False) -> np.ndarray:
    """每個詞的分數＝這個詞（實詞）在本章出現的次數；虛詞、標點是 0。fold：不分大小寫（英文）。"""
    from collections import Counter

    keys = [(w["text"].lower() if fold else w["text"]) if w["upos"] in CONTENT_UPOS else None for w in words]
    c = Counter(k for k in keys if k)
    return np.array([c[k] if k else 0 for k in keys], dtype=np.float32)


def title_char_match(text: str, block_query: dict[int, str], char_block: np.ndarray) -> np.ndarray:
    """字元層：這個字有沒有出現在它所屬區塊的標題路徑裡（標點不算）。"""
    sets = {bid: {c for c in q if not is_punct_text(c)} for bid, q in block_query.items()}
    out = np.full(len(text), np.nan, dtype=np.float32)
    for i, ch in enumerate(text):
        b = char_block[i]
        if b < 0 or b not in sets or is_punct_text(ch):
            continue
        out[i] = 1.0 if ch in sets[b] else 0.0
    return out


def title_word_match(text: str, block_query: dict[int, str], char_block: np.ndarray, words: list[dict]) -> np.ndarray:
    """英文版的標題比對：整個單字有沒有出現在標題路徑裡（不分大小寫、只看實詞）；中文是逐字比。"""
    sets = {bid: {"".join(c for c in w.lower() if c.isalnum()) for w in q.split()} for bid, q in block_query.items()}
    out = np.full(len(text), np.nan, dtype=np.float32)
    for w in words:
        b = int(char_block[w["start"]])
        if b not in sets or is_punct_text(w["text"]):
            continue
        out[w["start"]:w["end"]] = 1.0 if w["upos"] in CONTENT_UPOS and w["text"].lower() in sets[b] else 0.0
    return out
