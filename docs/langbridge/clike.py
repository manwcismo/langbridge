"""Tokenizer + recursive-descent parser for brace-style languages.

C, C++, Java, C#, Go, Rust, TypeScript, JavaScript and PHP share enough
teaching-code syntax (braces, ``if``/``while``/``for``, infix operators)
to use one parser with per-language declaration / boilerplate handling.
Ruby and Python have their own front ends.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from . import ir
from .ir import ConversionError

C_TYPES = {
    "int": "int", "long": "int", "short": "int", "unsigned": "int",
    "size_t": "int", "double": "float", "float": "float",
    "char": "str", "bool": "bool", "_Bool": "bool", "void": "void",
    # C++
    "string": "str", "auto": None,
    # Java / C#
    "String": "str", "boolean": "bool", "var": None, "object": None,
    # Go
    "int64": "int", "int32": "int", "uint": "int", "byte": "int",
    "float64": "float", "float32": "float",
    # Rust
    "i32": "int", "i64": "int", "u32": "int", "u64": "int", "usize": "int",
    "f64": "float", "f32": "float", "str": "str",
    # TypeScript
    "number": "float", "any": None,
    # Kotlin / Swift / Scala / Dart
    "Int": "int", "Long": "int", "Short": "int", "Double": "float",
    "Float": "float", "Boolean": "bool", "Bool": "bool", "Unit": "void",
    "Any": None, "dynamic": None,
}
# Type names that may start a declaration in each language.  ``string`` is
# deliberately absent for Go/Rust value contexts handled elsewhere.
DECL_TYPES = {
    "c": {"int", "long", "short", "unsigned", "size_t", "double", "float",
          "char", "bool", "_Bool"},
    "cpp": {"int", "long", "short", "unsigned", "size_t", "double", "float",
            "char", "bool", "string", "auto"},
    "java": {"int", "long", "short", "double", "float", "char", "boolean",
             "String", "var"},
    "csharp": {"int", "long", "short", "double", "float", "char", "bool",
               "string", "var", "object"},
    "go": {"int", "int64", "int32", "uint", "byte", "float64", "float32",
           "string", "bool"},
    "rust": set(),
    "typescript": set(),
    "javascript": set(),
    "php": set(),
    "kotlin": set(),
    "swift": set(),
    "dart": {"int", "double", "String", "bool", "var", "final", "num"},
    "scala": set(),
}
MODIFIERS = {"public", "private", "protected", "static", "final", "const",
             "readonly", "virtual", "override", "abstract", "sealed",
             "async", "extern", "inline", "constexpr", "volatile",
             "transient", "synchronized", "native", "unsafe", "partial",
             "internal", "ref", "mut"}
MULTI_SYMS = ["===", "!==", "..=", "..<", "...", "==", "!=", "<=", ">=", "&&", "||",
              "++", "--", "+=", "-=", "*=", "/=", "%=", "<<", ">>", "=>",
              "->", ":=", "::", "..", "**", "??", "?.", "<-"]


@dataclass
class Token:
    kind: str  # num str ident sym comment template eof
    value: str
    line: int


def _decode_escapes(s: str) -> str:
    out, i = [], 0
    simple = {"n": "\n", "t": "\t", "r": "\r", "0": "\0", "\\": "\\",
              '"': '"', "'": "'", "`": "`", "a": "\a", "b": "\b", "f": "\f", "v": "\v"}
    while i < len(s):
        if s[i] == "\\" and i + 1 < len(s):
            nxt = s[i + 1]
            if nxt in simple:
                out.append(simple[nxt]); i += 2
            elif nxt == "x" and i + 3 < len(s) + 1 and len(s) >= i + 4:
                try:
                    out.append(chr(int(s[i + 2:i + 4], 16))); i += 4
                except ValueError:
                    out.append(nxt); i += 2
            else:
                out.append(nxt); i += 2
        else:
            out.append(s[i]); i += 1
    return "".join(out)


def tokenize(src: str, lang: str) -> list[Token]:
    toks: list[Token] = []
    i, line, n = 0, 1, len(src)
    while i < n:
        c = src[i]
        if c == "\n":
            line += 1; i += 1; continue
        if c.isspace():
            i += 1; continue
        if lang in ("c", "cpp") and c == "#" and (i == 0 or src[i - 1] == "\n"):
            while i < n and src[i] != "\n":
                i += 1
            continue
        if lang == "php" and c == "#":
            j = src.find("\n", i)
            j = n if j < 0 else j
            toks.append(Token("comment", src[i + 1:j].strip(), line)); i = j; continue
        if src.startswith("//", i):
            j = src.find("\n", i)
            j = n if j < 0 else j
            toks.append(Token("comment", src[i + 2:j].strip(), line)); i = j; continue
        if src.startswith("/*", i):
            j = src.find("*/", i + 2)
            if j < 0:
                raise ConversionError(f"line {line}: unterminated block comment")
            text = src[i + 2:j]
            toks.append(Token("comment", " ".join(text.split()), line))
            line += text.count("\n"); i = j + 2; continue
        # String prefixes: C# $"..." / @"..." / $@"...", Rust r"..."
        prefix = ""
        if c in "$@rs" and i + 1 < n and src[i + 1] in "\"'":
            prefix, i, c = c, i + 1, src[i + 1]
        elif c == "$" and src.startswith('$@"', i) or src.startswith('@$"', i):
            prefix, i, c = "$", i + 2, '"'
        if c in "\"'":
            quote, j, buf = c, i + 1, []
            while j < n and src[j] != quote:
                if src[j] == "\\" and j + 1 < n:
                    buf.append(src[j:j + 2]); j += 2
                elif src[j] == "\n":
                    raise ConversionError(f"line {line}: unterminated string")
                else:
                    buf.append(src[j]); j += 1
            if j >= n:
                raise ConversionError(f"line {line}: unterminated string")
            raw = "".join(buf)
            # C# $"...{expr}..." and PHP "...$var..." interpolation.
            if (lang == "csharp" and prefix == "$") or \
                    (lang in ("php", "kotlin", "dart", "scala")
                     and quote == '"' and "$" in raw) or \
                    (lang == "swift" and "\\(" in raw):
                if lang == "csharp":
                    pattern = r"\{([^{}]+)\}"
                elif lang == "swift":
                    pattern = r"\\\(([^{}]+)\)"
                else:
                    pattern = r"\$\{([^{}]+)\}|\$(\w+)"
                parts, last = [], 0
                for m in re.finditer(pattern, raw):
                    parts.append(("text", _decode_escapes(raw[last:m.start()])))
                    expr = m.group(1) or (m.group(2) if m.lastindex and m.lastindex >= 2 else "")
                    parts.append(("expr", expr))
                    last = m.end()
                parts.append(("text", _decode_escapes(raw[last:])))
                toks.append(Token("template", parts, line))
            else:
                toks.append(Token("str", _decode_escapes(raw), line))
            i = j + 1; continue
        if lang == "go" and c == "`":
            j = src.find("`", i + 1)
            if j < 0:
                raise ConversionError(f"line {line}: unterminated raw string")
            toks.append(Token("str", src[i + 1:j], line))
            line += src[i:j].count("\n"); i = j + 1; continue
        if lang in ("javascript", "typescript") and c == "`":
            j, parts, depth = i + 1, [], 0
            buf = []
            while j < n:
                if src.startswith("${", j) and depth == 0:
                    parts.append(("text", _decode_escapes("".join(buf)))); buf = []
                    depth = 1; j += 2; expr_start = j
                    while j < n and depth:
                        if src[j] == "{":
                            depth += 1
                        elif src[j] == "}":
                            depth -= 1
                            if depth == 0:
                                break
                        j += 1
                    parts.append(("expr", src[expr_start:j])); j += 1
                elif src[j] == "`" and depth == 0:
                    break
                else:
                    if src[j] == "\n":
                        line += 1
                    buf.append(src[j]); j += 1
            if j >= n:
                raise ConversionError(f"line {line}: unterminated template literal")
            parts.append(("text", _decode_escapes("".join(buf))))
            toks.append(Token("template", parts, line)); i = j + 1; continue
        if c.isdigit() or (c == "." and i + 1 < n and src[i + 1].isdigit()):
            m = re.match(r"0[xX][0-9a-fA-F_]+|\d[\d_]*\.(?!\.)\d*(?:[eE][+-]?\d+)?|\.\d+(?:[eE][+-]?\d+)?|\d[\d_]*(?:[eE][+-]?\d+)?", src[i:])
            text = m.group(0).replace("_", ""); j = i + len(m.group(0))
            while j < n and src[j] in "fFlLuUmM":  # numeric suffixes
                j += 1
            # Rust integer type suffixes: 10i32, 3usize, 1.5f64
            suffix = re.match(r"(?:i8|i16|i32|i64|u8|u16|u32|u64|usize|isize|f32|f64)\b", src[j:])
            if suffix:
                j += len(suffix.group(0))
            toks.append(Token("num", text, line)); i = j; continue
        if c.isalpha() or c in "_$":
            j = i
            while j < n and (src[j].isalnum() or src[j] in "_$"):
                j += 1
            toks.append(Token("ident", src[i:j], line)); i = j; continue
        matched = False
        for sym in MULTI_SYMS:
            if src.startswith(sym, i):
                toks.append(Token("sym", sym, line)); i += len(sym); matched = True; break
        if matched:
            continue
        if c in "(){}[];,.:?+-*/%<>=!&|^~":
            toks.append(Token("sym", c, line)); i += 1; continue
        raise ConversionError(f"line {line}: unexpected character {c!r}")
    toks.append(Token("eof", "", line))
    return toks


class CLikeParser:
    def __init__(self, src: str, lang: str):
        self.lang = lang
        if lang == "php":
            src = re.sub(r"^\s*<\?php\b", "", src)
            src = re.sub(r"\?>\s*$", "", src)
        if lang == "b":
            # B escapes: *n newline, *t tab, *0 NUL, ** asterisk
            src = src.replace("*n", "\\n").replace("*t", "\\t") \
                     .replace("*0", "\\0").replace("**", "*")
        self.toks = tokenize(src, lang)
        self.pos = 0
        self.warnings: list[str] = []

    # ------------------------------------------------------------- helpers
    @property
    def cur(self) -> Token:
        return self.toks[self.pos]

    def peek(self, k=1) -> Token:
        return self.toks[min(self.pos + k, len(self.toks) - 1)]

    def advance(self) -> Token:
        t = self.cur
        if self.pos < len(self.toks) - 1:
            self.pos += 1
        return t

    def at_sym(self, *syms) -> bool:
        return self.cur.kind == "sym" and self.cur.value in syms

    def at_ident(self, *names) -> bool:
        return self.cur.kind == "ident" and self.cur.value in names

    def expect_sym(self, sym):
        if not self.at_sym(sym):
            raise ConversionError(
                f"line {self.cur.line}: expected {sym!r}, got {self.cur.value!r}")
        self.advance()

    def collect_comments(self) -> list:
        out = []
        while self.cur.kind == "comment":
            out.append(ir.Comment(self.advance().value))
        return out

    @staticmethod
    def clean_name(name: str) -> str:
        return name[1:] if name.startswith("$") else name

    def skip_modifiers(self):
        while self.cur.kind == "ident" and self.cur.value in MODIFIERS:
            self.advance()

    def _type_at(self, i: int):
        """Return (type_hint, next_index) if a type starts at token i."""
        toks = self.toks
        # qualified names: std::string, System.String, Vec<i32>, []int
        if toks[i].value == "[" and toks[i + 1].value == "]":
            inner, j = self._type_at(i + 2)
            return "list", j
        if toks[i].kind != "ident":
            return None, i
        name = toks[i].value
        j = i + 1
        while toks[j].value in ("::", ".") and toks[j + 1].kind == "ident":
            name = toks[j + 1].value
            j += 2
        hint = C_TYPES.get(name, None)
        known = name in C_TYPES or name in (
            "Vec", "vector", "ArrayList", "List", "array", "StringBuilder")
        if toks[j].value == "<":
            depth = 0
            while j < len(toks):
                if toks[j].value == "<":
                    depth += 1
                elif toks[j].value == ">":
                    depth -= 1
                    if depth == 0:
                        j += 1
                        break
                elif toks[j].value == ">>":
                    depth -= 2
                    j += 1
                    if depth <= 0:
                        break
                j += 1
            return "list", j
        while toks[j].value == "[" and toks[j + 1].value == "]":
            hint = "list"
            j += 2
        if toks[j].value == "[" and name in ("Array", "List", "Seq",
                                             "Vector", "Option"):
            close = j + 1
            depth = 1
            while close < len(toks) and depth:
                if toks[close].value == "[":
                    depth += 1
                elif toks[close].value == "]":
                    depth -= 1
                close += 1
            return "list", close
        while toks[j].value in ("*", "&", "?"):
            if name == "char":
                hint = "str"
            j += 1
        if not known and hint is None:
            return None, i
        return hint, j

    def parse_type(self):
        hint, j = self._type_at(self.pos)
        if j == self.pos:
            return None
        self.pos = j
        return hint

    # -------------------------------------------------------------- program
    def parse(self) -> ir.Program:
        body = []
        while self.cur.kind != "eof":
            body.extend(self.collect_comments())
            if self.cur.kind == "eof":
                break
            if self.at_sym(";"):
                self.advance(); continue
            body.extend(self.parse_top_level())
        return ir.Program(body)

    def _matching(self, i, open_sym="(", close_sym=")"):
        depth = 0
        j = i
        while j < len(self.toks):
            if self.toks[j].value == open_sym:
                depth += 1
            elif self.toks[j].value == close_sym:
                depth -= 1
                if depth == 0:
                    return j
            j += 1
        return -1

    def _looks_like_typed_function(self) -> bool:
        # [modifiers] type name ( ... ) [-> type | : type] {
        i = self.pos
        while self.toks[i].kind == "ident" and self.toks[i].value in MODIFIERS:
            i += 1
        _hint, j = self._type_at(i)
        if j == i:
            return False
        i = j
        while self.toks[i].value in ("*", "&"):
            i += 1
        if self.toks[i].kind != "ident" or self.toks[i + 1].value != "(":
            return False
        close = self._matching(i + 1)
        if close < 0:
            return False
        k = close + 1
        if self.toks[k].value in ("->", ":"):
            _h, k2 = self._type_at(k + 1)
            k = k2 if k2 > k + 1 else k + 2
        return self.toks[k].value == "{"

    # Backwards-compatible alias used by older code paths.
    _looks_like_c_function = _looks_like_typed_function

    def parse_top_level(self) -> list:
        # ---- boilerplate that carries no teaching-code meaning
        if self.at_ident("package") and self.lang in ("go", "java"):
            while not self.at_sym(";") and self.cur.kind != "eof" \
                    and self.cur.line == self.toks[self.pos].line:
                # Go package clause has no semicolon; stop at line end.
                if self.lang == "go" and self.peek().line != self.cur.line:
                    self.advance(); break
                self.advance()
            if self.at_sym(";"):
                self.advance()
            return []
        if self.at_ident("import") and self.lang in ("go", "java", "typescript", "javascript"):
            self.advance()
            if self.at_sym("("):  # Go import block
                close = self._matching(self.pos)
                self.pos = close + 1 if close >= 0 else self.pos
            else:
                line = self.cur.line
                while self.cur.kind != "eof" and not self.at_sym(";") \
                        and self.cur.line == line:
                    self.advance()
                if self.at_sym(";"):
                    self.advance()
            return []
        if self.at_ident("using") and self.lang in ("cpp", "csharp"):
            # using namespace std; / using System; / using X = Y;
            # (a C# using-block `using (...) {}` is not boilerplate)
            if self.peek().value != "(":
                while not self.at_sym(";") and self.cur.kind != "eof":
                    self.advance()
                if self.at_sym(";"):
                    self.advance()
                return []
        if self.at_ident("namespace") and self.lang in ("cpp", "csharp"):
            self.advance()
            while not self.at_sym("{", ";") and self.cur.kind != "eof":
                self.advance()
            if self.at_sym("{"):
                return self.parse_block_top()
            self.advance()
            return []
        if self.at_sym("@"):
            self.advance()
            if self.cur.kind == "ident":
                self.advance()
            return self.parse_top_level()
        if self.at_ident("export") and self.lang in ("typescript", "javascript"):
            self.advance()
            return self.parse_top_level()
        # class wrapper: Java/C# (and simple C++): unwrap members.
        save = self.pos
        self.skip_modifiers()
        if self.at_ident("class", "interface", "struct", "record", "object"):
            self.advance()
            if self.cur.kind == "ident":
                self.advance()
            while not self.at_sym("{", ";") and self.cur.kind != "eof":
                self.advance()
            if self.at_sym("{"):
                self.warnings.append(
                    "class wrapper stripped; methods become plain functions")
                return self.parse_block_top()
            if self.at_sym(";"):
                self.advance()
            return []
        self.pos = save
        if self.lang in ("javascript", "typescript", "php", "perl", "r") \
                and self.at_ident("function"):
            return [self.parse_js_function()]
        if self.lang == "go" and self.at_ident("func"):
            return [self.parse_go_function()]
        if self.lang == "rust" and self.at_ident("fn"):
            return [self.parse_rust_function()]
        if self.lang in ("kotlin", "swift", "scala") and self.at_ident(
                "fun", "func", "def"):
            return [self.parse_keyword_function()]
        if self.lang in ("c", "cpp", "java", "csharp", "typescript", "dart") \
                and self._looks_like_typed_function():
            return [self.parse_typed_function()]
        if self.lang == "b" and self.cur.kind == "ident" \
                and self.peek().value == "(":
            close = self._matching(self.pos + 1)
            if close > 0 and self.toks[close + 1].value == "{":
                name = self.advance().value
                params = self.parse_params(c_style=False)
                body = self.parse_block()
                return [ir.Function(name, params, body, None)]
        return self.parse_statement()

    def parse_block_top(self) -> list:
        self.expect_sym("{")
        body = []
        while not self.at_sym("}"):
            if self.cur.kind == "eof":
                raise ConversionError("unexpected end of input inside block")
            body.extend(self.collect_comments())
            if self.at_sym("}"):
                break
            if self.at_sym(";"):
                self.advance(); continue
            body.extend(self.parse_top_level())
        self.expect_sym("}")
        return body

    def parse_typed_function(self) -> ir.Function:
        self.skip_modifiers()
        ret = self.parse_type()
        while self.at_sym("*", "&"):
            self.advance()
        name = self.clean_name(self.advance().value)
        if name == "Main" and self.lang == "csharp":
            name = "main"
        params = self.parse_params(c_style=True)
        if self.at_sym("->", ":"):
            self.advance()
            ret = self.parse_type() or ret
        # C++ trailing const / noexcept, Java throws
        while self.cur.kind == "ident" and self.cur.value in (
                "const", "noexcept", "throws", "override"):
            self.advance()
            while self.cur.kind == "ident" and not self.at_sym("{"):
                self.advance()
        body = self.parse_block()
        return ir.Function(name, params, body, ret)

    parse_c_function = parse_typed_function

    def parse_js_function(self) -> ir.Function:
        self.advance()  # function
        if self.at_sym("*"):
            self.advance()
        name = self.clean_name(self.advance().value)
        params = self.parse_params(c_style=False)
        ret = None
        if self.at_sym(":"):
            self.advance()
            ret = self.parse_type()
        body = self.parse_block()
        return ir.Function(name, params, body, ret)

    def parse_go_function(self) -> ir.Function:
        self.advance()  # func
        if self.at_sym("("):  # method receiver: func (r T) Name(...)
            close = self._matching(self.pos)
            self.pos = close + 1
            self.warnings.append("Go method receiver dropped; converted to a plain function")
        name = self.advance().value
        params = self.parse_params(c_style=False)
        ret = None
        if not self.at_sym("{"):
            if self.at_sym("("):
                close = self._matching(self.pos)
                self.pos = close + 1
                self.warnings.append("multiple Go return values are not supported")
            else:
                ret = self.parse_type()
        body = self.parse_block()
        return ir.Function(name, params, body, ret)

    def parse_rust_function(self) -> ir.Function:
        self.advance()  # fn
        name = self.advance().value
        params = self.parse_params(c_style=False)
        ret = None
        if self.at_sym("->"):
            self.advance()
            ret = self.parse_type()
        body = self.parse_block()
        return ir.Function(name, params, body, ret)

    def parse_keyword_function(self) -> ir.Function:
        self.skip_modifiers()
        self.advance()  # fun / func / def
        name = self.advance().value
        params = self.parse_params(c_style=False)
        ret = None
        if self.at_sym("->", ":"):
            self.advance()
            ret = self.parse_type()
        if self.at_sym("="):  # Scala/Kotlin expression body
            self.advance()
            if self.at_sym("{"):
                return ir.Function(name, params, self.parse_block(), ret)
            return ir.Function(name, params,
                               [ir.Return(self.parse_expr())], ret)
        body = self.parse_block()
        return ir.Function(name, params, body, ret)

    def parse_params(self, c_style: bool) -> list:
        self.expect_sym("(")
        params = []
        if self.at_sym(")"):
            self.advance(); return params
        while True:
            if self.at_ident("void") and self.peek().value == ")":
                self.advance(); break
            self.skip_modifiers()
            ptype = None
            # name: type  (TypeScript / Rust)
            if self.lang == "swift" and self.cur.kind == "ident" \
                    and self.peek().kind == "ident" \
                    and self.toks[self.pos + 2].value == ":":
                self.advance()  # external label / _
                pname = self.advance().value
                self.advance()
                ptype = self.parse_type()
            elif self.cur.kind == "ident" and self.peek().value == ":" \
                    and self.lang in ("typescript", "rust", "kotlin",
                                      "swift", "scala"):
                pname = self.clean_name(self.advance().value)
                self.advance()
                if self.at_sym("&"):
                    self.advance()
                ptype = self.parse_type()
            elif self.lang == "go" and self.cur.kind == "ident":
                # Go: name type, or a, b int
                names = [self.advance().value]
                while self.at_sym(",") and self.peek().kind == "ident" \
                        and self.toks[self.pos + 2].kind == "ident":
                    self.advance()
                    names.append(self.advance().value)
                ptype = self.parse_type()
                for pname in names:
                    params.append((pname, ptype, None))
                if self.at_sym(","):
                    self.advance(); continue
                break
            elif c_style or self.lang in ("cpp", "java", "csharp"):
                ptype = self.parse_type()
                while self.at_sym("*", "&"):
                    self.advance()
                if self.cur.kind != "ident":
                    raise ConversionError(
                        f"line {self.cur.line}: expected parameter name")
                pname = self.clean_name(self.advance().value)
            else:
                if self.cur.kind != "ident":
                    raise ConversionError(
                        f"line {self.cur.line}: expected parameter name")
                pname = self.clean_name(self.advance().value)
                if self.at_sym(":"):
                    self.advance()
                    ptype = self.parse_type()
                if self.at_sym("?"):
                    self.advance()
            if self.at_sym("["):
                while not self.at_sym("]") and self.cur.kind != "eof":
                    self.advance()
                self.expect_sym("]")
                ptype = "list"
            default = None
            if self.at_sym("="):
                self.advance(); default = self.parse_expr()
            params.append((pname, ptype, default))
            if self.at_sym(","):
                self.advance()
                if self.at_sym(")"):
                    break
                continue
            break
        self.expect_sym(")")
        return params

    def parse_block(self) -> list:
        self.expect_sym("{")
        body = []
        while not self.at_sym("}"):
            if self.cur.kind == "eof":
                raise ConversionError("unexpected end of input inside block")
            body.extend(self.collect_comments())
            if self.at_sym("}"):
                break
            body.extend(self.parse_statement())
        self.expect_sym("}")
        return body

    def parse_body(self) -> list:
        if self.at_sym("{"):
            return self.parse_block()
        return self.parse_statement()

    # ------------------------------------------------------------ statements
    def parse_statement(self) -> list:
        comments = self.collect_comments()
        if comments:
            return comments + self.parse_statement()
        t = self.cur
        if t.kind == "eof":
            return []
        if self.at_sym("{"):
            return self.parse_block()
        if self.at_sym(";"):
            self.advance(); return []
        if self.at_ident("if"):
            return [self.parse_if()]
        if self.at_ident("while"):
            self.advance()
            cond = self.parse_condition()
            return [ir.While(cond, self.parse_body())]
        if self.lang == "rust" and self.at_ident("loop"):
            self.advance()
            return [ir.While(ir.Literal(True), self.parse_body())]
        if self.at_ident("for"):
            return [self.parse_for()]
        if self.at_ident("foreach") and self.lang in ("csharp", "php", "perl"):
            return [self.parse_foreach()]
        if self.at_ident("return"):
            self.advance()
            if self.at_sym(";") or self.at_sym("}"):
                if self.at_sym(";"):
                    self.advance()
                return [ir.Return(None)]
            value = self.parse_expr()
            self._semi()
            return [ir.Return(value)]
        if self.at_ident("break"):
            self.advance(); self._semi(); return [ir.Break()]
        if self.at_ident("continue"):
            self.advance(); self._semi(); return [ir.Continue()]
        if self.at_ident("switch", "match", "try", "do"):
            raise ConversionError(
                f"line {t.line}: '{t.value}' is not in the supported subset")
        if self.lang in ("javascript", "typescript", "php", "perl", "r") \
                and self.at_ident("function"):
            return [self.parse_js_function()]
        if self.lang == "go" and self.at_ident("func"):
            return [self.parse_go_function()]
        if self.lang == "rust" and self.at_ident("fn"):
            return [self.parse_rust_function()]
        if self.lang in ("kotlin", "swift", "scala") and self.at_ident(
                "fun", "func", "def"):
            return [self.parse_keyword_function()]
        if self.lang in ("c", "cpp", "java", "csharp", "typescript", "dart") \
                and self._looks_like_typed_function():
            return [self.parse_typed_function()]
        # C++ stream output: std::cout << a << " " << b << std::endl;
        if self.lang == "cpp" and self._is_cout_start():
            return [self.parse_cout()]
        if self.lang == "perl" and self.at_ident("print", "say"):
            self.advance()
            if self.at_sym("("):
                self.advance()
                args = []
                if not self.at_sym(")"):
                    while True:
                        args.append(self.parse_expr())
                        if self.at_sym(","):
                            self.advance(); continue
                        break
                self.expect_sym(")")
                self._semi()
                return [ir.Print(self._strip_trailing_newline(args))]
            args = [self.parse_expr()]
            while self.at_sym(","):
                self.advance(); args.append(self.parse_expr())
            self._semi()
            return [ir.Print(self._strip_trailing_newline(args))]
        if self.lang == "php" and self.at_ident("echo"):
            self.advance()
            args = [self.parse_expr()]
            while self.at_sym(","):
                self.advance(); args.append(self.parse_expr())
            self._semi()
            return [ir.Print(self._strip_trailing_newline(args))]
        # declarations
        decls = self._try_declaration()
        if decls is not None:
            self._semi()
            return decls
        stmt = self.parse_expr_statement()
        self._semi()
        return [stmt] if stmt is not None else []

    def parse_condition(self):
        """Condition with or without parentheses (Go/Rust omit them)."""
        if self.at_sym("("):
            # Could be a parenthesised condition; in Go/Rust `if (x) {`
            # is also legal, so consuming the parens is safe here.
            self.advance()
            cond = self.parse_expr()
            self.expect_sym(")")
            return cond
        return self.parse_expr()

    def _is_cout_start(self) -> bool:
        toks, i = self.toks, self.pos
        if toks[i].value == "std" and toks[i + 1].value == "::":
            i += 2
        return toks[i].value == "cout" and toks[i + 1].value == "<<"

    def parse_cout(self) -> ir.Print:
        if self.at_ident("std"):
            self.advance(); self.expect_sym("::")
        self.advance()  # cout
        args = []
        while self.at_sym("<<"):
            self.advance()
            if self.at_ident("std") and self.peek().value == "::" \
                    and self.toks[self.pos + 2].value == "endl":
                self.pos += 3
                continue
            if self.at_ident("endl"):
                self.advance(); continue
            self._no_shift = True
            try:
                args.append(self.parse_expr())
            finally:
                self._no_shift = False
        self._semi()
        return ir.Print(self._strip_trailing_newline(args))

    @staticmethod
    def _strip_trailing_newline(args):
        if args and isinstance(args[-1], ir.Literal) \
                and isinstance(args[-1].value, str) \
                and args[-1].value.endswith("\n"):
            args = list(args)
            args[-1] = ir.Literal(args[-1].value[:-1])
            if args[-1].value == "":
                args.pop()
        return args

    def _semi(self):
        if self.at_sym(";"):
            self.advance()
        elif self.lang in ("c", "cpp", "java", "csharp", "php", "dart", "perl", "b") \
                and not self.at_sym("}"):
            raise ConversionError(
                f"line {self.cur.line}: expected ';', got {self.cur.value!r}")
        # JS/TS/Go/Rust: semicolon optional in the teaching subset.

    # ---------------------------------------------------------- declarations
    def _try_declaration(self):
        lang = self.lang
        if lang in ("javascript", "typescript") \
                and self.at_ident("let", "var", "const"):
            return self.parse_js_decl()
        if lang == "rust" and self.at_ident("let", "const", "static"):
            return self.parse_rust_decl()
        if lang in ("kotlin", "swift", "scala") and self.at_ident(
                "val", "var", "let"):
            self.advance()
            if self.cur.kind != "ident":
                raise ConversionError(
                    f"line {self.cur.line}: expected variable name")
            name = self.advance().value
            ptype = None
            if self.at_sym(":"):
                self.advance()
                ptype = self.parse_type()
                if self.at_sym("[") and self.peek().value == "]":
                    self.advance(); self.advance(); ptype = "list"
            init = None
            if self.at_sym("="):
                self.advance(); init = self.parse_expr()
            return [ir.VarDecl(name, init, ptype)]
        if lang == "go":
            if self.at_ident("var", "const"):
                return self.parse_go_decl()
            if self.cur.kind == "ident" and self.peek().value == ":=":
                name = self.advance().value
                self.advance()
                return [ir.VarDecl(name, self.parse_expr(), None)]
            return None
        if lang == "b" and self.at_ident("auto", "extrn"):
            keyword = self.advance().value
            decls = []
            while self.cur.kind == "ident":
                name = self.advance().value
                init = None
                if self.at_sym("["):
                    self.advance()
                    size = None
                    if not self.at_sym("]"):
                        size = self.parse_expr()
                    self.expect_sym("]")
                    if isinstance(size, ir.Literal) and isinstance(size.value, int):
                        init = ir.ListLit([ir.Literal(0)
                                           for _ in range(size.value)])
                    else:
                        init = ir.ListLit([])
                elif self.at_sym("="):
                    self.advance(); init = self.parse_expr()
                if keyword == "auto":
                    decls.append(ir.VarDecl(name, init, None))
                if self.at_sym(","):
                    self.advance(); continue
                break
            return decls
        if lang in DECL_TYPES and DECL_TYPES[lang] and self._is_typed_decl_start():
            return self.parse_typed_decl()
        # C++: std::string s = ...;  std::vector<int> xs = {...};
        if lang == "cpp" and self.at_ident("std") \
                and self.peek().value == "::":
            save = self.pos
            hint = self.parse_type()
            if self.cur.kind == "ident":
                return self._decl_list(hint)
            self.pos = save
        return None

    def _is_typed_decl_start(self) -> bool:
        i = self.pos
        while self.toks[i].kind == "ident" and self.toks[i].value in MODIFIERS:
            i += 1
        if self.toks[i].kind != "ident" \
                or self.toks[i].value not in DECL_TYPES.get(self.lang, set()):
            # generic containers: vector<int> xs, List<int> xs
            if self.toks[i].value in ("vector", "List", "ArrayList") \
                    and self.toks[i + 1].value == "<":
                _h, j = self._type_at(i)
                return self.toks[j].kind == "ident"
            return False
        _hint, j = self._type_at(i)
        while self.toks[j].value in ("*", "&"):
            j += 1
        return self.toks[j].kind == "ident"

    _is_c_decl_start = _is_typed_decl_start

    def parse_typed_decl(self) -> list:
        self.skip_modifiers()
        hint = self.parse_type()
        return self._decl_list(hint)

    parse_c_decl = parse_typed_decl

    def _decl_list(self, ptype) -> list:
        decls = []
        while True:
            is_ptr = False
            while self.at_sym("*", "&"):
                is_ptr = True; self.advance()
            if self.cur.kind != "ident":
                raise ConversionError(
                    f"line {self.cur.line}: expected variable name")
            name = self.clean_name(self.advance().value)
            this_type = ptype
            if is_ptr and ptype == "str":
                this_type = "str"
            init = None
            if self.at_sym("["):
                self.advance()
                size = None
                if not self.at_sym("]"):
                    size = self.parse_expr()
                self.expect_sym("]")
                this_type = "list"
                if self.at_sym("="):
                    self.advance(); init = self.parse_expr()
                elif isinstance(size, ir.Literal) and isinstance(size.value, int):
                    zero = 0.0 if ptype == "float" else 0
                    init = ir.ListLit([ir.Literal(zero)
                                       for _ in range(size.value)])
                else:
                    init = ir.ListLit([])
            elif self.at_sym("="):
                self.advance(); init = self.parse_expr()
            elif self.at_sym("(") and self.lang == "cpp":
                # constructor-style: std::string s("hi"); int x(5);
                self.advance()
                init = self.parse_expr()
                self.expect_sym(")")
            elif self.at_sym("{") and self.lang == "cpp":
                init = self.parse_expr()
            decls.append(ir.VarDecl(name, init, this_type))
            if self.at_sym(","):
                self.advance(); continue
            break
        return decls

    def parse_rust_decl(self) -> list:
        self.advance()  # let / const / static
        if self.at_ident("mut"):
            self.advance()
        if self.cur.kind != "ident":
            raise ConversionError(
                f"line {self.cur.line}: expected variable name")
        name = self.advance().value
        ptype = None
        if self.at_sym(":"):
            self.advance()
            if self.at_sym("&"):
                self.advance()
            ptype = self.parse_type()
        init = None
        if self.at_sym("="):
            self.advance(); init = self.parse_expr()
        return [ir.VarDecl(name, init, ptype)]

    def parse_go_decl(self) -> list:
        self.advance()  # var / const
        if self.at_sym("("):
            self.advance()
            decls = []
            while not self.at_sym(")"):
                decls.extend(self._go_decl_one())
                if self.at_sym(";"):
                    self.advance()
            self.expect_sym(")")
            return decls
        return self._go_decl_one()

    def _go_decl_one(self) -> list:
        names = []
        while self.cur.kind == "ident":
            names.append(self.advance().value)
            if self.at_sym(",") and self.peek().kind == "ident":
                self.advance(); continue
            break
        ptype = None
        if not self.at_sym("="):
            ptype = self.parse_type()
        inits = []
        if self.at_sym("="):
            self.advance()
            inits.append(self.parse_expr())
            while self.at_sym(","):
                self.advance(); inits.append(self.parse_expr())
        decls = []
        for idx, name in enumerate(names):
            init = inits[idx] if idx < len(inits) else None
            decls.append(ir.VarDecl(name, init, ptype))
        return decls

    def parse_foreach(self):
        self.advance()  # foreach
        self.expect_sym("(")
        if self.lang in ("php", "perl"):
            iterable = self.parse_expr()
            if not self.at_ident("as"):
                raise ConversionError(
                    f"line {self.cur.line}: expected 'as' in foreach")
            self.advance()
            var = self.clean_name(self.advance().value)
            if self.at_sym("=>"):
                self.advance()
                var = self.clean_name(self.advance().value)
                self.warnings.append("foreach key variable dropped")
            self.expect_sym(")")
            return ir.ForEach(var, iterable, self.parse_body())
        # C#: foreach (var x in xs)
        self.skip_modifiers()
        hint = self.parse_type()
        if hint is None and self.at_ident("var"):
            self.advance()
        var = self.advance().value
        if not self.at_ident("in"):
            raise ConversionError(
                f"line {self.cur.line}: expected 'in' in foreach")
        self.advance()
        iterable = self.parse_expr()
        self.expect_sym(")")
        return ir.ForEach(var, iterable, self.parse_body())

    def parse_js_decl(self) -> list:
        self.advance()  # let/var/const
        decls = []
        while True:
            if self.cur.kind != "ident":
                raise ConversionError(f"line {self.cur.line}: expected variable name")
            name = self.advance().value
            ptype = None
            if self.at_sym(":"):
                self.advance()
                ptype = self.parse_type()
                if self.at_sym("[") and self.peek().value == "]":
                    self.advance(); self.advance(); ptype = "list"
            init = None
            if self.at_sym("="):
                self.advance()
                # arrow function: (a, b) => expr | a => expr | (a) => { ... }
                arrow = self._try_arrow(name)
                if arrow is not None:
                    decls.append(arrow)
                    if self.at_sym(","):
                        self.advance(); continue
                    break
                init = self.parse_expr()
            decls.append(ir.VarDecl(name, init, ptype))
            if self.at_sym(","):
                self.advance(); continue
            break
        return decls

    def _try_arrow(self, name):
        save = self.pos
        params = None
        if self.at_sym("("):
            depth, j = 0, self.pos
            while j < len(self.toks):
                if self.toks[j].value == "(":
                    depth += 1
                elif self.toks[j].value == ")":
                    depth -= 1
                    if depth == 0:
                        break
                j += 1
            k = j + 1
            if self.toks[k].value == ":":
                _h, k = self._type_at(k + 1)
            if self.toks[k].value == "=>":
                params = self.parse_params(c_style=False)
                if self.at_sym(":"):
                    self.advance(); self.parse_type()
        elif self.cur.kind == "ident" and self.peek().value == "=>":
            params = [(self.advance().value, None, None)]
        if params is None:
            self.pos = save
            return None
        self.expect_sym("=>")
        if self.at_sym("{"):
            body = self.parse_block()
        else:
            body = [ir.Return(self.parse_expr())]
        return ir.Function(name, params, body, None)

    def parse_if(self) -> ir.If:
        self.advance()
        prelude = []
        if self.lang == "go" and not self.at_sym("("):
            # if x := f(); x > 0 { ... }
            save = self.pos
            decls = self._try_declaration()
            if decls is not None and self.at_sym(";"):
                self.advance()
                prelude = decls
            else:
                self.pos = save
        cond = self.parse_condition()
        body = self.parse_body()
        orelse = []
        self.collect_comments()
        if self.at_ident("else"):
            self.advance()
            if self.at_ident("if"):
                orelse = [self.parse_if()]
            else:
                orelse = self.parse_body()
        node = ir.If(cond, body, orelse)
        if prelude:
            # Represent init+if as a block-like If with true condition is
            # wrong; instead attach prelude by wrapping in a While-free
            # sequence via a synthetic If(True) is also wrong.  Caller
            # expects one node, so store prelude in body of a wrapper:
            return ir.If(ir.Literal(True), prelude + [node], [])
        return node

    def parse_for(self):
        self.advance()
        # Rust: for x in 0..10 / 0..=9 / xs / xs.iter() { }
        if self.lang == "rust":
            var = self.advance().value
            if not self.at_ident("in"):
                raise ConversionError(
                    f"line {self.cur.line}: expected 'in' in for loop")
            self.advance()
            if self.at_sym("&"):
                self.advance()
            start_expr = self.parse_expr()
            if self.at_sym("..", "..="):
                inclusive = self.advance().value == "..="
                stop = self.parse_expr()
                if inclusive:
                    stop = ir.BinOp("+", stop, ir.Literal(1))
                return ir.ForRange(var, start_expr, stop, None,
                                   self.parse_body())
            iterable = start_expr
            if isinstance(iterable, ir.Call) and isinstance(iterable.func, ir.Member) \
                    and iterable.func.attr in ("iter", "into_iter", "iter_mut"):
                iterable = iterable.func.obj
            return ir.ForEach(var, iterable, self.parse_body())
        # Go: for cond {} / for {} / for i, x := range xs {} / classic
        if self.lang == "go" and not self.at_sym("("):
            if self.at_sym("{"):
                return ir.While(ir.Literal(True), self.parse_body())
            save = self.pos
            # range form
            names = []
            while self.cur.kind == "ident":
                names.append(self.advance().value)
                if self.at_sym(","):
                    self.advance(); continue
                break
            if names and self.at_sym(":=") and self.peek().value == "range":
                self.advance(); self.advance()
                iterable = self.parse_expr()
                var = names[-1]
                if len(names) > 1 and names[0] != "_":
                    self.warnings.append("range index variable dropped")
                return ir.ForEach(var, iterable, self.parse_body())
            self.pos = save
            # classic form has semicolons; condition-only does not
            depth, j, classic = 0, self.pos, False
            while j < len(self.toks):
                v = self.toks[j].value
                if v in ("(", "["):
                    depth += 1
                elif v in (")", "]"):
                    depth -= 1
                elif depth == 0 and v == ";":
                    classic = True; break
                elif depth == 0 and v == "{":
                    break
                j += 1
            if not classic:
                cond = self.parse_expr()
                return ir.While(cond, self.parse_body())
            init = None
            decls = self._try_declaration()
            if decls is not None:
                init = decls[0] if len(decls) == 1 else decls
            else:
                init = self.parse_expr_statement()
            self.expect_sym(";")
            cond = None if self.at_sym(";") else self.parse_expr()
            self.expect_sym(";")
            step = None if self.at_sym("{") else self.parse_expr_statement()
            return ir.For(init, cond, step, self.parse_body())

        if self.lang in ("kotlin", "swift", "scala", "r"):
            parenthesised = self.at_sym("(")
            if parenthesised:
                self.advance()
            var = self.advance().value
            if not (self.at_ident("in") or self.at_sym("<-")):
                raise ConversionError(
                    f"line {self.cur.line}: expected 'in' in for loop")
            self.advance()
            start_expr = self.parse_expr()
            # range operators
            if self.at_ident("until", "downTo"):
                kind = self.advance().value
                stop = self.parse_expr()
                step = None
                if self.at_ident("step"):
                    self.advance()
                    step_val = self.parse_expr()
                    step = ir.UnaryOp("-", step_val) if kind == "downTo" else step_val
                elif kind == "downTo":
                    step = ir.Literal(-1)
                    stop = ir.BinOp("-", stop, ir.Literal(1))
                if parenthesised:
                    self.expect_sym(")")
                return ir.ForRange(var, start_expr, stop, step,
                                   self.parse_body())
            if self.at_sym("..", "..<", "...") or (
                    self.lang == "r" and self.at_sym(":")):
                op = self.advance().value
                stop = self.parse_expr()
                if op in ("..", "...", ":"):
                    stop = ir.BinOp("+", stop, ir.Literal(1))
                if parenthesised:
                    self.expect_sym(")")
                return ir.ForRange(var, start_expr, stop, None,
                                   self.parse_body())
            if parenthesised:
                self.expect_sym(")")
            return ir.ForEach(var, start_expr, self.parse_body())
        self.expect_sym("(")
        init = None
        if not self.at_sym(";"):
            if self.lang in ("javascript", "typescript") \
                    and self.at_ident("let", "var", "const"):
                save = self.pos
                self.advance()
                if self.cur.kind == "ident" and self.peek().value in ("of", "in"):
                    var = self.advance().value
                    kind = self.advance().value
                    iterable = self.parse_expr(); self.expect_sym(")")
                    if kind == "in":
                        self.warnings.append(
                            "for...in converted to for...of semantics")
                    return ir.ForEach(var, iterable, self.parse_body())
                self.pos = save
                decls = self.parse_js_decl()
                init = decls[0] if len(decls) == 1 else decls
            elif self.lang in ("java", "cpp") and self._is_typed_decl_start():
                # Java enhanced for: for (int x : xs) ; C++: for (auto x : xs)
                save = self.pos
                self.skip_modifiers()
                self.parse_type()
                if self.cur.kind == "ident" and self.peek().value == ":":
                    var = self.advance().value
                    self.advance()
                    iterable = self.parse_expr(); self.expect_sym(")")
                    return ir.ForEach(var, iterable, self.parse_body())
                self.pos = save
                decls = self.parse_typed_decl()
                init = decls[0] if len(decls) == 1 else decls
            elif self._try_declaration_peek():
                decls = self._try_declaration()
                init = decls[0] if len(decls) == 1 else decls
            else:
                init = self.parse_expr_statement()
        self.expect_sym(";")
        cond = None
        if not self.at_sym(";"):
            cond = self.parse_expr()
        self.expect_sym(";")
        step = None
        if not self.at_sym(")"):
            step = self.parse_expr_statement()
        self.expect_sym(")")
        return ir.For(init, cond, step, self.parse_body())

    def _try_declaration_peek(self) -> bool:
        save = self.pos
        try:
            result = self._try_declaration()
        except ConversionError:
            result = None
        self.pos = save
        return result is not None

    def parse_expr_statement(self):
        expr = self.parse_expr()
        if self.at_sym("=", "+=", "-=", "*=", "/=", "%="):
            op = self.advance().value
            value = self.parse_expr()
            if op == "=" and isinstance(expr, ir.Name) and self.lang in (
                    "perl", "r", "php"):
                return ir.VarDecl(expr.id, value, None)
            return ir.Assign(expr, value, op)
        converted = self._call_to_print(expr)
        if converted is not None:
            return converted
        return ir.ExprStmt(expr)

    def _call_to_print(self, expr):
        if not isinstance(expr, ir.Call):
            return None
        func = expr.func
        # member-chain prints: console.log, System.out.println,
        # Console.WriteLine, fmt.Println / fmt.Printf
        chain = []
        node = func
        while isinstance(node, ir.Member):
            chain.append(node.attr)
            node = node.obj
        if isinstance(node, ir.Name):
            chain.append(node.id)
            chain.reverse()
            dotted = ".".join(chain)
            if dotted in ("console.log", "System.out.println",
                          "System.out.print", "Console.WriteLine",
                          "Console.Write", "fmt.Println", "fmt.Print"):
                return ir.Print(self._strip_trailing_newline(list(expr.args)))
            if dotted == "fmt.Printf" and expr.args \
                    and isinstance(expr.args[0], ir.Literal):
                return ir.Print(self._expand_printf(
                    str(expr.args[0].value), expr.args[1:]))
        if isinstance(func, ir.Name):
            name = func.id
            if name in ("printf", "puts", "print", "println", "cat"):
                if name == "printf" and expr.args \
                        and isinstance(expr.args[0], ir.Literal) \
                        and isinstance(expr.args[0].value, str):
                    return ir.Print(self._expand_printf(
                        expr.args[0].value, expr.args[1:]))
                if name in ("println", "print") and expr.args \
                        and isinstance(expr.args[0], ir.Literal) \
                        and isinstance(expr.args[0].value, str) \
                        and "{" in expr.args[0].value:
                    # Rust println!("{}", x) / println!("x={}", x)
                    fmt = self._format_macro(list(expr.args))
                    pieces = []
                    node = fmt
                    while isinstance(node, ir.BinOp) and node.op == "+":
                        pieces.append(node.right)
                        node = node.left
                    pieces.append(node)
                    pieces.reverse()
                    return ir.Print(self._strip_trailing_newline(pieces))
                return ir.Print(self._strip_trailing_newline(list(expr.args)))
        return None

    def _expand_printf(self, fmt: str, args: list) -> list:
        parts = re.split(r"(%[-+ 0-9.*]*[diouxXeEfFgGcs%])", fmt)
        out, ai = [], 0
        for part in parts:
            if not part:
                continue
            if part.startswith("%") and part != "%%":
                if ai < len(args):
                    out.append(args[ai]); ai += 1
                else:
                    self.warnings.append("printf format has more placeholders than arguments")
            else:
                text = part.replace("%%", "%")
                if text.endswith("\n"):
                    text = text[:-1]
                if text:
                    out.append(ir.Literal(text))
        out.extend(args[ai:])
        return out

    # ------------------------------------------------------------ expressions
    def parse_expr(self):
        return self.parse_ternary()

    def parse_ternary(self):
        expr = self.parse_binary(0)
        if self.lang in ("go", "rust"):
            return expr
        if self.at_sym("?"):
            self.advance()
            then = self.parse_expr()
            self.expect_sym(":")
            otherwise = self.parse_ternary()
            return ir.Ternary(expr, then, otherwise)
        return expr

    _LEVELS = [
        ("||",), ("&&",), ("|",), ("^",), ("&",),
        ("==", "!=", "===", "!=="), ("<", "<=", ">", ">="),
        ("<<", ">>"), ("+", "-"), ("*", "/", "%"), ("**",),
    ]

    def parse_binary(self, level):
        if level >= len(self._LEVELS):
            return self.parse_unary()
        left = self.parse_binary(level + 1)
        while self.cur.kind == "sym" and (
                (self.cur.value in self._LEVELS[level]
                 and not (getattr(self, "_no_shift", False)
                          and self.cur.value in ("<<", ">>")))
                or (self.lang in ("php", "perl") and level == 8
                    and self.cur.value == ".")):
            op = self.advance().value
            op = {"===": "==", "!==": "!=", ".": "+"}.get(op, op)
            right = self.parse_binary(level + 1)
            left = ir.BinOp(op, left, right)
        return left

    def parse_unary(self):
        if self.at_sym("-", "+", "!", "~"):
            op = self.advance().value
            return ir.UnaryOp(op, self.parse_unary())
        if self.at_sym("++", "--"):
            op = self.advance().value
            return ir.UnaryOp(op + "pre", self.parse_unary())
        if self.at_sym("&", "*") and self.lang in (
                "c", "cpp", "go", "rust", "csharp"):
            # address-of / dereference: dropped in the teaching subset
            self.advance()
            if self.at_ident("mut"):
                self.advance()
            self.warnings.append("address/dereference operator dropped")
            return self.parse_unary()
        if self.lang in ("c", "cpp", "java", "csharp", "php") \
                and self.at_sym("("):
            save = self.pos
            self.advance()
            hint, j = self._type_at(self.pos)
            if j > self.pos and self.toks[j].value == ")":
                self.pos = j + 1
                self.warnings.append("cast dropped during conversion")
                return self.parse_unary()
            self.pos = save
        return self.parse_postfix()

    def parse_postfix(self):
        expr = self.parse_primary()
        while True:
            if self.at_sym("++", "--"):
                op = self.advance().value
                expr = ir.UnaryOp(op + "post", expr)
            elif self.at_sym("!") and isinstance(expr, ir.Name) \
                    and self.peek().value in ("(", "["):
                # Rust macros: println!(...), vec![...], format!(...)
                macro = expr.id
                self.advance()
                open_sym = self.advance().value
                close = ")" if open_sym == "(" else "]"
                args = []
                if not self.at_sym(close):
                    while True:
                        args.append(self.parse_expr())
                        if self.at_sym(","):
                            self.advance()
                            if self.at_sym(close):
                                break
                            continue
                        break
                self.expect_sym(close)
                if macro == "vec":
                    expr = ir.ListLit(args)
                elif macro in ("println", "print", "eprintln"):
                    expr = ir.Call(ir.Name("println"), args)
                elif macro == "format":
                    expr = self._format_macro(args)
                else:
                    self.warnings.append(f"macro {macro}! treated as a call")
                    expr = ir.Call(ir.Name(macro), args)
            elif self.at_sym("("):
                self.advance()
                args = []
                if not self.at_sym(")"):
                    while True:
                        if self.cur.kind == "ident" and self.peek().value == "=" \
                                and self.lang in ("r", "julia"):
                            self.advance(); self.advance()
                            self.warnings.append("named argument name dropped")
                        args.append(self.parse_expr())
                        if self.at_sym(","):
                            self.advance(); continue
                        break
                self.expect_sym(")")
                expr = self._normalize_call(expr, args)
            elif self.at_sym("["):
                self.advance()
                index = self.parse_expr()
                self.expect_sym("]")
                expr = ir.Index(expr, index)
            elif self.at_sym("->", "::") or (
                    self.at_sym(".") and self.lang not in ("php", "perl")):
                self.advance()
                attr = self.advance().value
                if attr in ("length", "Length", "Count", "size", "count") \
                        and not self.at_sym("("):
                    expr = ir.Call(ir.Name("len"), [expr])
                else:
                    expr = ir.Member(expr, attr)
            elif self.at_sym("?") and self.lang == "rust":
                self.advance()
                self.warnings.append("Rust '?' operator dropped")
            else:
                break
        return expr

    def _format_macro(self, args):
        if args and isinstance(args[0], ir.Literal) \
                and isinstance(args[0].value, str):
            fmt = args[0].value
            parts = re.split(r"(\{[^}]*\})", fmt)
            out, ai = [], 1
            for part in parts:
                if part.startswith("{") and part.endswith("}"):
                    if ai < len(args):
                        out.append(args[ai]); ai += 1
                elif part:
                    out.append(ir.Literal(part.replace("{{", "{")
                                          .replace("}}", "}")))
            expr = None
            for piece in out:
                expr = piece if expr is None else ir.BinOp("+", expr, piece)
            return expr if expr is not None else ir.Literal("")
        return ir.Call(ir.Name("format"), args)

    def _normalize_call(self, func, args):
        if isinstance(func, ir.Member):
            if func.attr in ("len", "size", "length", "Length", "count",
                             "Count", "isEmpty") and not args:
                return ir.Call(ir.Name("len"), [func.obj])
            if func.attr in ("to_string", "toString", "ToString") and not args:
                return func.obj
            if func.attr == "from" and isinstance(func.obj, ir.Name) \
                    and func.obj.id in ("String", "string") and args:
                return args[0]
        if isinstance(func, ir.Name):
            if func.id in ("count", "sizeof") and args:
                return ir.Call(ir.Name("len"), args[:1])
            if func.id == "array" and self.lang == "php":
                return ir.ListLit(args)
            if func.id in ("listOf", "arrayOf", "mutableListOf", "List",
                           "Seq", "Vector", "setOf", "c"):
                return ir.ListLit(args)
            if func.id in ("paste", "paste0", "sprintf") and args:
                if func.id == "sprintf" and isinstance(args[0], ir.Literal):
                    pieces = self._expand_printf(str(args[0].value), args[1:])
                    expr = None
                    for piece in pieces:
                        expr = piece if expr is None else ir.BinOp("+", expr, piece)
                    return expr if expr is not None else ir.Literal("")
                expr = args[0]
                for arg in args[1:]:
                    expr = ir.BinOp("+", expr, arg)
                return expr
            if func.id == "scalar" and args:
                return ir.Call(ir.Name("len"), args[:1])
        return ir.Call(func, args)

    def _parse_new(self):
        # new int[]{1,2} / new int[3] / new String("x") / new Foo(...)
        hint = self.parse_type()
        if self.at_sym("{"):
            return self.parse_primary()
        if self.at_sym("["):
            self.advance()
            size = None
            if not self.at_sym("]"):
                size = self.parse_expr()
            self.expect_sym("]")
            if self.at_sym("{"):
                return self.parse_primary()
            if isinstance(size, ir.Literal) and isinstance(size.value, int):
                return ir.ListLit([ir.Literal(0)
                                   for _ in range(size.value)])
            return ir.ListLit([])
        if self.at_sym("("):
            self.advance()
            args = []
            if not self.at_sym(")"):
                while True:
                    args.append(self.parse_expr())
                    if self.at_sym(","):
                        self.advance(); continue
                    break
            self.expect_sym(")")
            if hint == "str" and args:
                return args[0]
            self.warnings.append("object construction approximated as a call")
            return ir.Call(ir.Name("new"), args)
        return ir.Literal(None)

    def parse_primary(self):
        t = self.cur
        if t.kind == "num":
            self.advance()
            if t.value.lower().startswith("0x"):
                return ir.Literal(int(t.value, 16))
            if any(ch in t.value for ch in ".eE"):
                return ir.Literal(float(t.value))
            return ir.Literal(int(t.value))
        if t.kind == "str":
            self.advance()
            return ir.Literal(t.value)
        if t.kind == "template":
            self.advance()
            expr = None
            for kind, chunk in t.value:
                piece = ir.Literal(chunk) if kind == "text" else \
                    CLikeParser(chunk, self.lang).parse_expr()
                if isinstance(piece, ir.Literal) and piece.value == "":
                    continue
                expr = piece if expr is None else ir.BinOp("+", expr, piece)
            return expr if expr is not None else ir.Literal("")
        if t.kind == "ident" and t.value == "if" and self.lang in (
                "kotlin", "scala", "swift", "rust"):
            self.advance()
            cond = self.parse_condition()
            if self.at_sym("{"):
                then_body = self.parse_block()
                then = then_body[-1].value if then_body and \
                    isinstance(then_body[-1], ir.Return) else \
                    (then_body[-1].expr if then_body and
                     isinstance(then_body[-1], ir.ExprStmt) else ir.Literal(None))
            else:
                then = self.parse_expr()
            if not self.at_ident("else"):
                raise ConversionError(
                    f"line {t.line}: if-expression without else is unsupported")
            self.advance()
            if self.at_sym("{"):
                else_body = self.parse_block()
                otherwise = else_body[-1].value if else_body and \
                    isinstance(else_body[-1], ir.Return) else \
                    (else_body[-1].expr if else_body and
                     isinstance(else_body[-1], ir.ExprStmt) else ir.Literal(None))
            else:
                otherwise = self.parse_expr()
            return ir.Ternary(cond, then, otherwise)
        if t.kind == "ident":
            self.advance()
            if t.value in ("true", "True"):
                return ir.Literal(True)
            if t.value in ("false", "False"):
                return ir.Literal(False)
            if t.value in ("null", "NULL", "None", "undefined", "nil",
                           "nullptr"):
                return ir.Literal(None)
            if t.value == "new":
                return self._parse_new()
            # Go composite literal []int{1, 2} is handled below; typed
            # composite T{...} / Java array creation handled in _parse_new.
            return ir.Name(self.clean_name(t.value))
        if self.at_sym("("):
            self.advance()
            expr = self.parse_expr()
            self.expect_sym(")")
            return expr
        if self.at_sym("[") and self.lang == "go" \
                and self.peek().value == "]":
            # []int{1, 2, 3}
            self.advance(); self.advance()
            self.parse_type()
            return self.parse_primary()
        if self.at_sym("[") or self.at_sym("{"):
            close = "]" if self.at_sym("[") else "}"
            self.advance()
            items = []
            if not self.at_sym(close):
                while True:
                    items.append(self.parse_expr())
                    if self.at_sym(","):
                        self.advance()
                        if self.at_sym(close):
                            break
                        continue
                    break
            self.expect_sym(close)
            return ir.ListLit(items)
        raise ConversionError(f"line {t.line}: unexpected token {t.value!r}")


def parse_clike(src: str, lang: str):
    parser = CLikeParser(src, lang)
    program = parser.parse()
    return program, parser.warnings
