"""跑模型的部分：斷詞 → 各策略算每字分數（不存 Q／K／V）→ 各層百分位。可以在本機跑，也可以在別台跑。

    rhl mark-worker 工作資料夾 [--watch PID]

工作資料夾裡的檔案（本機和 ssh 後端都靠這些檔案溝通，斷線或重開都接得回來）：
- input.json：{"book_title", "units": [text.json…], "options": {...}}，開工前就放好
- pid、progress.json：進度 {"phase", "done", "total", "item", "eta"}
- unit-<i>.json.gz：第 i 個單位的結果，算完一個寫一個（中斷時算過的不用重算）
- head.json：模型、頭、選項、時間；state.json：{"state": "ok"} 或 {"state": "failed", "code", "params"}

options：with（多算的方法）、model、device、goal（讀者目標）、lang、chunk、max_group_tokens。

三步：準備文字（斷詞）→ 每個計算者（providers.py）算每字分數 → 共用後段（levels.py）。
和實驗時存 Q／K／V 再算的是同一套公式（signals.py），差別只在：
- 被回看量在前向的當下就算好（forward.forward_lookback），不寫 Q／K／V 到磁碟（定義第 8 題：只存實驗文本）；
- 超過長度上限的單位照下一層標題切成幾組，每組各跑一次模型；分數最後在整個單位內一起排百分位（7-4）。
"""

from __future__ import annotations

import gc
import gzip
import json
import os
import sys
import threading
import time
from pathlib import Path

from . import MARK_SCHEMA
from .levels import build_levels, round_sig
from .strategies import providers_for
from ..nlp.phrases_en import MAX_WORDS

QUERY_RESERVE = 512     # 留給查詢的 token（和 1-2 相同）
SPLIT_MARGIN = 256      # 各區塊分開算 token 數，接起來時可能略有出入，留一點餘裕
# 分段前向的大小。和實驗時相同（4096）時結果幾乎完全一樣；分段不同會有 bf16 捨入差異
# （一章實測：1024 分段時標示級別 98.4% 一致，4096 時 99.9%）。顯存不夠才改小。
DEFAULT_CHUNK = 4096
MIN_CHUNK = 512


LONG_GROUP = 12000          # 超過這個長度的組直接用 1024 分段（4096 在 8 GB 卡上放不下，實測）
VRAM_PER_TOKEN = 64 * 1024  # 每個 token 要的顯存（KV 快取 36 KiB＋注意力的暫存），依實測估得保守一點
VRAM_MARGIN = 512 * 2**20   # CUDA 自己用的、和其他零碎


class WorkerError(RuntimeError):
    """看得懂原因的失敗：code 對應 i18n 的 err.<code>，params 填進訊息裡。"""

    def __init__(self, code: str, /, **params):
        super().__init__(f"{code} {params}")
        self.code, self.params = code, params


def vram_token_budget(model) -> int:
    """這個裝置在載好模型後，一組最多能放幾個 token（7-4 的切組上限不能超過它）。
    實測：3060 Ti 8 GB 上 2 萬 token 峰值 7.09 GiB，3 萬多 token 放不下。"""
    from ..model import device as D

    # 用模型本身的大小算，不看當下佔用：同一章不管和幾章一起跑，切法都一樣（分數才會一樣）
    total = D.memory_total(model.device)
    weights = sum(p.numel() * p.element_size() for p in model.parameters())
    free_after_model = total - weights - VRAM_MARGIN
    return max(2048, int(free_after_model // VRAM_PER_TOKEN))


def forward_with_fallback(fn, model, ids, tt, chunk, job, track=None):
    from ..i18n import t
    from ..model import device as D

    if len(ids) > LONG_GROUP:
        chunk = min(chunk, 1024)
    while True:
        try:
            lb, cache, pk = fn(model, ids, tt["allowed"], tt["sent"], chunk=chunk, track=track)
            return lb, cache, pk, chunk
        except Exception as e:  # noqa: BLE001 — 只處理記憶體不夠，其他照樣丟出去
            if not D.is_oom(e) or chunk <= MIN_CHUNK:
                raise
        # 離開 except 之後才釋放：例外還抓著前一次的快取，不放掉重試也會不夠
        gc.collect()
        D.empty_cache(model.device)
        chunk = max(MIN_CHUNK, chunk // 2)
        job.warn(t("worker.smaller_chunk", chunk=chunk))


# ---------------------------------------------------------------- 7-4：超長單位怎麼切

def split_groups(text_json: dict, block_tokens: dict[int, int], budget: int) -> list[list[int]]:
    """回傳每組的區塊 id。標題是切點：一個小節（標題到下一個標題之前）盡量不拆，
    幾個小節合起來塞滿 budget；單一小節本身就超過時，在段落邊界切。"""
    scored = [b for b in text_json["blocks"] if b["kind"] in ("heading", "para")]
    if sum(block_tokens[b["id"]] for b in scored) <= budget:
        return [[b["id"] for b in scored]]
    sections: list[list[dict]] = []
    for b in scored:
        if b["kind"] == "heading" or not sections:
            sections.append([b])
        else:
            sections[-1].append(b)
    groups: list[list[int]] = []
    cur: list[int] = []
    cur_n = 0

    def flush():
        nonlocal cur, cur_n
        if cur:
            groups.append(cur)
        cur, cur_n = [], 0

    for sec in sections:
        n = sum(block_tokens[b["id"]] for b in sec)
        if n <= budget:
            if cur_n + n > budget:
                flush()
            cur += [b["id"] for b in sec]
            cur_n += n
            continue
        # 這個小節本身就放不下：在段落邊界切
        flush()
        for b in sec:
            m = block_tokens[b["id"]]
            if cur_n + m > budget:
                flush()
            if m > budget:
                raise WorkerError("paragraph_too_long", tokens=m)
            cur.append(b["id"])
            cur_n += m
        flush()
    flush()
    return groups


def subset(text_json: dict, ids: list[int]) -> dict:
    keep = set(ids)
    return {**text_json, "blocks": [b for b in text_json["blocks"] if b["id"] in keep]}


# ---------------------------------------------------------------- 主流程

class Context:
    """一次工作的共用資料，計算者從這裡拿東西。"""

    def __init__(self, inp: dict, log):
        opts = inp.get("options", {})
        self.units = inp["units"]
        self.opts = opts
        self.log = log
        self.lang = opts.get("lang") or "zh-hant"
        self.goal = (opts.get("goal") or "").strip()
        self.chunk = int(opts.get("chunk", DEFAULT_CHUNK))
        self.local_only = bool(opts.get("local_only"))
        self.prompt = {} if self.lang != "en" else {"lang": "en"}   # 中文的提示詞是預設值，不帶參數
        self.nlps: list[dict] = []
        self.state: list[dict] = []
        self.gptsm = inp.get("gptsm")
        self.tok = self.model = self.heads = self.job = None
        self.max_len = 0


def load_heads(model_id: str) -> tuple[list[int] | None, str]:
    """這個模型的挑頭設定（DRCD 校正的結果）：先看資料位置，再看程式附的。"""
    from ..model.forward import model_key
    from ..paths import data_root

    for d in (data_root() / "models", Path(__file__).resolve().parents[1] / "heads"):
        p = d / f"{model_key(model_id)}.json"
        if p.exists():
            return json.loads(p.read_text("utf-8"))["heads_flat"], str(p)
    return None, ""


def _load_model(ctx: Context, model_id: str) -> None:
    from ..model import device as D
    from ..model.forward import load_model, prefix_text

    need = _model_bytes(model_id)
    if need and D.kind(ctx.device) != "cuda":
        free = D.ram_available()
        if need * (2 if D.kind(ctx.device) == "cpu" else 1) * 1.15 > free:
            raise WorkerError("low_memory", need=round(need / 2**30, 1), free=round(free / 2**30, 1))
    try:
        ctx.tok, ctx.model = load_model(model_id, ctx.device, local_only=ctx.local_only)
    except OSError as e:
        if ctx.local_only:
            raise WorkerError("model_missing", model=model_id) from e
        raise
    ctx.heads, ctx.heads_file = load_heads(model_id)
    ctx.max_len = int(getattr(ctx.model.config, "max_position_embeddings", 32768))
    prefix_n = len(ctx.tok(prefix_text(**ctx.prompt), add_special_tokens=False)["input_ids"])
    ctx.budget = min(ctx.max_len - QUERY_RESERVE - prefix_n, vram_token_budget(ctx.model)) - SPLIT_MARGIN
    if ctx.opts.get("max_group_tokens"):   # 換模型比較時固定切組，免得切法不同混進差異
        ctx.budget = min(ctx.budget, int(ctx.opts["max_group_tokens"]))


def _model_bytes(model_id: str) -> int:
    from ..model.catalog import find

    m = find(model_id)
    return m["bytes"] if m else 0


def _prepare_unit(ctx: Context, i: int) -> None:
    """切組、每段的查詢（標題路徑＋讀者目標）。"""
    from ..score import signals as S

    u = ctx.units[i]
    paths = S.heading_paths(u)
    queries = {b: S.with_goal(p, ctx.goal, ctx.lang) for b, p in paths.items()} if ctx.goal else paths
    block_tokens = {b["id"]: len(ctx.tok(b["text"], add_special_tokens=False)["input_ids"]) + 1 for b in u["blocks"]}
    groups = split_groups(u, block_tokens, ctx.budget)
    ctx.state[i].update(paths=paths, queries=queries, groups=groups,
                        info={"groups": len(groups), "queries": len(set(queries.values()))})


def finish_unit(u: dict, nj: dict, char_signals: dict, info: dict) -> dict:
    """共用後段：每字分數 → 詞／片語／向量片語／句的平均 → 章內百分位。"""
    lv = build_levels(u, nj, char_signals)
    return {
        "nlp": nj,
        "groups": info["groups"], "tokens": info["tokens"], "queries": info["queries"], "chunks": info["chunks"],
        "peak_vram_bytes": info["peak_vram_bytes"],
        "levels": {lvl: {"start": t["start"].tolist(), "end": t["end"].tolist(), "block": t["block"].tolist(),
                         "sent": t["sent"].tolist(), "content": t["content"].astype(int).tolist(),
                         "raw": {k: round_sig(v) for k, v in t["raw"].items()},
                         "pct": {k: round_sig(v) for k, v in t["pct"].items()}}
                   for lvl, t in lv.items()},
    }


def run(inp: dict, *, log=print, sink=None, progress=None) -> dict:
    """跑完整份輸入。sink(i, 結果)：每個單位算完就呼叫一次；progress(phase, done, total, item)。"""
    from ..i18n import t
    from ..model import device as D
    from ..model.forward import MODEL_ID
    from ..nlp.stanza_nlp import analyze_chapter, make_pipeline
    from ..nlp.vphrases import add_vphrases
    from ..status import Job

    ctx = Context(inp, log)
    ctx.device = D.pick(ctx.opts.get("device") or "auto")
    units = ctx.units
    progress = progress or (lambda *a: None)
    model_id = ctx.opts.get("model") or MODEL_ID
    timing: dict[str, float] = {}
    results: list[dict | None] = [None] * len(units)
    unit_name = lambda u: u["chapter_title"] or u["book_title"]
    name = t("worker.job_name", title=inp.get("book_title", "")[:20])

    with Job(name, stage=t("worker.job_stage"), total=len(units), unit=t("worker.job_unit")) as job:
        ctx.job = job
        # 1. 準備文字：斷詞、詞性、句法（Stanza；有 NVIDIA 顯示卡才用 GPU）
        t0 = time.time()
        progress("nlp", 0, len(units), "")
        nlp = make_pipeline(use_gpu=D.kind(ctx.device) == "cuda", lang=ctx.lang)
        for i, u in enumerate(units):
            ctx.nlps.append(analyze_chapter(nlp, u, lang=ctx.lang))
            ctx.state.append({})
            progress("nlp", i + 1, len(units), unit_name(u))
            job.update(item=t("worker.nlp_item", i=i + 1, n=len(units)))
        del nlp
        gc.collect()                 # Stanza 有循環參照，不收掉會一直佔著顯存
        D.empty_cache(ctx.device)
        timing["stanza"] = time.time() - t0
        log(t("worker.nlp_done", sec=round(timing["stanza"])))

        # 2. 用主模型的計算者
        classes = providers_for(ctx.opts.get("with", []))
        main_p = [c(ctx) for c in classes if not c.after]
        after_p = [c(ctx) for c in classes if c.after]
        t0 = time.time()
        progress("model", 0, len(units), "")
        _load_model(ctx, model_id)
        if ctx.heads is None:
            job.warn(t("worker.no_heads"))
        log(t("worker.budget", budget=ctx.budget, max=ctx.max_len, vram=vram_token_budget(ctx.model)))
        for p in main_p:
            p.setup()

        def emit(i):
            st = ctx.state[i]
            results[i] = finish_unit(units[i], ctx.nlps[i], st["signals"], st["info"])
            if sink:
                sink(i, results[i])

        for i, u in enumerate(units):
            _prepare_unit(ctx, i)
            st = ctx.state[i]
            st["signals"] = {}
            for p in main_p:
                st["signals"].update(p.unit(i))
            add_vphrases(ctx.nlps[i], st.pop("bd_lo"), st.pop("bd_hi"), **({"max_chars": MAX_WORDS} if ctx.lang == "en" else {}))
            info = st["info"]
            peak = info["peak_vram_bytes"] / 2**30
            job.update(done=i + 1, item=unit_name(u), metrics={t("worker.peak_metric"): round(peak, 2)})
            log(t("worker.unit_done", i=i + 1, n=len(units), title=u["chapter_title"] or t("unit.whole"),
                  tokens=info["tokens"], groups=info["groups"], peak=f"{peak:.2f}"))
            if not after_p:
                emit(i)
            progress("model", i + 1, len(units), unit_name(u))
        for p in main_p:
            p.close()
        ctx.model = None
        gc.collect()
        D.empty_cache(ctx.device)
        timing["model"] = time.time() - t0

        # 3. 自己載模型的計算者（嵌入；要加參數才算，7-6）
        for p in after_p:
            t0 = time.time()
            p.setup()
            for i in range(len(units)):
                progress(p.name, i, len(units), unit_name(units[i]))
                ctx.state[i]["signals"].update(p.unit(i))
            p.close()
            timing[p.name] = time.time() - t0
        if after_p:
            for i in range(len(units)):
                emit(i)
    return {"schema": MARK_SCHEMA, "model": model_id, "heads": ctx.heads, "heads_file": ctx.heads_file,
            "device": ctx.device, "options": ctx.opts, "timing": timing, "units": results}


# ---------------------------------------------------------------- 命令列：讀寫工作資料夾

def write_json(path: Path, obj) -> None:
    tmp = path.with_name(path.name + ".tmp")
    data = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
    if path.suffix == ".gz":
        with gzip.open(tmp, "wt", encoding="utf-8", compresslevel=6) as f:
            f.write(data)
    else:
        tmp.write_text(data, "utf-8")
    tmp.replace(path)


def watch_parent(pid: int, interval: float = 1.0) -> None:
    """開這個工作的程式不見了（關掉、當掉、被強制結束）就自己結束，不留下孤兒行程佔著顯示卡。"""
    def loop():
        while True:
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                os._exit(75)
            except PermissionError:
                pass
            time.sleep(interval)

    threading.Thread(target=loop, daemon=True).start()


def failure(e: BaseException) -> dict:
    """例外 → {"state": "failed", "code", "params"}。認得的給代碼，不認得的附原始訊息。"""
    import errno

    code, params = getattr(e, "code", None), getattr(e, "params", None)
    if isinstance(code, str) and isinstance(params, dict):
        return {"state": "failed", "code": code, "params": params}
    if isinstance(e, OSError) and e.errno in (errno.ENOSPC, errno.EDQUOT):
        return {"state": "failed", "code": "disk_full", "params": {}}
    try:
        from ..model.device import is_oom

        if is_oom(e):
            return {"state": "failed", "code": "gpu_memory", "params": {}}
    except ImportError as x:
        return {"state": "failed", "code": "engine_missing", "params": {"detail": str(x)}}
    return {"state": "failed", "code": "internal", "params": {"detail": f"{type(e).__name__}: {e}"[:500]}}


def main(argv: list[str], runner=None) -> int:
    d = Path(argv[0])
    if "--watch" in argv:
        watch_parent(int(argv[argv.index("--watch") + 1]))
    write_json(d / "pid", os.getpid())
    for f in ("state.json", "progress.json"):
        (d / f).unlink(missing_ok=True)
    t0 = time.time()

    def progress(phase, done, total, item):
        write_json(d / "progress.json", {"phase": phase, "done": done, "total": total, "item": item,
                                         "elapsed": round(time.time() - t0, 1)})

    try:
        inp = json.loads((d / "input.json").read_text("utf-8"))
        res = (runner or run)(inp, log=lambda m: print(m, flush=True), progress=progress,
                              sink=lambda i, r: write_json(d / f"unit-{i}.json.gz", r))
        write_json(d / "head.json", {k: v for k, v in res.items() if k != "units"})
        write_json(d / "state.json", {"state": "ok"})
        return 0
    except BaseException as e:  # noqa: BLE001 — 錯誤要寫給等結果的那一端看
        import traceback

        traceback.print_exc()
        try:
            write_json(d / "state.json", failure(e))
        except OSError:
            pass
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
