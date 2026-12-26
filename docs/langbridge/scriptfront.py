"""Front ends for Lua, Perl, R, Julia and Haskell (teaching subsets)."""
from __future__ import annotations

import re

from . import ir
from .clike import CLikeParser, parse_clike
from .ir import ConversionError


def _map_outside_strings(src: str, fn) -> str:
    parts = re.split(r'("(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\')', src)
    return "".join(part if i % 2 else fn(part) for i, part in enumerate(parts))


# --------------------------------------------------------------------- Perl
def parse_perl(src: str):
    warnings = []
    # sub name { my ($a, $b) = @_; ... } -> function name($a, $b) { ... }
    def sub_repl(m):
        params = m.group(2) or ""
        return f"function {m.group(1)}({params}) {{"
    src = re.sub(
        r"sub\s+(\w+)\s*\{\s*(?:my\s*\(([^)]*)\)\s*=\s*@_\s*;)?",
        sub_repl, src)
    src = re.sub(r"sub\s+(\w+)\s*\{", r"function \1() {", src)

    def transform(text):
        text = re.sub(r"^\s*use\s+[\w:]+(?:\s+[^;]*)?;", "", text, flags=re.M)
        text = re.sub(r"\bmy\s+(?=[\$@%])", "", text)
        text = re.sub(r"\bour\s+(?=[\$@%])", "", text)
        text = re.sub(r"@(\w+)", r"\1", text)          # @xs -> xs
        text = re.sub(r"%(\w+)", r"\1", text)          # %hash -> hash (approx)
        text = re.sub(r"\beq\b", "==", text)
        text = re.sub(r"\bne\b", "!=", text)
        text = re.sub(r"\blt\b", "<", text)
        text = re.sub(r"\bgt\b", ">", text)
        text = re.sub(r"\ble\b", "<=", text)
        text = re.sub(r"\bge\b", ">=", text)
        text = re.sub(r"\band\b", "&&", text)
        text = re.sub(r"\bor\b", "||", text)
        text = re.sub(r"\bnot\b", "!", text)
        text = re.sub(r"\bforeach\s+(?:my\s+)?(\$\w+)\s*\(([^)]*)\)",
                      r"foreach (\2 as \1)", text)
        text = re.sub(r"\belsif\b", "else if", text)
        text = re.sub(r"\blast\b", "break", text)
        text = re.sub(r"\bnext\b", "continue", text)
        return text

    src = _map_outside_strings(src, transform)
    # print "...\n"; / print $x, "\n"; -> echo-style via print() call
    src = re.sub(r"(?m)^(\s*)print\s+(.+?);\s*$", r"\1print(\2);", src)
    src = re.sub(r"(?m)^(\s*)say\s+(.+?);\s*$", r"\1print(\2);", src)
    program, parse_warnings = parse_clike(src, "perl")
    return program, warnings + parse_warnings


# ------------------------------------------------------------------------ R
def parse_r(src: str):
    def transform(text):
        text = re.sub(r"(\w+)\s*<-\s*function\s*\(", r"function \1(", text)
        text = re.sub(r"(\w+)\s*=\s*function\s*\(", r"function \1(", text)
        text = text.replace("<-", "=")
        text = text.replace("->", "=")  # right assignment, approximate
        text = text.replace("%/%", "//").replace("%%", "%")
        text = re.sub(r"\bTRUE\b", "true", text)
        text = re.sub(r"\bFALSE\b", "false", text)
        text = re.sub(r"\bNULL\b", "null", text)
        text = re.sub(r"\bNA\b", "null", text)
        return text

    src = _map_outside_strings(src, transform)
    program, warnings = parse_clike(src, "r")
    return program, warnings


# --------------------------------------------------------------- Lua / Julia
class EndBlockParser:
    """Shared line parser for Lua and Julia (both close blocks with end)."""

    lang = ""

    def __init__(self, src: str):
        self.warnings: list[str] = []
        self.lines: list[tuple[int, str]] = []
        for lineno, raw in enumerate(src.splitlines(), 1):
            line = raw.strip()
            if self.lang == "lua":
                line = re.sub(r"--.*$", "", line).strip()
            else:
                # Julia # comment (not inside strings; teaching subset)
                if line.startswith("#"):
                    self.lines.append((lineno, line))
                    continue
                line = re.sub(r"\s+#.*$", "", line).strip()
            if line:
                self.lines.append((lineno, line.rstrip(";")))
        self.pos = 0

    def peek(self):
        return self.lines[self.pos][1] if self.pos < len(self.lines) else None

    def advance(self):
        line = self.lines[self.pos]
        self.pos += 1
        return line

    def parse(self) -> ir.Program:
        return ir.Program(self.parse_body(stop=()))

    def parse_body(self, stop) -> list:
        out = []
        while self.pos < len(self.lines):
            text = self.peek()
            head = text.split(None, 1)[0] if text else ""
            if head in stop or text in stop:
                break
            out.extend(self.parse_statement())
        return out

    def expect_end(self, what):
        if self.peek() == "end":
            self.advance()
        else:
            raise ConversionError(f"expected 'end' to close {what}, "
                                  f"got {self.peek()!r}")

    def expr(self, text: str):
        text = text.strip()
        # Julia string interpolation "$x" / "$(expr)"
        if self.lang == "julia":
            m = re.fullmatch(r'"(.*)"', text, re.S)
            if m and "$" in m.group(1):
                pieces, last = [], 0
                for match in re.finditer(r"\$\(([^)]+)\)|\$(\w+)", m.group(1)):
                    if match.start() > last:
                        pieces.append(ir.Literal(m.group(1)[last:match.start()]))
                    pieces.append(self.expr(match.group(1) or match.group(2)))
                    last = match.end()
                if last < len(m.group(1)):
                    pieces.append(ir.Literal(m.group(1)[last:]))
                expr = None
                for piece in pieces:
                    expr = piece if expr is None else ir.BinOp("+", expr, piece)
                return expr if expr is not None else ir.Literal("")
        translated = self._translate(text)
        parser = CLikeParser(translated, "javascript")
        expr = parser.parse_expr()
        self.warnings.extend(parser.warnings)
        return self._normalize(expr)

    def _translate(self, text: str) -> str:
        strings = []

        def stash(match):
            strings.append(match.group(0))
            return f"\x00{len(strings) - 1}\x00"

        text = re.sub(r'"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'', stash, text)
        if self.lang == "lua":
            text = text.replace("~=", "!=")
            text = re.sub(r"\.\.", "+", text)      # concat
            text = re.sub(r"#(\w+)", r"len(\1)", text)
            text = re.sub(r"\bnil\b", "null", text)
            text = re.sub(r"\band\b", "&&", text)
            text = re.sub(r"\bor\b", "||", text)
            text = re.sub(r"\bnot\b", "!", text)
            text = re.sub(r"\{([^{}]*)\}", r"[\1]", text)  # table -> list
        else:  # julia
            text = re.sub(r"\bnothing\b", "null", text)
            text = re.sub(r"\btrue\b", "true", text)
            text = text.replace(".==", "==").replace(".!=", "!=")
        for i, value in enumerate(strings):
            text = text.replace(f"\x00{i}\x00", value)
        return text

    def _normalize(self, expr):
        if isinstance(expr, ir.Call):
            func = self._normalize(expr.func)
            args = [self._normalize(a) for a in expr.args]
            if isinstance(func, ir.Name) and func.id in (
                    "ipairs", "pairs", "eachindex"):
                return args[0] if args else ir.ListLit([])
            if isinstance(func, ir.Member) and func.attr in (
                    "length", "size", "count") and not args:
                return ir.Call(ir.Name("len"), [func.obj])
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
            # Lua/Julia are 1-based; keep index, warn once.
            self.warnings.append(
                f"{self.lang} indexing is 1-based; indices kept as written")
            return ir.Index(self._normalize(expr.obj),
                            self._normalize(expr.index))
        if isinstance(expr, ir.ListLit):
            return ir.ListLit([self._normalize(i) for i in expr.items])
        if isinstance(expr, ir.Ternary):
            return ir.Ternary(self._normalize(expr.cond),
                              self._normalize(expr.then),
                              self._normalize(expr.otherwise))
        return expr

    # ---------------------------------------------------------- statements
    def parse_statement(self) -> list:
        lineno, text = self.advance()
        if text.startswith("#"):
            return [ir.Comment(text[1:].strip())]
        if self.lang == "lua":
            return self._lua_statement(lineno, text)
        return self._julia_statement(lineno, text)

    def _function(self, name, params_text):
        params = []
        if params_text.strip():
            for part in params_text.split(","):
                part = part.strip()
                if not part or part == "...":
                    continue
                if "=" in part:
                    pname, default = part.split("=", 1)
                    params.append((pname.strip().split("::")[0].strip(), None,
                                   self.expr(default)))
                else:
                    params.append((part.split("::")[0].strip(), None, None))
        body = self.parse_body(stop=("end",))
        self.expect_end("function")
        return [ir.Function(name, params, body, None)]

    def _if_chain(self, cond, elseif_word):
        body = self.parse_body(stop=("end", "else", elseif_word))
        nxt = self.peek()
        if nxt is not None and nxt.startswith(elseif_word):
            _ln, text = self.advance()
            cond_text = text[len(elseif_word):].strip()
            cond_text = re.sub(r"\s+then$", "", cond_text)
            return ir.If(cond, body,
                         [self._if_chain(self.expr(cond_text), elseif_word)])
        orelse = []
        if nxt == "else":
            self.advance()
            orelse = self.parse_body(stop=("end",))
        self.expect_end("if")
        return ir.If(cond, body, orelse)

    def _simple(self, text, lineno) -> list:
        m = re.match(r"^(?:local\s+|global\s+|const\s+)?(\w+)\s*"
                     r"(\+=|-=|\*=|/=|%=|=)\s*(.+)$", text)
        if m:
            name, op, value = m.group(1), m.group(2), self.expr(m.group(3))
            if op == "=":
                return [ir.VarDecl(name, value, None)]
            return [ir.Assign(ir.Name(name), value, op)]
        m = re.match(r"^(.+?)\[([^\]]+)\]\s*(\+=|-=|\*=|/=|%=|=)\s*(.+)$", text)
        if m:
            target = ir.Index(self.expr(m.group(1)), self.expr(m.group(2)))
            return [ir.Assign(target, self.expr(m.group(4)), m.group(3))]
        m = re.match(r"^(?:print|println)\s*\((.*)\)$", text)
        if m:
            rest = m.group(1).strip()
            args = [self.expr(a) for a in self._split(rest)] if rest else []
            return [ir.Print(args)]
        if text == "break":
            return [ir.Break()]
        if text in ("continue",):
            return [ir.Continue()]
        m = re.match(r"^return(?:\s+(.+))?$", text)
        if m:
            return [ir.Return(self.expr(m.group(1)) if m.group(1) else None)]
        return [ir.ExprStmt(self.expr(text))]

    @staticmethod
    def _split(text: str) -> list:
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

    # ------------------------------------------------------------------ Lua
    def _lua_statement(self, lineno, text) -> list:
        m = re.match(r"(?:local\s+)?function\s+(\w+)\s*\(([^)]*)\)$", text)
        if m:
            return self._function(m.group(1), m.group(2))
        m = re.match(r"if\s+(.+?)\s+then$", text)
        if m:
            return [self._if_chain(self.expr(m.group(1)), "elseif")]
        m = re.match(r"while\s+(.+?)\s+do$", text)
        if m:
            body = self.parse_body(stop=("end",))
            self.expect_end("while")
            return [ir.While(self.expr(m.group(1)), body)]
        m = re.match(r"for\s+(\w+)\s*=\s*(.+?)\s*,\s*(.+?)(?:\s*,\s*(.+?))?\s+do$", text)
        if m:
            body = self.parse_body(stop=("end",))
            self.expect_end("for")
            stop = ir.BinOp("+", self.expr(m.group(3)), ir.Literal(1))
            step = self.expr(m.group(4)) if m.group(4) else None
            return [ir.ForRange(m.group(1), self.expr(m.group(2)), stop,
                                step, body)]
        m = re.match(r"for\s+(?:\w+\s*,\s*)?(\w+)\s+in\s+(.+?)\s+do$", text)
        if m:
            body = self.parse_body(stop=("end",))
            self.expect_end("for")
            return [ir.ForEach(m.group(1), self.expr(m.group(2)), body)]
        if text == "repeat":
            body = self.parse_body(stop=("until",))
            _ln, until = self.advance()
            cond = self.expr(until[len("until"):].strip())
            return body + [ir.While(ir.UnaryOp("!", cond), body)]
        return self._simple(text, lineno)

    # ---------------------------------------------------------------- Julia
    def _julia_statement(self, lineno, text) -> list:
        m = re.match(r"function\s+(\w+)\s*\(([^)]*)\)$", text)
        if m:
            return self._function(m.group(1), m.group(2))
        m = re.match(r"(\w+)\s*\(([^)]*)\)\s*=\s*(.+)$", text)
        if m and m.group(1) not in ("if", "while", "for"):
            params = [(p.strip().split("::")[0].strip(), None, None)
                      for p in m.group(2).split(",") if p.strip()]
            return [ir.Function(m.group(1), params,
                                [ir.Return(self.expr(m.group(3)))], None)]
        m = re.match(r"if\s+(.+)$", text)
        if m:
            return [self._if_chain(self.expr(m.group(1)), "elseif")]
        m = re.match(r"while\s+(.+)$", text)
        if m:
            body = self.parse_body(stop=("end",))
            self.expect_end("while")
            return [ir.While(self.expr(m.group(1)), body)]
        m = re.match(r"for\s+(\w+)\s+in\s+(.+)$", text)
        if m:
            body = self.parse_body(stop=("end",))
            self.expect_end("for")
            iterable = m.group(2).strip()
            range_m = re.fullmatch(r"(.+?)\s*:\s*(.+?)(?:\s*:\s*(.+))?", iterable)
            # 1:10 or 1:2:10 (start:step:stop in Julia)
            parts = [p.strip() for p in iterable.split(":")]
            if len(parts) == 2 and all(
                    re.fullmatch(r"[\w.\-+*/() ]+", p) for p in parts):
                stop = ir.BinOp("+", self.expr(parts[1]), ir.Literal(1))
                return [ir.ForRange(m.group(1), self.expr(parts[0]), stop,
                                    None, body)]
            if len(parts) == 3:
                stop = ir.BinOp("+", self.expr(parts[2]), ir.Literal(1))
                return [ir.ForRange(m.group(1), self.expr(parts[0]), stop,
                                    self.expr(parts[1]), body)]
            return [ir.ForEach(m.group(1), self.expr(iterable), body)]
        if text.startswith(("struct ", "module ", "macro ")):
            raise ConversionError(
                f"line {lineno}: '{text.split()[0]}' is not in the supported subset")
        return self._simple(text, lineno)


class LuaParser(EndBlockParser):
    lang = "lua"


class JuliaParser(EndBlockParser):
    lang = "julia"


def parse_lua(src: str):
    parser = LuaParser(src)
    return parser.parse(), parser.warnings


def parse_julia(src: str):
    parser = JuliaParser(src)
    return parser.parse(), parser.warnings


# ------------------------------------------------------------------ Haskell
class HaskellParser:
    """Teaching subset: equations, guards, let, if-then-else, do/main,
    print/putStrLn, lists, recursion.  No typeclasses/monads beyond IO."""

    def __init__(self, src: str):
        self.warnings: list[str] = []
        self.raw_lines = src.splitlines()

    def parse(self) -> ir.Program:
        body = []
        lines = []
        for raw in self.raw_lines:
            line = raw.rstrip()
            stripped = line.strip()
            if not stripped:
                continue
            if stripped.startswith("--"):
                body.append(ir.Comment(stripped[2:].strip()))
                continue
            if stripped.startswith(("import ", "module ", "data ",
                                    "type ", "newtype ", "class ",
                                    "instance ")):
                if stripped.startswith(("data ", "class ", "instance ")):
                    self.warnings.append(
                        f"Haskell declaration dropped: {stripped.split()[0]}")
                continue
            if "::" in stripped and "=" not in stripped.split("::")[0]:
                continue  # type signature
            lines.append(line)
        i = 0
        while i < len(lines):
            line = lines[i]
            stripped = line.strip()
            indent = len(line) - len(line.lstrip())
            # collect continuation lines (more indented, or guards)
            block = [stripped]
            i += 1
            while i < len(lines):
                nxt = lines[i]
                nindent = len(nxt) - len(nxt.lstrip())
                if nindent > indent or nxt.strip().startswith("|"):
                    block.append(nxt.strip())
                    i += 1
                else:
                    break
            body.extend(self._declaration(block))
        return ir.Program(body)

    def _declaration(self, block) -> list:
        head = block[0]
        m = re.match(r"^main\s*=\s*do\s*$", head)
        if m:
            return [ir.Function("main", [], self._do_block(block[1:]), None)]
        m = re.match(r"^main\s*=\s*(.+)$", head)
        if m:
            return [ir.Function("main", [],
                                self._do_block([m.group(1)] + block[1:]), None)]
        m = re.match(r"^(\w+)\s*=\s*(.+)$", head)
        if m and not block[1:]:
            return [ir.VarDecl(m.group(1), self.expr(m.group(2)), None)]
        m = re.match(r"^(\w+)((?:\s+\w+)+)\s*=\s*(.*)$", head)
        if m:
            params = [(p, None, None) for p in m.group(2).split()]
            rest = ([m.group(3)] if m.group(3) else []) + block[1:]
            return [ir.Function(m.group(1), params,
                                self._function_body(rest), None)]
        m = re.match(r"^(\w+)\s*=\s*do\s*$", head)
        if m:
            return [ir.Function(m.group(1), [],
                                self._do_block(block[1:]), None)]
        raise ConversionError(f"unsupported Haskell declaration: {head!r}")

    def _function_body(self, lines) -> list:
        # guards: | cond = expr
        if lines and all(line.startswith("|") for line in lines):
            node = None
            for line in reversed(lines):
                m = re.match(r"\|\s*(.+?)\s*=\s*(.+)$", line)
                if not m:
                    raise ConversionError(f"unsupported guard: {line!r}")
                cond_text = m.group(1)
                value = self.expr(m.group(2))
                if cond_text == "otherwise":
                    node = [ir.Return(value)] if node is None else node
                else:
                    orelse = node if node is not None else []
                    node = [ir.If(self.expr(cond_text),
                                  [ir.Return(value)], orelse)]
            return node or []
        text = " ".join(lines)
        # let x = e in body
        m = re.match(r"let\s+(\w+)\s*=\s*(.+?)\s+in\s+(.+)$", text)
        if m:
            return [ir.VarDecl(m.group(1), self.expr(m.group(2)), None),
                    ir.Return(self.expr(m.group(3)))]
        return [ir.Return(self.expr(text))]

    def _do_block(self, lines) -> list:
        out = []
        for line in lines:
            m = re.match(r"let\s+(\w+)\s*=\s*(.+)$", line)
            if m:
                out.append(ir.VarDecl(m.group(1), self.expr(m.group(2)), None))
                continue
            m = re.match(r"(\w+)\s*<-\s*(.+)$", line)
            if m:
                self.warnings.append("monadic bind approximated as assignment")
                out.append(ir.VarDecl(m.group(1), self.expr(m.group(2)), None))
                continue
            m = re.match(r"(?:print|putStrLn)\s+(.+)$", line)
            if m:
                arg = m.group(1).strip()
                if arg.startswith("show "):
                    arg = arg[len("show "):]
                if arg.startswith("(") and arg.endswith(")"):
                    arg = arg[1:-1]
                out.append(ir.Print([self.expr(arg)]))
                continue
            m = re.match(r"mapM_\s+print\s+\[(.+?)\.\.(.+?)\]$", line)
            if m:
                out.append(ir.ForRange(
                    "_i", self.expr(m.group(1)),
                    ir.BinOp("+", self.expr(m.group(2)), ir.Literal(1)),
                    None, [ir.Print([ir.Name("_i")])]))
                continue
            m = re.match(r"forM_\s+\[(.+?)\.\.(.+?)\]\s*\$?\s*\\(\w+)\s*->\s*(.+)$",
                         line)
            if m:
                out.append(ir.ForRange(
                    m.group(3), self.expr(m.group(1)),
                    ir.BinOp("+", self.expr(m.group(2)), ir.Literal(1)),
                    None, self._do_block([m.group(4)])))
                continue
            out.append(ir.ExprStmt(self.expr(line)))
        return out

    # ---------------------------------------------------------- expressions
    def expr(self, text: str):
        text = text.strip()
        m = re.match(r"if\s+(.+?)\s+then\s+(.+?)\s+else\s+(.+)$", text)
        if m:
            return ir.Ternary(self.expr(m.group(1)), self.expr(m.group(2)),
                              self.expr(m.group(3)))
        m = re.match(r"let\s+(\w+)\s*=\s*(.+?)\s+in\s+(.+)$", text)
        if m:
            self.warnings.append("let-expression inlined as its body")
            return self.expr(m.group(3))
        # list range [1..10]
        m = re.fullmatch(r"\[\s*(.+?)\s*\.\.\s*(.+?)\s*\]", text)
        if m:
            start, stop = self.expr(m.group(1)), self.expr(m.group(2))
            if isinstance(start, ir.Literal) and isinstance(stop, ir.Literal) \
                    and isinstance(start.value, int) \
                    and isinstance(stop.value, int):
                return ir.ListLit([ir.Literal(i) for i in
                                   range(start.value, stop.value + 1)])
            self.warnings.append("list range approximated")
            return ir.ListLit([])
        translated = self._translate(text)
        parser = CLikeParser(translated, "javascript")
        expr = parser.parse_expr()
        self.warnings.extend(parser.warnings)
        return self._normalize(expr)

    def _translate(self, text: str) -> str:
        strings = []

        def stash(match):
            strings.append(match.group(0))
            return f"\x00{len(strings) - 1}\x00"

        text = re.sub(r'"(?:\\.|[^"\\])*"', stash, text)
        text = text.replace("/=", "!=")
        text = text.replace("++", "+")          # list/string concat
        text = re.sub(r"`div`", "//", text)
        text = re.sub(r"`mod`", "%", text)
        text = re.sub(r"\bTrue\b", "true", text)
        text = re.sub(r"\bFalse\b", "false", text)
        text = re.sub(r"\bnot\s+", "!", text)
        text = re.sub(r"\$(\s*)", r"\1", text)  # $ application
        # function application: f a b / f (a) (b) -> f(a, b)
        text = self._applications(text)
        for i, value in enumerate(strings):
            text = text.replace(f"\x00{i}\x00", value)
        return text

    @staticmethod
    def _applications(text: str) -> str:
        # Repeatedly rewrite `name arg` where arg is a literal, name or
        # parenthesised expression, and name is not a keyword/operator.
        keywords = {"if", "then", "else", "let", "in", "case", "of", "do"}
        pattern = re.compile(
            r"\b([a-z_]\w*)\s+(\([^()]*\)|-?\d+(?:\.\d+)?|[a-z_]\w*|\x00\d+\x00)")
        for _ in range(20):
            changed = False

            def repl(m):
                nonlocal changed
                if m.group(1) in keywords:
                    return m.group(0)
                changed = True
                return f"{m.group(1)}({m.group(2)})"

            text = pattern.sub(repl, text)
            if not changed:
                break
        return text

    def _normalize(self, expr):
        if isinstance(expr, ir.Call):
            func = self._normalize(expr.func)
            args = [self._normalize(a) for a in expr.args]
            if isinstance(func, ir.Name) and func.id == "length" and args:
                return ir.Call(ir.Name("len"), args[:1])
            if isinstance(func, ir.Name) and func.id == "show" and args:
                return ir.Call(ir.Name("str"), args[:1])
            if isinstance(func, ir.Name) and func.id in ("head", "tail",
                                                         "last", "init"):
                self.warnings.append(
                    f"Haskell {func.id} approximated; check list handling")
            return ir.Call(func, args)
        if isinstance(expr, ir.BinOp):
            return ir.BinOp(expr.op, self._normalize(expr.left),
                            self._normalize(expr.right))
        if isinstance(expr, ir.UnaryOp):
            return ir.UnaryOp(expr.op, self._normalize(expr.operand))
        if isinstance(expr, ir.ListLit):
            return ir.ListLit([self._normalize(i) for i in expr.items])
        if isinstance(expr, ir.Ternary):
            return ir.Ternary(self._normalize(expr.cond),
                              self._normalize(expr.then),
                              self._normalize(expr.otherwise))
        if isinstance(expr, ir.Index):
            return ir.Index(self._normalize(expr.obj),
                            self._normalize(expr.index))
        if isinstance(expr, ir.Member):
            return ir.Member(self._normalize(expr.obj), expr.attr)
        return expr


def parse_haskell(src: str):
    parser = HaskellParser(src)
    return parser.parse(), parser.warnings
