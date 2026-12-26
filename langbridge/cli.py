"""Command-line interface: ``python -m langbridge input.c --to python``."""
from __future__ import annotations

import argparse
import sys

from . import __version__
from .converter import LANGUAGES, convert, detect_language
from .ir import ConversionError


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="langbridge",
        description="Translate common teaching code between 23 targets: "
                    "20 programming languages, B, x86-64 assembly and "
                    "raw machine code.")
    parser.add_argument("input", nargs="?", default="-",
                        help="input file, or - for stdin (default)")
    parser.add_argument("--from", dest="source", choices=[*LANGUAGES, "py", "js", "c++", "c#", "assembly", "bin"],
                        help="source language (default: detect from extension)")
    parser.add_argument("--to", dest="target", required=False,
                        choices=[*LANGUAGES, "py", "js", "c++", "c#", "assembly", "bin"],
                        help="target language")
    parser.add_argument("-o", "--output", default="-",
                        help="output file, or - for stdout (default)")
    parser.add_argument("--web", action="store_true",
                        help="start the local drag-and-drop web UI")
    parser.add_argument("--host", default="127.0.0.1", help="web UI host")
    parser.add_argument("--port", type=int, default=8765, help="web UI port")
    parser.add_argument("--version", action="version",
                        version=f"langbridge {__version__}")
    return parser


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.web:
        from .web import serve
        serve(args.host, args.port)
        return 0
    if not args.target:
        parser.error("--to is required unless --web is used")

    if args.input == "-":
        source = sys.stdin.read()
        if args.source in ("binary", "bin"):
            source = sys.stdin.buffer.read().hex() if False else source
        source_lang = args.source
        if not source_lang:
            parser.error("--from is required when reading from stdin")
    else:
        try:
            if args.input.lower().endswith(".bin") or \
                    args.source in ("binary", "bin"):
                with open(args.input, "rb") as fh:
                    raw = fh.read()
                try:
                    text = raw.decode("ascii").strip()
                except UnicodeDecodeError:
                    text = ""
                import re as _re
                if text and _re.fullmatch(r"[0-9a-fA-F\s]+", text):
                    source = text  # hex text file, not raw bytes
                else:
                    source = raw.hex()
            else:
                with open(args.input, encoding="utf-8") as fh:
                    source = fh.read()
        except OSError as exc:
            print(f"error: cannot read {args.input}: {exc.strerror}", file=sys.stderr)
            return 2
        source_lang = args.source or detect_language(args.input)
        if not source_lang:
            parser.error(f"cannot detect language of {args.input}; pass --from")

    try:
        result = convert(source, source_lang, args.target)
    except ConversionError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    for warning in result.warnings:
        print(f"warning: {warning}", file=sys.stderr)

    if args.output == "-":
        sys.stdout.write(result.code)
    else:
        try:
            if result.target_language == "binary" and \
                    args.output.lower().endswith(".bin"):
                from .asm import parse_hex_dump
                with open(args.output, "wb") as fh:
                    fh.write(parse_hex_dump(result.code))
            else:
                with open(args.output, "w", encoding="utf-8") as fh:
                    fh.write(result.code)
        except OSError as exc:
            print(f"error: cannot write {args.output}: {exc.strerror}", file=sys.stderr)
            return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
