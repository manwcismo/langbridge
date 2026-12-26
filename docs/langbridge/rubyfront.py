"""Ruby front end for the teaching subset -> LangBridge IR.

Line-oriented recursive descent: ``def/end``, ``if/elsif/else/end``,
``while/end``, ``for x in xs``, ``xs.each do |x| ... end``,
``(0...10).each do |i|``, ``puts``, string interpolation ``#{...}``.
"""
from __future__ import annotations

import re

from . import ir
from .clike import CLikeParser
from .ir import ConversionError


def _strip_comment(line: str):
    """Split a trailing # comment, respecting string literals."""
    quote = None
    i = 0
    while i < len(line):
        c = line[i]
        if quote:
            if c == "\\":
                i += 2
                continue
            if c == quote:
                quote = None
        elif c in "\"'":
            quote = c
        elif c == "#":
            # #{...} inside a string is interpolation, handled above;
            # here we are outside any string.
            return line[:i].rstrip(), line[i + 1:].strip()
        i += 1
    return line.rstrip(), None


class RubyParser:
    def __init__(self, src: str):
        self.warnings: list[str] = []
        self.lines: list[tuple[int, str]] = []
        for lineno, raw in enumerate(src.splitlines(), 1):
            code, comment = _strip_comment(raw.strip())
            if comment is not None and not code:
                self.lines.append((lineno, f"# {comment}"))
            elif code:
                if comment:
                    self.lines.append((lineno, f"# {comment}"))
                self.lines.append((lineno, code.rstrip(";")))
        self.pos = 0

    # ------------------------------------------------------------- helpers
    def peek(self):
        return self.lines[self.pos][1] if self.pos < len(self.lines) else None

    def advance(self):
        line = self.lines[self.pos]
        self.pos += 1
        return line

    def parse(self) -> ir.Program:
        body = self.parse_body(stop=())
        return ir.Program(body)

    def parse_body(self, stop) -> list:
        out = []
        while self.pos < len(self.lines):
            text = self.peek()
            head = text.split(None, 1)[0] if text else ""
            if head in stop or text in stop:
                break
            out.extend(self.parse_statement())
        return out

    def expect_end(self, what="block"):
        if self.peek() == "end":
            self.advance()
        else:
            raise ConversionError(f"expected 'end' to close {what}, "
                                  f"got {self.peek()!r}")

    # ---------------------------------------------------------- statements
    def parse_statement(self) -> list:
        lineno, text = self.advance()
        if text.startswith("#"):
            return [ir.Comment(text[1:].strip())]
        if text in ("end", "else") or text.startswith("elsif"):
            raise ConversionError(f"line {lineno}: unexpected {text!r}")

        m = re.match(r"def\s+(\w+[!?]?)\s*(?:\((.*)\))?$", text)
        if m:
            params = []
            if m.group(2):
                for part in m.group(2).split(","):
                    part = part.strip()
                    if not part:
                        continue
                    if "=" in part:
                        name, default = part.split("=", 1)
                        params.append((name.strip(), None,
                                       self.expr(default.strip())))
                    else:
                        params.append((part, None, None))
            body = self.parse_body(stop=("end",))
            self.expect_end("def")
            return [ir.Function(m.group(1).rstrip("!?"), params, body, None)]

        m = re.match(r"if\s+(.+)$", text)
        if m:
            return [self._parse_if(self.expr(m.group(1)))]
        m = re.match(r"unless\s+(.+)$", text)
        if m:
            cond = ir.UnaryOp("!", self.expr(m.group(1)))
            return [self._parse_if(cond)]
        m = re.match(r"while\s+(.+)$", text)
        if m:
            body = self.parse_body(stop=("end",))
            self.expect_end("while")
            return [ir.While(self.expr(m.group(1)), body)]
        m = re.match(r"until\s+(.+)$", text)
        if m:
            body = self.parse_body(stop=("end",))
            self.expect_end("until")
            return [ir.While(ir.UnaryOp("!", self.expr(m.group(1))), body)]
        m = re.match(r"for\s+(\w+)\s+in\s+(.+)$", text)
        if m:
            body = self.parse_body(stop=("end",))
            self.expect_end("for")
            return [self._loop(m.group(1), m.group(2), body)]
        m = re.match(r"(.+)\.each\s+do\s*\|(\w+)\|$", text)
        if m:
            body = self.parse_body(stop=("end",))
            self.expect_end("each block")
            return [self._loop(m.group(2), m.group(1), body)]
        m = re.match(r"(\d+)\.times\s+do(?:\s*\|(\w+)\|)?$", text)
        if m:
            body = self.parse_body(stop=("end",))
            self.expect_end("times block")
            var = m.group(2) or "_i"
            return [ir.ForRange(var, ir.Literal(0),
                                ir.Literal(int(m.group(1))), None, body)]
        if text == "begin" or text.startswith(("class ", "module ")):
            raise ConversionError(
                f"line {lineno}: '{text.split()[0]}' is not in the supported subset")
        if text == "break":
            return [ir.Break()]
        if text == "next":
            return [ir.Continue()]
        m = re.match(r"return(?:\s+(.+))?$", text)
        if m:
            return [ir.Return(self.expr(m.group(1)) if m.group(1) else None)]
        m = re.match(r"(?:puts|print|p)\s*(.*)$", text)
        if m and (text.startswith("puts") or text.startswith("print ")
                  or text == "print" or text.startswith("p ")):
            rest = m.group(1).strip()
            if rest.startswith("(") and rest.endswith(")"):
                rest = rest[1:-1]
            args = [self.expr(a) for a in self._split_args(rest)] if rest else []
            return [ir.Print(args)]
        # modifier if/unless/while:  stmt if cond
        m = re.match(r"(.+?)\s+(if|unless|while)\s+(.+)$", text)
        if m and not text.startswith(("if ", "while ")):
            inner = self._simple_statement(m.group(1), lineno)
            cond = self.expr(m.group(3))
            if m.group(2) == "unless":
                cond = ir.UnaryOp("!", cond)
            if m.group(2) == "while":
                return [ir.While(cond, inner)]
            return [ir.If(cond, inner, [])]
        return self._simple_statement(text, lineno)

    def _parse_if(self, cond) -> ir.If:
        body = self.parse_body(stop=("end", "else", "elsif"))
        orelse = []
        nxt = self.peek()
        if nxt is not None and nxt.startswith("elsif"):
            _ln, text = self.advance()
            orelse = [self._parse_if(self.expr(text[len("elsif"):].strip()))]
            return ir.If(cond, body, orelse)
        if nxt == "else":
            self.advance()
            orelse = self.parse_body(stop=("end",))
        self.expect_end("if")
        return ir.If(cond, body, orelse)

    def _loop(self, var, iterable_text, body):
        m = re.match(r"\(?\s*(.+?)\s*(\.\.\.?)\s*(.+?)\s*\)?$", iterable_text)
        if m and ".." in iterable_text:
            start = self.expr(m.group(1))
            stop = self.expr(m.group(3))
            if m.group(2) == "..":
                stop = ir.BinOp("+", stop, ir.Literal(1))
            return ir.ForRange(var, start, stop, None, body)
        return ir.ForEach(var, self.expr(iterable_text), body)

    def _simple_statement(self, text, lineno) -> list:
        m = re.match(r"^([@$]?\w+)\s*(\+=|-=|\*=|/=|%=|=)\s*(.+)$", text)
        if m and not text.startswith(("==",)):
            name = m.group(1).lstrip("@$")
            value = self.expr(m.group(3))
            if m.group(2) == "=":
                return [ir.VarDecl(name, value, None)]
            return [ir.Assign(ir.Name(name), value, m.group(2))]
        m = re.match(r"^(.+?)\[([^\]]+)\]\s*(\+=|-=|\*=|/=|%=|=)\s*(.+)$", text)
        if m:
            target = ir.Index(self.expr(m.group(1)), self.expr(m.group(2)))
            return [ir.Assign(target, self.expr(m.group(4)), m.group(3))]
        expr = self.expr(text)
        return [ir.ExprStmt(expr)]

    @staticmethod
    def _split_args(text: str) -> list:
        parts, depth, quote, buf = [], 0, None, []
        for c in text:
            if quote:
                buf.append(c)
                if c == quote:
                    quote = None
                continue
            if c in "\"'":
                quote = c
            elif c in "([{":
                depth += 1
            elif c in ")]}":
                depth -= 1
            elif c == "," and depth == 0:
                parts.append("".join(buf).strip())
                buf = []
                continue
            buf.append(c)
        if buf:
            parts.append("".join(buf).strip())
        return [p for p in parts if p]

    # ---------------------------------------------------------- expressions
    def expr(self, text: str):
        text = text.strip()
        if not text:
            return ir.Literal(None)
        # string interpolation "#{expr}" -> concatenation
        m = re.fullmatch(r'"(.*)"', text, re.S)
        if m and "#{" in m.group(1):
            pieces, last = [], 0
            for match in re.finditer(r"#\{([^{}]+)\}", m.group(1)):
                if match.start() > last:
                    pieces.append(ir.Literal(m.group(1)[last:match.start()]))
                pieces.append(self.expr(match.group(1)))
                last = match.end()
            if last < len(m.group(1)):
                pieces.append(ir.Literal(m.group(1)[last:]))
            expr = None
            for piece in pieces:
                expr = piece if expr is None else ir.BinOp("+", expr, piece)
            return expr if expr is not None else ir.Literal("")
        # range literal as a value: (1..5) -> list approximation warning
        m = re.fullmatch(r"\(?\s*(\d+)\s*(\.\.\.?)\s*(\d+)\s*\)?", text)
        if m:
            self.warnings.append("Ruby range literal approximated as a list")
            stop = int(m.group(3)) + (1 if m.group(2) == ".." else 0)
            return ir.ListLit([ir.Literal(i)
                               for i in range(int(m.group(1)), stop)])
        # translate Ruby operators to the brace-parser dialect
        translated = self._translate(text)
        parser = CLikeParser(translated, "javascript")
        expr = parser.parse_expr()
        self.warnings.extend(parser.warnings)
        return self._normalize(expr)

    @staticmethod
    def _translate(text: str) -> str:
        # protect string literals while rewriting operators/keywords
        strings = []

        def stash(match):
            strings.append(match.group(0))
            return f"\x00{len(strings) - 1}\x00"

        text = re.sub(r'"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'', stash, text)
        text = re.sub(r"\bnil\b", "null", text)
        text = re.sub(r"\band\b", "&&", text)
        text = re.sub(r"\bor\b", "||", text)
        text = re.sub(r"\bnot\b", "!", text)
        text = re.sub(r"@(\w+)", r"\1", text)
        text = re.sub(r"\.length\b(?!\s*\()", ".length", text)
        # symbol literals :name -> "name"
        text = re.sub(r"(?<![\w:]):([a-zA-Z_]\w*)", r'"\1"', text)
        for i, value in enumerate(strings):
            text = text.replace(f"\x00{i}\x00", value)
        return text

    def _normalize(self, expr):
        if isinstance(expr, ir.Call):
            func = self._normalize(expr.func)
            args = [self._normalize(a) for a in expr.args]
            if isinstance(func, ir.Member) and func.attr in (
                    "length", "size", "count") and not args:
                return ir.Call(ir.Name("len"), [func.obj])
            if isinstance(func, ir.Member) and func.attr == "to_s" and not args:
                return func.obj
            if isinstance(func, ir.Member) and func.attr == "to_i" and not args:
                return ir.Call(ir.Name("int"), [func.obj])
            if isinstance(func, ir.Member) and func.attr == "to_f" and not args:
                return ir.Call(ir.Name("float"), [func.obj])
            return ir.Call(func, args)
        if isinstance(expr, ir.Member):
            if expr.attr in ("length", "size", "count"):
                return ir.Call(ir.Name("len"), [self._normalize(expr.obj)])
            return ir.Member(self._normalize(expr.obj), expr.attr)
        if isinstance(expr, ir.BinOp):
            return ir.BinOp(expr.op, self._normalize(expr.left),
                            self._normalize(expr.right))
        if isinstance(expr, ir.UnaryOp):
            return ir.UnaryOp(expr.op, self._normalize(expr.operand))
        if isinstance(expr, ir.Index):
            return ir.Index(self._normalize(expr.obj),
                            self._normalize(expr.index))
        if isinstance(expr, ir.ListLit):
            return ir.ListLit([self._normalize(i) for i in expr.items])
        if isinstance(expr, ir.Ternary):
            return ir.Ternary(self._normalize(expr.cond),
                              self._normalize(expr.then),
                              self._normalize(expr.otherwise))
        return expr


def parse_ruby(src: str):
    parser = RubyParser(src)
    return parser.parse(), parser.warnings
