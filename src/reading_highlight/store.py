"""每章一個資料夾的存檔格式。

資料夾內容（路徑都相對於章節資料夾）：

    manifest.json                    章節來源、每個檔的雜湊值、每一步的產生參數
    text.json                        文字、標題樹、段落（階段 1）
    nlp.json                         斷詞、詞性、依存句法、片語（階段 2）
    qkv/<模型>/layer_XX.safetensors  每層的 q、k、v，bf16 原樣（階段 3）
    qkv/<模型>/tokens.json           token 與字元位置對照（階段 3）
    scores/<模型>/<層級>.parquet      token／word／phrase／sentence 四層分數（階段 4）
    gptsm/...                        GP-TSM 每輪候選、分數、API 原始回應（階段 6）

所有寫入都經過 ChapterStore：先寫暫存檔再改名（中途中斷不會留下半個檔），
並把雜湊值、大小和產生參數記進 manifest.json。verify() 可以檢查檔案有沒有被動過。
"""

from __future__ import annotations

import datetime as _dt
import hashlib
import json
import os
import re
from pathlib import Path
from typing import Any, Iterable, Mapping

SCHEMA_VERSION = 1
_ID_RE = re.compile(r"^[A-Za-z0-9一-鿿][\w一-鿿.\-]*$")


def _now() -> str:
    return _dt.datetime.now(_dt.timezone.utc).astimezone().isoformat(timespec="seconds")


def sha256_file(path: Path, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while block := f.read(chunk):
            h.update(block)
    return h.hexdigest()


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def _dump_json(obj: Any) -> bytes:
    return (json.dumps(obj, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


class ChapterStore:
    """一章的資料夾。用 ChapterStore.create() 建新的，用 ChapterStore(path) 開舊的。"""

    def __init__(self, path: str | os.PathLike):
        self.path = Path(path)
        if not (self.path / "manifest.json").exists():
            raise FileNotFoundError(f"不是章節資料夾（沒有 manifest.json）：{self.path}")

    # ---------- 建立與 manifest ----------

    @classmethod
    def create(cls, root: str | os.PathLike, chapter_id: str, source: Mapping[str, Any]) -> "ChapterStore":
        """在 root 底下建 chapter_id 資料夾。source 記錄來源（書名、檔案、章節序號等）。"""
        if not _ID_RE.match(chapter_id):
            raise ValueError(f"章節代號只能用字母、數字、中文、底線、點、連字號：{chapter_id!r}")
        path = Path(root) / chapter_id
        if (path / "manifest.json").exists():
            raise FileExistsError(f"章節資料夾已經存在：{path}")
        manifest = {
            "schema_version": SCHEMA_VERSION,
            "chapter_id": chapter_id,
            "created": _now(),
            "source": dict(source),
            "files": {},
            "steps": {},
        }
        _atomic_write_bytes(path / "manifest.json", _dump_json(manifest))
        return cls(path)

    @property
    def manifest(self) -> dict:
        return json.loads((self.path / "manifest.json").read_text("utf-8"))

    def _save_manifest(self, manifest: dict) -> None:
        _atomic_write_bytes(self.path / "manifest.json", _dump_json(manifest))

    def _resolve(self, rel: str) -> Path:
        p = (self.path / rel).resolve()
        if self.path.resolve() not in p.parents:
            raise ValueError(f"路徑必須在章節資料夾裡：{rel}")
        if rel == "manifest.json":
            raise ValueError("manifest.json 只能由 ChapterStore 自己改")
        return p

    def _register(self, rel: str, step: str, params: Mapping[str, Any] | None) -> None:
        p = self._resolve(rel)
        m = self.manifest
        m["files"][rel] = {"sha256": sha256_file(p), "bytes": p.stat().st_size, "step": step, "written": _now()}
        s = m["steps"].setdefault(step, {})
        s["updated"] = _now()
        if params is not None:
            s["params"] = dict(params)
        try:
            from . import __version__
            s["code_version"] = __version__
        except ImportError:  # pragma: no cover
            pass
        self._save_manifest(m)

    def files(self) -> dict:
        return self.manifest["files"]

    def verify(self) -> list[str]:
        """回傳有問題的檔案清單（遺失或雜湊值不符）；空清單代表全部正常。"""
        problems = []
        for rel, info in self.files().items():
            p = self.path / rel
            if not p.exists():
                problems.append(f"遺失：{rel}")
            elif sha256_file(p) != info["sha256"]:
                problems.append(f"內容被改過：{rel}")
        return problems

    # ---------- JSON ----------

    def write_json(self, rel: str, obj: Any, *, step: str, params: Mapping[str, Any] | None = None) -> Path:
        p = self._resolve(rel)
        _atomic_write_bytes(p, _dump_json(obj))
        self._register(rel, step, params)
        return p

    def read_json(self, rel: str) -> Any:
        return json.loads(self._resolve(rel).read_text("utf-8"))

    # ---------- Parquet（分數表） ----------

    def write_table(self, rel: str, rows: Iterable[Mapping[str, Any]] | Mapping[str, list], *, step: str,
                    params: Mapping[str, Any] | None = None) -> Path:
        """rows 可以是一列一個 dict，或欄名 → 值清單。"""
        import pyarrow as pa
        import pyarrow.parquet as pq

        table = pa.table(rows) if isinstance(rows, Mapping) else pa.Table.from_pylist(list(rows))
        p = self._resolve(rel)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(p.name + ".tmp")
        pq.write_table(table, tmp)
        os.replace(tmp, p)
        self._register(rel, step, params)
        return p

    def read_table(self, rel: str, columns: list[str] | None = None):
        import pyarrow.parquet as pq

        return pq.read_table(self._resolve(rel), columns=columns)

    # ---------- safetensors（QKV） ----------

    def write_tensors(self, rel: str, tensors: Mapping[str, Any], *, step: str,
                      params: Mapping[str, Any] | None = None, metadata: Mapping[str, str] | None = None) -> Path:
        """存 torch 張量（bf16 原樣保存，不轉精度）。"""
        from safetensors.torch import save_file

        p = self._resolve(rel)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(p.name + ".tmp")
        save_file({k: v.detach().contiguous().cpu() for k, v in tensors.items()}, str(tmp),
                  metadata=dict(metadata) if metadata else None)
        os.replace(tmp, p)
        self._register(rel, step, params)
        return p

    def read_tensors(self, rel: str, keys: list[str] | None = None, *, device: str = "cpu") -> dict:
        """讀張量。檔案以記憶體對映開啟，只會載入要的 keys。"""
        from safetensors import safe_open

        out = {}
        with safe_open(str(self._resolve(rel)), framework="pt", device=device) as f:
            for k in keys or list(f.keys()):
                out[k] = f.get_tensor(k)
        return out

    def read_tensor_rows(self, rel: str, key: str, start: int, stop: int, *, axis: int = -2):
        """只讀某個張量沿著 axis 的一段（例如一段 token），不必整個載入。"""
        from safetensors import safe_open

        with safe_open(str(self._resolve(rel)), framework="pt", device="cpu") as f:
            sl = f.get_slice(key)
            ndim = len(sl.get_shape())
            ax = axis % ndim
            idx = tuple(slice(start, stop) if i == ax else slice(None) for i in range(ndim))
            return sl[idx]


def open_chapters(root: str | os.PathLike) -> list[ChapterStore]:
    """列出 root 底下所有章節資料夾。"""
    root = Path(root)
    if not root.exists():
        return []
    return [ChapterStore(p) for p in sorted(root.iterdir()) if (p / "manifest.json").exists()]
