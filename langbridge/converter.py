"""Public conversion API."""
from __future__ import annotations

import os

from .clike import parse_clike
from .generate import GENERATORS as _BASE_GENERATORS
from .generate_more import GENERATORS_MORE
from .generate_script import GENERATORS_SCRIPT
from .scriptfront import (parse_haskell, parse_julia, parse_lua,
                          parse_perl, parse_r)
from .rubyfront import parse_ruby
from .asm import (disassemble, generate_asm, generate_binary, hex_dump,
                  parse_asm, parse_binary, parse_hex_dump)

GENERATORS = {**_BASE_GENERATORS, **GENERATORS_MORE, **GENERATORS_SCRIPT}
from .ir import ConversionError, ConversionResult
from .pyfront import parse_python

LANGUAGES = ("c", "cpp", "python", "javascript", "typescript", "java",
             "csharp", "go", "rust", "php", "ruby", "kotlin", "swift",
             "dart", "scala", "lua", "perl", "r", "julia",
             "haskell", "b", "asm", "binary")
ALIASES = {"py": "python", "js": "javascript", "node": "javascript",
           "c++": "cpp", "ts": "typescript", "c#": "csharp", "cs": "csharp",
           "golang": "go", "rs": "rust", "rb": "ruby", "kt": "kotlin",
           "pl": "perl", "jl": "julia", "hs": "haskell",
           "assembly": "asm", "nasm": "asm", "x86-64": "asm",
           "machine-code": "binary", "bin": "binary"}
EXTENSIONS = {".c": "c", ".h": "c", ".cpp": "cpp", ".cc": "cpp",
              ".cxx": "cpp", ".hpp": "cpp", ".py": "python",
              ".js": "javascript", ".mjs": "javascript", ".ts": "typescript",
              ".java": "java", ".cs": "csharp", ".go": "go", ".rs": "rust",
              ".php": "php", ".rb": "ruby", ".kt": "kotlin",
              ".kts": "kotlin", ".swift": "swift", ".dart": "dart",
              ".scala": "scala", ".sc": "scala", ".lua": "lua",
              ".pl": "perl", ".pm": "perl", ".r": "r", ".jl": "julia",
              ".hs": "haskell", ".lhs": "haskell", ".b": "b",
              ".asm": "asm", ".s": "asm", ".bin": "binary",
              ".hex": "binary"}
OUTPUT_EXTENSIONS = {"c": ".c", "cpp": ".cpp", "python": ".py",
                     "javascript": ".js", "typescript": ".ts",
                     "java": ".java", "csharp": ".cs", "go": ".go",
                     "rust": ".rs", "php": ".php", "ruby": ".rb",
                     "kotlin": ".kt", "swift": ".swift", "dart": ".dart",
                     "scala": ".scala", "lua": ".lua", "perl": ".pl",
                     "r": ".r", "julia": ".jl", "haskell": ".hs", "b": ".b",
                     "asm": ".asm", "binary": ".bin"}


def normalize_language(name: str) -> str:
    if not isinstance(name, str):
        raise ConversionError(
            f"unsupported language {name!r}; choose from {', '.join(LANGUAGES)}")
    key = name.strip().lower()
    key = ALIASES.get(key, key)
    if key not in LANGUAGES:
        raise ConversionError(
            f"unsupported language {name!r}; choose from {', '.join(LANGUAGES)}")
    return key


def detect_language(filename: str) -> str | None:
    if not isinstance(filename, str):
        return None
    return EXTENSIONS.get(os.path.splitext(filename)[1].lower())


def convert(source: str, source_language: str, target_language: str) -> ConversionResult:
    if not isinstance(source, str):
        raise ConversionError(
            f"source code must be str, got {type(source).__name__}")
    src_lang = normalize_language(source_language)
    dst_lang = normalize_language(target_language)
    if src_lang == "python":
        program, warnings = parse_python(source)
    elif src_lang == "ruby":
        program, warnings = parse_ruby(source)
    elif src_lang == "lua":
        program, warnings = parse_lua(source)
    elif src_lang == "perl":
        program, warnings = parse_perl(source)
    elif src_lang == "r":
        program, warnings = parse_r(source)
    elif src_lang == "julia":
        program, warnings = parse_julia(source)
    elif src_lang == "haskell":
        program, warnings = parse_haskell(source)
    elif src_lang == "asm":
        program, warnings = parse_asm(source)
    elif src_lang == "binary":
        program, warnings = parse_binary(parse_hex_dump(source))
    else:
        program, warnings = parse_clike(source, src_lang)
    if dst_lang == "asm":
        code, gen_warnings = generate_asm(program)
    elif dst_lang == "binary":
        raw, gen_warnings = generate_binary(program)
        code = hex_dump(raw)
        gen_warnings = gen_warnings + [
            "binary target is raw x86-64 machine code (not an ELF "
            "executable), shown here as a hex dump; the CLI writes raw "
            "bytes when the output file ends in .bin"]
    else:
        generator = GENERATORS[dst_lang]()
        code = generator.generate(program)
        gen_warnings = generator.warnings
    all_warnings = list(dict.fromkeys(warnings + gen_warnings))
    return ConversionResult(code=code, warnings=all_warnings,
                            source_language=src_lang, target_language=dst_lang)
