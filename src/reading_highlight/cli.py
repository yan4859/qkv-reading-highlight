"""命令列：reading-highlight（短寫 rhl）。說明文字和訊息在 i18n/strings.json。"""

from __future__ import annotations

import argparse
import importlib
import importlib.util
import sys

from . import __version__
from .i18n import RhlError, t


def h(key: str) -> str:
    """argparse 會把說明裡的 % 當格式碼，要寫成 %%。"""
    return t(key).replace("%", "%%")


def _cmd_serve(args) -> int:
    from .serve.http import main

    return main(args.port, parent=args.parent, listen=args.listen)


def _cmd_mark(args, epub: dict | None = None) -> int:
    from .mark.pipeline import mark

    out = mark(args.file, chapters=args.chapters, title=args.title, with_methods=args.with_methods,
               include_references=args.include_references, host=args.host, out=args.out, yes=args.yes, goal=args.goal,
               force=args.force, list_only=args.list, lang=args.doc_lang, epub=epub, shelf=getattr(args, "shelf", False))
    return 0 if out or args.list else 2


def _cmd_epub(args) -> int:
    from .mark.labels import DEFAULTS

    return _cmd_mark(args, {k: getattr(args, k) for k in DEFAULTS})


def _cmd_mark_worker(args) -> int:
    from .mark.worker import main as worker_main

    return worker_main([args.dir, *(["--watch", str(args.watch)] if args.watch else [])])


def _cmd_download(args) -> int:
    from .serve.setup import download

    return download(args.what)


def _cmd_models(args) -> int:
    from .model import catalog
    from .paths import load_config

    cur = load_config()["model"]
    for m in catalog.MODELS:
        print(t("cli.model_line", mark="*" if m["id"] == cur else " ", id=m["id"], gb=f"{m['bytes'] / 1e9:.1f}", license=m["license"],
                state=t("cli.installed" if catalog.installed(m["id"]) else "cli.not_installed")))
    print(t("cli.stanza_line", state=t("cli.installed" if catalog.stanza_installed("zh-hant") else "cli.not_installed")))
    return 0


def build_parser() -> argparse.ArgumentParser:
    from .mark.labels import DEFAULTS as D
    from .mark.lang import SUPPORTED
    from .mark.strategies import EXTRA_METHODS, METHODS

    ap = argparse.ArgumentParser(prog="rhl", description=h("cli.about"))
    ap.add_argument("--version", action="version", version=__version__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("serve", help=h("cli.serve"))
    p.add_argument("--port", type=int, help=h("cli.port"))
    p.add_argument("--listen", choices=["local", "tailscale"], help=h("cli.listen"))
    p.add_argument("--parent", type=int, help=argparse.SUPPRESS)
    p.set_defaults(func=_cmd_serve)

    def common(p):
        p.add_argument("--chapters", help=h("cli.chapters"))
        p.add_argument("--title", help=h("cli.title"))
        p.add_argument("--with", dest="with_methods", nargs="*", default=[], choices=list(EXTRA_METHODS), help=h("cli.with"))
        p.add_argument("--goal", default="", help=h("cli.goal"))
        p.add_argument("--doc-lang", choices=list(SUPPORTED), help=h("cli.doc_lang"))
        p.add_argument("--include-references", action="store_true", help=h("cli.refs"))
        p.add_argument("--host", help=h("cli.host"))
        p.add_argument("--out", help=h("cli.out"))
        p.add_argument("--list", action="store_true", help=h("cli.list"))
        p.add_argument("-y", "--yes", action="store_true", help=h("cli.yes"))
        p.add_argument("--force", action="store_true", help=h("cli.force"))

    p = sub.add_parser("mark", help=h("cli.mark"), description=h("cli.mark_long"))
    p.add_argument("file", help=h("cli.file"))
    common(p)
    p.set_defaults(func=_cmd_mark)

    p = sub.add_parser("epub", help=h("cli.epub"), description=h("cli.epub_long"))
    p.add_argument("file", help=h("cli.epub_file"))
    common(p)
    p.add_argument("--method", default=D["method"], help="、".join(k for k, m in METHODS.items() if not m.get("hidden")))
    p.add_argument("--level", default=D["level"], choices=["word", "phrase", "vphrase", "sentence"], help=h("cli.level"))
    p.add_argument("--bold", type=int, default=D["bold"], help=h("cli.bold"))
    p.add_argument("--fade", type=int, default=D["fade"], help=h("cli.fade"))
    p.add_argument("--cap", type=int, default=D["cap"], help=h("cli.cap"))
    p.add_argument("--w-icr", dest="wIcr", type=int, default=D["wIcr"], help=h("cli.w_icr"))
    p.add_argument("--weight", type=int, default=D["weight"], help=h("cli.weight"))
    p.add_argument("--strength", type=int, default=D["strength"], help=h("cli.strength"))
    p.add_argument("--merge", type=int, default=D["merge"], help=h("cli.merge"))
    p.add_argument("--shelf", action="store_true", help=h("cli.shelf"))
    p.set_defaults(func=_cmd_epub)

    p = sub.add_parser("models", help=h("cli.models"))
    p.set_defaults(func=_cmd_models)
    p = sub.add_parser("download", help=h("cli.download"))
    p.add_argument("what", nargs="+", help=h("cli.download_what"))
    p.set_defaults(func=_cmd_download)
    p = sub.add_parser("mark-worker", help=h("cli.worker"))
    p.add_argument("dir")
    p.add_argument("--watch", type=int, help=argparse.SUPPRESS)
    p.set_defaults(func=_cmd_mark_worker)

    for name in ("monitor", "trial"):            # 開發用的子指令，沒有那些模組就沒有
        if importlib.util.find_spec(f"reading_highlight.{name}"):
            importlib.import_module(f"reading_highlight.{name}.commands").register(sub)
    return ap


def main(argv: list[str] | None = None) -> int:
    for s in (sys.stdout, sys.stderr):           # 系統語系不是 UTF-8 時，中文也印得出來
        if hasattr(s, "reconfigure"):
            s.reconfigure(errors="replace")
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except (RhlError, ValueError, FileNotFoundError, PermissionError) as e:
        print(f"✗ {e}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print(file=sys.stderr)
        return 130


if __name__ == "__main__":
    sys.exit(main())
