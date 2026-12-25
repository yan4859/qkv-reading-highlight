"""每種訊號怎麼算（strategies.py 的登記表會載入這裡）。

- attention：讀全文一次，順便算被回看量，再接著問標題（標題相關度）；也算向量片語要用的交界距離。
- baseline：詞頻、標題字比對，不需要模型。
- cppl、embed：要另外勾選。
- gptsm：「撐過幾輪」換成每字分數，走同一個介面；要花錢，成品裡不跑，只確認接得上。
"""

from __future__ import annotations

import gc
import warnings

import numpy as np

from .strategies import Provider, provider


@provider("attention", ("icr_sel", "icr_all", "lookback"))
class Attention(Provider):
    def setup(self) -> None:
        from ..model.forward import AdjacentDistance

        self.adj = AdjacentDistance(self.ctx.model)

    def unit(self, i: int) -> dict:
        from ..model import device as D
        from ..model.forward import forward_lookback, tokenize_document
        from ..score import aggregate as A
        from ..score import signals as S
        from .worker import QUERY_RESERVE, WorkerError, forward_with_fallback, subset

        ctx, st = self.ctx, self.ctx.state[i]
        u, nj, tok, model, heads = ctx.units[i], ctx.nlps[i], ctx.tok, ctx.model, ctx.heads
        n_chars = len(u["full_text"])
        acc = {k: np.full(n_chars, np.nan, dtype=np.float32) for k in ("icr_sel", "icr_all", "lookback")}
        st["bd_lo"] = np.full(n_chars + 1, np.nan, dtype=np.float32)
        st["bd_hi"] = np.full(n_chars + 1, np.nan, dtype=np.float32)
        n_tok = peak = 0
        chunks_used: set[int] = set()
        for g_ids in st["groups"]:
            sub = subset(u, g_ids)
            toks = tokenize_document(tok, sub, **ctx.prompt)
            if toks["n"] + QUERY_RESERVE > ctx.max_len:
                raise WorkerError("too_long", title=u["chapter_title"], tokens=toks["n"])
            tt = S.token_tables(sub, nj, toks)
            lb, cache, pk, used = forward_with_fallback(forward_lookback, model, toks["ids"], tt, ctx.chunk,
                                                        ctx.job, self.adj)
            # 向量片語用的交界距離：token i 和 i+1 剛好在字的交界上才記（10-3）
            sp, adj = toks["spans"], self.adj
            for t in range(len(sp) - 1):
                if sp[t] is not None and sp[t + 1] is not None and sp[t][1] == sp[t + 1][0]:
                    st["bd_lo"][sp[t][1]] = adj.d[adj.layers[0]][t]
                    st["bd_hi"][sp[t][1]] = adj.d[adj.layers[1]][t]
            chunks_used.add(used)
            peak = max(peak, pk)
            gq = {b: st["queries"][b] for b in g_ids if b in st["queries"]}
            icr = S.icr_heads(model, tok, cache, toks["n"], tt["block"], tt["allowed"], gq, **ctx.prompt)
            del cache
            D.empty_cache(model.device)
            with np.errstate(invalid="ignore"), warnings.catch_warnings():
                warnings.simplefilter("ignore", RuntimeWarning)   # 整列都是 NaN（非接收者）是正常的
                icr_all = np.nanmean(icr, axis=1) if icr.size else np.zeros(0)
                icr_sel = np.nanmean(icr[:, heads], axis=1) if heads else icr_all
            for k, v in (("icr_sel", icr_sel), ("icr_all", icr_all), ("lookback", lb)):
                c = A.tokens_to_chars(v, toks["spans"], n_chars)
                m = np.isfinite(c)
                acc[k][m] = c[m]
            n_tok += toks["n"]
        st["info"].update(tokens=n_tok, chunks=sorted(chunks_used), peak_vram_bytes=peak)
        return acc

    def close(self) -> None:
        self.adj.remove()


@provider("baseline", ("freq", "titlechar"))
class Baseline(Provider):
    def unit(self, i: int) -> dict:
        from ..score import aggregate as A
        from ..score import signals as S

        ctx = self.ctx
        u, nj = ctx.units[i], ctx.nlps[i]
        n_chars = len(u["full_text"])
        words = [w for b in nj["blocks"] for s in b["sentences"] for w in s["words"]]
        char_block = np.full(n_chars, -1, dtype=np.int64)
        for b in u["blocks"]:
            char_block[b["char_start"]:b["char_end"]] = b["id"]
        titlechar = S.title_word_match if ctx.lang == "en" else S.title_char_match
        args = (u["full_text"], ctx.state[i]["paths"], char_block)      # 標題字比對只看標題，不看讀者目標
        return {"freq": A.units_to_chars(S.word_frequency(u["full_text"], words, fold=ctx.lang == "en"), words, n_chars),
                "titlechar": titlechar(*args, words) if ctx.lang == "en" else titlechar(*args)}


@provider("cppl", ("cppl",), when="cppl")
class ContrastivePPL(Provider):
    def unit(self, i: int) -> dict:
        from ..score import signals as S
        from .worker import subset

        ctx, st = self.ctx, self.ctx.state[i]
        u = ctx.units[i]
        out = np.full(len(u["full_text"]), np.nan, dtype=np.float32)
        for g_ids in st["groups"]:
            c = S.contrastive_ppl(ctx.model, ctx.tok, subset(u, g_ids), st["queries"], **ctx.prompt)
            m = np.isfinite(c)
            out[m] = c[m]
        return {"cppl": out}


@provider("embed", ("embed",), when="embed")
class Embedding(Provider):
    after = True

    def setup(self) -> None:
        from sentence_transformers import SentenceTransformer

        from ..model import device as D

        dev = self.ctx.device
        try:
            self.emb = SentenceTransformer("BAAI/bge-m3", device=dev, local_files_only=self.ctx.local_only,
                                           model_kwargs={"dtype": _half(D.kind(dev))})
        except OSError as e:
            from .worker import WorkerError

            if self.ctx.local_only:
                raise WorkerError("embed_missing") from e
            raise

    def unit(self, i: int) -> dict:
        from ..score import aggregate as A
        from ..score import signals as S

        ctx = self.ctx
        u, nj = ctx.units[i], ctx.nlps[i]
        ph = [{"start": p["start"], "end": p["end"], "punct": p["punct"], "block_id": b["block_id"]}
              for b in nj["blocks"] for s in b["sentences"] for p in s["phrases"]]
        e = S.embed_phrases(self.emb, u["full_text"], ph, ctx.state[i]["queries"])
        return {"embed": A.units_to_chars(e, ph, len(u["full_text"]))}

    def close(self) -> None:
        from ..model import device as D

        del self.emb
        gc.collect()
        D.empty_cache(self.ctx.device)


def _half(kind: str):
    import torch

    return torch.float32 if kind == "cpu" else torch.float16


@provider("gptsm", ("gptsm",), when="gptsm")
class GPTSM(Provider):
    """刪字法（GP-TSM）：每個字的分數＝撐過幾輪刪減。backend、embed 由呼叫的人給（ctx.gptsm），這裡不選模型、不花錢。"""
    after = True

    def unit(self, i: int) -> dict:
        from ..gptsm import shorten_paragraph

        u = self.ctx.units[i]
        out = np.full(len(u["full_text"]), np.nan, dtype=np.float32)
        for b in u["blocks"]:
            if b["kind"] == "para" and b["text"].strip():
                r = shorten_paragraph(b["text"], self.ctx.gptsm["backend"], self.ctx.gptsm["embed"])
                out[b["char_start"]:b["char_end"]] = r.depth
        return {"gptsm": out}
