"""Code generators: LangBridge IR -> Python / JavaScript / C."""
from __future__ import annotations

import json

from . import ir

PREC = {"||": 1, "&&": 2, "|": 3, "^": 4, "&": 5,
        "==": 6, "!=": 6, "<": 7, "<=": 7, ">": 7, ">=": 7,
        "<<": 8, ">>": 8, "+": 9, "-": 9, "*": 10, "/": 10, "//": 10,
        "%": 10, "**": 11}


def _is_main(fn) -> bool:
    return isinstance(fn, ir.Function) and fn.name == "main"


def _literal_number(node):
    if isinstance(node, ir.Literal) and isinstance(node.value, (int, float)) \
            and not isinstance(node.value, bool):
        return node.value
    if isinstance(node, ir.UnaryOp) and node.op == "-":
        value = _literal_number(node.operand)
        return -value if value is not None else None
    return None


def _main_body(fn) -> list:
    body = list(fn.body)
    while body and isinstance(body[-1], ir.Return):
        body.pop()
    return body


def _infer_type(expr, types: dict) -> str | None:
    if isinstance(expr, ir.Literal):
        if isinstance(expr.value, bool):
            return "bool"
        if isinstance(expr.value, int):
            return "int"
        if isinstance(expr.value, float):
            return "float"
        if isinstance(expr.value, str):
            return "str"
        return None
    if isinstance(expr, ir.Name):
        return types.get(expr.id)
    if isinstance(expr, ir.ListLit):
        return "list"
    if isinstance(expr, ir.BinOp):
        if expr.op in ("==", "!=", "<", "<=", ">", ">=", "&&", "||"):
            return "bool"
        lt, rt = _infer_type(expr.left, types), _infer_type(expr.right, types)
        if expr.op == "+" and (lt == "str" or rt == "str"):
            return "str"
        if expr.op == "/" or "float" in (lt, rt):
            return "float"
        if lt == "int" and rt == "int":
            return "int"
        return lt or rt
    if isinstance(expr, ir.Ternary):
        return _infer_type(expr.then, types) or _infer_type(expr.otherwise, types)
    if isinstance(expr, ir.Call) and isinstance(expr.func, ir.Name):
        known = {"len": "int", "int": "int", "float": "float", "str": "str"}
        return known.get(expr.func.id, types.get(expr.func.id))
    return None


class BaseGen:
    lang = ""
    indent = "    "

    def __init__(self):
        self.warnings: list[str] = []
        self.types: dict[str, str] = {}
        self.declared: set[str] = set()

    def warn(self, msg):
        if msg not in self.warnings:
            self.warnings.append(msg)

    def lines(self, stmts, depth=0) -> list[str]:
        out = []
        for stmt in stmts:
            out.extend(self.stmt(stmt, depth))
        return out

    def pad(self, depth, text=""):
        return self.indent * depth + text

    # ------------------------------------------------------------ expressions
    def expr(self, node, parent_prec=0) -> str:
        if isinstance(node, ir.Literal):
            return self.literal(node.value)
        if isinstance(node, ir.Name):
            return node.id
        if isinstance(node, ir.BinOp):
            return self.binop(node, parent_prec)
        if isinstance(node, ir.UnaryOp):
            return self.unary(node)
        if isinstance(node, ir.Call):
            return self.call(node)
        if isinstance(node, ir.Member):
            return f"{self.expr(node.obj, 12)}.{node.attr}"
        if isinstance(node, ir.Index):
            return f"{self.expr(node.obj, 12)}[{self.expr(node.index)}]"
        if isinstance(node, ir.ListLit):
            return self.list_lit(node)
        if isinstance(node, ir.Ternary):
            return self.ternary(node, parent_prec)
        raise TypeError(f"unknown expression {node!r}")

    def literal(self, value) -> str:
        if isinstance(value, bool):
            return "true" if value else "false"
        if value is None:
            return "null"
        if isinstance(value, str):
            return json.dumps(value, ensure_ascii=False)
        return repr(value)

    def op_text(self, op: str) -> str:
        return op

    def binop(self, node, parent_prec=0) -> str:
        if node.op == "**":
            return self.power(node)
        prec = PREC.get(node.op, 9)
        left = self.expr(node.left, prec)
        right = self.expr(node.right, prec + 1)
        text = f"{left} {self.op_text(node.op)} {right}"
        return f"({text})" if prec < parent_prec else text

    def power(self, node) -> str:
        return f"pow({self.expr(node.left)}, {self.expr(node.right)})"

    def unary(self, node) -> str:
        op = node.op
        if op.endswith("pre"):
            return f"{op[:2]}{self.expr(node.operand, 12)}"
        if op.endswith("post"):
            return f"{self.expr(node.operand, 12)}{op[:2]}"
        return f"{self.op_text(op)}{self.expr(node.operand, 11)}"

    def call(self, node) -> str:
        args = ", ".join(self.expr(a) for a in node.args)
        return f"{self.expr(node.func, 12)}({args})"

    def list_lit(self, node) -> str:
        return "[" + ", ".join(self.expr(i) for i in node.items) + "]"

    def ternary(self, node, parent_prec=0) -> str:
        text = (f"{self.expr(node.cond, 1)} ? {self.expr(node.then)} "
                f": {self.expr(node.otherwise)}")
        return f"({text})" if parent_prec else text

    # ------------------------------------------------------------- statements
    def stmt(self, node, depth) -> list[str]:
        handler = getattr(self, "stmt_" + type(node).__name__, None)
        if handler is None:
            self.warn(f"unsupported statement {type(node).__name__} skipped")
            return []
        return handler(node, depth)

    def flatten_concat(self, args) -> list:
        """Expand "a" + x + "b" print arguments into separate pieces."""
        out = []
        for arg in args:
            if isinstance(arg, ir.BinOp) and arg.op == "+":
                pieces = self.flatten_concat([arg.left, arg.right])
                if any(isinstance(p, ir.Literal) and isinstance(p.value, str)
                       for p in pieces):
                    out.extend(pieces)
                    continue
            out.append(arg)
        return out

    def note_type(self, name, type_hint, init):
        inferred = type_hint or _infer_type(init, self.types)
        if inferred:
            self.types[name] = inferred
        return inferred


# --------------------------------------------------------------------- Python
class PythonGen(BaseGen):
    lang = "python"

    def generate(self, program: ir.Program) -> str:
        body = [s for s in program.body if not _is_main(s)]
        main = next((s for s in program.body if _is_main(s)), None)
        if main is not None:
            body = body + _main_body(main)
        out = self.lines(body)
        return "\n".join(out).rstrip() + "\n" if out else ""

    def literal(self, value):
        if isinstance(value, bool):
            return "True" if value else "False"
        if value is None:
            return "None"
        return super().literal(value)

    def op_text(self, op):
        return {"&&": "and", "||": "or", "!": "not "}.get(op, op)

    def binop(self, node, parent_prec=0):
        if node.op == "**":
            prec = PREC["**"]
            text = f"{self.expr(node.left, prec + 1)} ** {self.expr(node.right, prec)}"
            return f"({text})" if prec < parent_prec else text
        return super().binop(node, parent_prec)

    def unary(self, node):
        if node.op.endswith(("pre", "post")):
            self.warn("++/-- has no Python equivalent; emitted as += 1 / -= 1 "
                      "only in statement position")
            sign = "+=" if node.op.startswith("++") else "-="
            return f"{self.expr(node.operand)} {sign} 1"
        if node.op == "!":
            return f"not {self.expr(node.operand, 3)}"
        return super().unary(node)

    def ternary(self, node, parent_prec=0):
        text = (f"{self.expr(node.then, 1)} if {self.expr(node.cond, 1)} "
                f"else {self.expr(node.otherwise, 1)}")
        return f"({text})" if parent_prec else text

    def call(self, node):
        if isinstance(node.func, ir.Name):
            name = node.func.id
            if name in ("printf", "puts", "console"):
                return "print(" + ", ".join(self.expr(a) for a in node.args) + ")"
            if name == "strlen":
                return f"len({self.expr(node.args[0])})" if node.args else "len()"
            if name in ("malloc", "free", "scanf"):
                self.warn(f"C library call {name}() has no direct Python equivalent")
        if isinstance(node.func, ir.Member) and node.func.attr == "log":
            return "print(" + ", ".join(self.expr(a) for a in node.args) + ")"
        return super().call(node)

    def _block(self, stmts, depth):
        lines = self.lines(stmts, depth)
        return lines if lines else [self.pad(depth, "pass")]

    def stmt_Comment(self, node, depth):
        return [self.pad(depth, f"# {node.text}".rstrip())]

    def stmt_VarDecl(self, node, depth):
        self.note_type(node.name, node.type_hint, node.init)
        if node.init is None:
            default = {"int": "0", "float": "0.0", "str": '""',
                       "bool": "False", "list": "[]"}.get(node.type_hint, "None")
            return [self.pad(depth, f"{node.name} = {default}")]
        return [self.pad(depth, f"{node.name} = {self.expr(node.init)}")]

    def stmt_Assign(self, node, depth):
        return [self.pad(depth, f"{self.expr(node.target)} {node.op} "
                                f"{self.expr(node.value)}")]

    def stmt_ExprStmt(self, node, depth):
        return [self.pad(depth, self.expr(node.expr))]

    def stmt_Print(self, node, depth):
        expanded = self.flatten_concat(node.args)
        glued = len(expanded) != len(node.args)
        node = ir.Print(expanded)
        if len(node.args) > 1 and (glued or any(
                isinstance(a, ir.Literal) and isinstance(a.value, str)
                and a.value.endswith(("=", ":")) for a in node.args)):
            parts = []
            for arg in node.args:
                if isinstance(arg, ir.Literal) and isinstance(arg.value, str):
                    parts.append(arg.value.replace("\\", "\\\\")
                                 .replace('"', '\\"').replace("{", "{{")
                                 .replace("}", "}}").replace("\n", "\\n"))
                else:
                    parts.append("{" + self.expr(arg) + "}")
            return [self.pad(depth, 'print(f"' + "".join(parts) + '")')]
        args = ", ".join(self.expr(a) for a in node.args)
        return [self.pad(depth, f"print({args})")]

    def stmt_If(self, node, depth):
        out = [self.pad(depth, f"if {self.expr(node.cond)}:")]
        out += self._block(node.body, depth + 1)
        if node.orelse:
            if len(node.orelse) == 1 and isinstance(node.orelse[0], ir.If):
                inner = self.stmt_If(node.orelse[0], depth)
                inner[0] = self.pad(depth, "el" + inner[0].strip())
                out += inner
            else:
                out.append(self.pad(depth, "else:"))
                out += self._block(node.orelse, depth + 1)
        return out

    def stmt_While(self, node, depth):
        return [self.pad(depth, f"while {self.expr(node.cond)}:")] + \
            self._block(node.body, depth + 1)

    def stmt_ForRange(self, node, depth):
        start = node.start
        if isinstance(start, ir.Literal) and start.value == 0 and node.step is None:
            rng = f"range({self.expr(node.stop)})"
        elif node.step is None:
            rng = f"range({self.expr(start)}, {self.expr(node.stop)})"
        else:
            rng = (f"range({self.expr(start)}, {self.expr(node.stop)}, "
                   f"{self.expr(node.step)})")
        return [self.pad(depth, f"for {node.var} in {rng}:")] + \
            self._block(node.body, depth + 1)

    def stmt_ForEach(self, node, depth):
        return [self.pad(depth, f"for {node.var} in {self.expr(node.iterable)}:")] + \
            self._block(node.body, depth + 1)

    def stmt_For(self, node, depth):
        detected = self._detect_range(node)
        if detected is not None:
            return self.stmt_ForRange(detected, depth)
        out = []
        if node.init is not None:
            out += self.stmt(node.init, depth) if not isinstance(node.init, list) \
                else self.lines(node.init, depth)
        cond = self.expr(node.cond) if node.cond is not None else "True"
        out.append(self.pad(depth, f"while {cond}:"))
        body = self.lines(node.body, depth + 1)
        if node.step is not None:
            body += self.stmt(node.step, depth + 1)
        out += body if body else [self.pad(depth + 1, "pass")]
        return out

    def _detect_range(self, node: ir.For):
        var = start = None
        if isinstance(node.init, ir.VarDecl):
            var, start = node.init.name, node.init.init
        elif isinstance(node.init, ir.Assign) and isinstance(node.init.target, ir.Name):
            var, start = node.init.target.id, node.init.value
        if var is None or start is None or not isinstance(node.cond, ir.BinOp):
            return None
        cond = node.cond
        if not (isinstance(cond.left, ir.Name) and cond.left.id == var):
            return None
        step_val = None
        step = node.step
        if isinstance(step, ir.ExprStmt) and isinstance(step.expr, ir.UnaryOp) \
                and isinstance(step.expr.operand, ir.Name) \
                and step.expr.operand.id == var:
            step_val = 1 if step.expr.op.startswith("++") else -1
        elif isinstance(step, ir.Assign) and isinstance(step.target, ir.Name) \
                and step.target.id == var and isinstance(step.value, ir.Literal):
            if step.op == "+=":
                step_val = step.value.value
            elif step.op == "-=":
                step_val = -step.value.value
        if step_val is None:
            return None
        stop = cond.right
        if cond.op == "<" and step_val > 0:
            pass
        elif cond.op == "<=" and step_val > 0 and isinstance(stop, ir.Literal) \
                and isinstance(stop.value, int):
            stop = ir.Literal(stop.value + 1)
        elif cond.op == ">" and step_val < 0:
            pass
        elif cond.op == ">=" and step_val < 0 and isinstance(stop, ir.Literal) \
                and isinstance(stop.value, int):
            stop = ir.Literal(stop.value - 1)
        else:
            return None
        step_expr = None if step_val == 1 else ir.Literal(step_val)
        return ir.ForRange(var, start, stop, step_expr, node.body)

    def stmt_Function(self, node, depth):
        params = []
        for name, _hint, default in node.params:
            params.append(name if default is None
                          else f"{name}={self.expr(default)}")
        out = [self.pad(depth, f"def {node.name}({', '.join(params)}):")]
        out += self._block(node.body, depth + 1)
        return out

    def stmt_Return(self, node, depth):
        if node.value is None:
            return [self.pad(depth, "return")]
        return [self.pad(depth, f"return {self.expr(node.value)}")]

    def stmt_Break(self, node, depth):
        return [self.pad(depth, "break")]

    def stmt_Continue(self, node, depth):
        return [self.pad(depth, "continue")]


# ----------------------------------------------------------------- JavaScript
class JavaScriptGen(BaseGen):
    lang = "javascript"

    def generate(self, program: ir.Program) -> str:
        body = [s for s in program.body if not _is_main(s)]
        main = next((s for s in program.body if _is_main(s)), None)
        if main is not None:
            body = body + _main_body(main)
        out = self.lines(body)
        return "\n".join(out).rstrip() + "\n" if out else ""

    def binop(self, node, parent_prec=0):
        if node.op == "//":
            return f"Math.floor({self.expr(node.left, 10)} / {self.expr(node.right, 11)})"
        return super().binop(node, parent_prec)

    def power(self, node):
        return f"Math.pow({self.expr(node.left)}, {self.expr(node.right)})"

    def call(self, node):
        if isinstance(node.func, ir.Name):
            name = node.func.id
            if name == "print":
                return "console.log(" + ", ".join(self.expr(a) for a in node.args) + ")"
            if name == "len" and node.args:
                return f"{self.expr(node.args[0], 12)}.length"
            if name == "str":
                return f"String({self.expr(node.args[0])})" if node.args else '""'
            if name == "int":
                return f"parseInt({self.expr(node.args[0])}, 10)" if node.args else "0"
            if name == "float":
                return f"parseFloat({self.expr(node.args[0])})" if node.args else "0"
            if name == "abs":
                return f"Math.abs({self.expr(node.args[0])})" if node.args else "0"
            if name in ("min", "max"):
                return f"Math.{name}(" + ", ".join(self.expr(a) for a in node.args) + ")"
            if name == "range":
                self.warn("range() outside a for loop has no direct JavaScript equivalent")
        return super().call(node)

    def _block(self, stmts, depth):
        return ["{"] + self.lines(stmts, depth + 1) + [self.pad(depth, "}")]

    def stmt_Comment(self, node, depth):
        return [self.pad(depth, f"// {node.text}".rstrip())]

    def stmt_VarDecl(self, node, depth):
        self.note_type(node.name, node.type_hint, node.init)
        if node.name in self.declared:
            if node.init is None:
                return []
            return [self.pad(depth, f"{node.name} = {self.expr(node.init)};")]
        self.declared.add(node.name)
        if node.init is None:
            return [self.pad(depth, f"let {node.name};")]
        return [self.pad(depth, f"let {node.name} = {self.expr(node.init)};")]

    def stmt_Assign(self, node, depth):
        return [self.pad(depth, f"{self.expr(node.target)} {node.op} "
                                f"{self.expr(node.value)};")]

    def stmt_ExprStmt(self, node, depth):
        return [self.pad(depth, f"{self.expr(node.expr)};")]

    def stmt_Print(self, node, depth):
        expanded = self.flatten_concat(node.args)
        glued = len(expanded) != len(node.args)
        node = ir.Print(expanded)
        if len(node.args) > 1 and (glued or any(
                isinstance(a, ir.Literal) and isinstance(a.value, str)
                and a.value.endswith(("=", ":")) for a in node.args)):
            parts = []
            for arg in node.args:
                if isinstance(arg, ir.Literal) and isinstance(arg.value, str):
                    parts.append(arg.value.replace("\\", "\\\\")
                                 .replace("`", "\\`").replace("${", "\\${")
                                 .replace("\n", "\\n"))
                else:
                    parts.append("${" + self.expr(arg) + "}")
            return [self.pad(depth, "console.log(`" + "".join(parts) + "`);")]
        args = ", ".join(self.expr(a) for a in node.args)
        return [self.pad(depth, f"console.log({args});")]

    def stmt_If(self, node, depth):
        out = [self.pad(depth, f"if ({self.expr(node.cond)}) {{")]
        out += self.lines(node.body, depth + 1)
        if node.orelse:
            if len(node.orelse) == 1 and isinstance(node.orelse[0], ir.If):
                out.append(self.pad(depth, "} else " +
                                     self.stmt_If(node.orelse[0], 0)[0].strip()))
                out += self.lines(node.orelse[0].body, depth + 1)
                # close nested else chain
                rest = node.orelse[0].orelse
                while rest:
                    if len(rest) == 1 and isinstance(rest[0], ir.If):
                        out.append(self.pad(depth, "} else " +
                                             self.stmt_If(rest[0], 0)[0].strip()))
                        out += self.lines(rest[0].body, depth + 1)
                        rest = rest[0].orelse
                    else:
                        out.append(self.pad(depth, "} else {"))
                        out += self.lines(rest, depth + 1)
                        rest = []
                out.append(self.pad(depth, "}"))
                return out
            out.append(self.pad(depth, "} else {"))
            out += self.lines(node.orelse, depth + 1)
        out.append(self.pad(depth, "}"))
        return out

    def stmt_While(self, node, depth):
        return [self.pad(depth, f"while ({self.expr(node.cond)}) {{")] + \
            self.lines(node.body, depth + 1) + [self.pad(depth, "}")]

    def _for_header(self, init_text, cond_text, step_text):
        return f"for ({init_text}; {cond_text}; {step_text}) {{"

    def stmt_ForRange(self, node, depth):
        step = node.step
        step_val = _literal_number(step)
        if step is None or step_val == 1:
            step_text, cmp_op = f"{node.var}++", "<"
        elif step_val == -1:
            step_text, cmp_op = f"{node.var}--", ">"
        elif step_val is not None and step_val > 0:
            step_text, cmp_op = f"{node.var} += {step_val}", "<"
        elif step_val is not None:
            step_text, cmp_op = f"{node.var} -= {-step_val}", ">"
        else:
            step_text = f"{node.var} += {self.expr(step)}"
            cmp_op = "<"
            self.warn("for-range with non-literal step assumes ascending order")
        header = self._for_header(
            f"let {node.var} = {self.expr(node.start)}",
            f"{node.var} {cmp_op} {self.expr(node.stop)}", step_text)
        return [self.pad(depth, header)] + self.lines(node.body, depth + 1) + \
            [self.pad(depth, "}")]

    def stmt_ForEach(self, node, depth):
        header = f"for (const {node.var} of {self.expr(node.iterable)}) {{"
        return [self.pad(depth, header)] + self.lines(node.body, depth + 1) + \
            [self.pad(depth, "}")]

    def _inline_stmt(self, node) -> str:
        if node is None:
            return ""
        if isinstance(node, list):
            return ", ".join(self._inline_stmt(s) for s in node)
        lines = self.stmt(node, 0)
        return " ".join(line.strip().rstrip(";") for line in lines)

    def stmt_For(self, node, depth):
        header = self._for_header(
            self._inline_stmt(node.init),
            self.expr(node.cond) if node.cond is not None else "",
            self._inline_stmt(node.step))
        return [self.pad(depth, header)] + self.lines(node.body, depth + 1) + \
            [self.pad(depth, "}")]

    def stmt_Function(self, node, depth):
        saved = self.declared
        self.declared = set(self.declared) | {p[0] for p in node.params}
        params = ", ".join(
            name if default is None else f"{name} = {self.expr(default)}"
            for name, _hint, default in node.params)
        out = [self.pad(depth, f"function {node.name}({params}) {{")]
        out += self.lines(node.body, depth + 1)
        out.append(self.pad(depth, "}"))
        self.declared = saved
        return out

    def stmt_Return(self, node, depth):
        if node.value is None:
            return [self.pad(depth, "return;")]
        return [self.pad(depth, f"return {self.expr(node.value)};")]

    def stmt_Break(self, node, depth):
        return [self.pad(depth, "break;")]

    def stmt_Continue(self, node, depth):
        return [self.pad(depth, "continue;")]


# -------------------------------------------------------------------------- C
C_TYPE_TEXT = {"int": "int", "float": "double", "str": "const char *",
               "bool": "bool", "void": "void", "list": "int"}


class CGen(BaseGen):
    lang = "c"

    def __init__(self):
        super().__init__()
        self.list_info: dict[str, tuple[int, str]] = {}
        self._needs_math = False
        self._needs_string = False

    def generate(self, program: ir.Program) -> str:
        functions = [s for s in program.body if isinstance(s, ir.Function)]
        others = [s for s in program.body if not isinstance(s, ir.Function)]
        main = next((f for f in functions if f.name == "main"), None)
        helpers = [f for f in functions if f.name != "main"]
        # Hoist simple literal globals so helper functions can see them.
        globals_, main_stmts = [], []
        for stmt in others:
            if isinstance(stmt, ir.VarDecl) and \
                    (stmt.init is None or isinstance(stmt.init, ir.Literal)):
                globals_.append(stmt)
            else:
                main_stmts.append(stmt)
        if main is not None:
            main_stmts = main_stmts + main.body

        # First pass to collect types / feature flags.
        for fn in helpers:
            for name, hint, _d in fn.params:
                self.types[name] = hint or _infer_type(_d, self.types) or "int"
            self._scan(fn.body)
            ret = fn.return_type or self._infer_return(fn.body)
            if ret:
                self.types[fn.name] = ret
        self._scan(globals_ + main_stmts)

        includes = ["#include <stdio.h>"]
        if "bool" in self.types.values() or self._uses_bool(program):
            includes.append("#include <stdbool.h>")
        if self._needs_math:
            includes.append("#include <math.h>")
        if self._needs_string:
            includes.append("#include <string.h>")

        out = list(includes) + [""]
        for stmt in globals_:
            out += self.stmt(stmt, 0)
        if globals_:
            out.append("")
        for fn in helpers:
            out += self.stmt_Function(fn, 0)
            out.append("")
        out.append("int main(void) {")
        body = [s for s in main_stmts
                if not (isinstance(s, ir.Return) and
                        isinstance(s.value, ir.Literal) and s.value.value == 0)]
        out += self.lines(body, 1)
        out.append(self.pad(1, "return 0;"))
        out.append("}")
        return "\n".join(out).rstrip() + "\n"

    def _uses_bool(self, node) -> bool:
        if isinstance(node, ir.Literal):
            return isinstance(node.value, bool)
        if isinstance(node, (list, tuple)):
            return any(self._uses_bool(x) for x in node)
        if hasattr(node, "__dict__"):
            return any(self._uses_bool(v) for v in vars(node).values())
        return False

    def _scan(self, stmts):
        for stmt in stmts if isinstance(stmts, list) else [stmts]:
            self._scan_expr(stmt)
            if isinstance(stmt, ir.VarDecl):
                self.note_type(stmt.name, stmt.type_hint, stmt.init)
                if isinstance(stmt.init, ir.ListLit):
                    elem = _infer_type(stmt.init.items[0], self.types) \
                        if stmt.init.items else "int"
                    self.list_info[stmt.name] = (len(stmt.init.items),
                                                 elem or "int")
            for value in vars(stmt).values() if hasattr(stmt, "__dict__") else []:
                if isinstance(value, list):
                    self._scan([v for v in value if hasattr(v, "__dict__")])
                elif hasattr(value, "__dict__"):
                    self._scan_expr(value)

    def _scan_expr(self, node):
        if isinstance(node, ir.BinOp) and node.op == "**":
            self._needs_math = True
        if isinstance(node, ir.Call) and isinstance(node.func, ir.Name):
            if node.func.id in ("len", "strlen"):
                self._needs_string = True
            if node.func.id in ("abs", "pow", "sqrt"):
                self._needs_math = True
        for value in vars(node).values() if hasattr(node, "__dict__") else []:
            if isinstance(value, list):
                for v in value:
                    if hasattr(v, "__dict__"):
                        self._scan_expr(v)
            elif hasattr(value, "__dict__"):
                self._scan_expr(value)

    def binop(self, node, parent_prec=0):
        if node.op == "//":
            self.warn("floor division // approximated with integer division in C")
            node = ir.BinOp("/", node.left, node.right)
        if node.op == "+" and (_infer_type(node.left, self.types) == "str"
                                or _infer_type(node.right, self.types) == "str"):
            self.warn("string concatenation has no direct C equivalent; "
                      "review the generated code")
        return super().binop(node, parent_prec)

    def power(self, node):
        self._needs_math = True
        return f"pow({self.expr(node.left)}, {self.expr(node.right)})"

    def call(self, node):
        if isinstance(node.func, ir.Name):
            name = node.func.id
            if name == "print":
                return self._printf(node.args)
            if name == "len" and node.args:
                self._needs_string = True
                self.warn("len() converted to strlen(); only correct for strings")
                return f"(int)strlen({self.expr(node.args[0])})"
            if name == "str":
                self.warn("str() conversion needs manual handling in C")
                return self.expr(node.args[0]) if node.args else '""'
            if name == "int" and node.args:
                return f"(int)({self.expr(node.args[0])})"
            if name == "float" and node.args:
                return f"(double)({self.expr(node.args[0])})"
            if name in ("min", "max") and len(node.args) == 2:
                a, b = self.expr(node.args[0]), self.expr(node.args[1])
                cmp_op = "<" if name == "min" else ">"
                return f"(({a}) {cmp_op} ({b}) ? ({a}) : ({b}))"
        if isinstance(node.func, ir.Member) and node.func.attr == "log":
            return self._printf(node.args)
        return super().call(node)

    def _format_for(self, expr) -> str:
        t = _infer_type(expr, self.types)
        return {"int": "%d", "float": "%g", "str": "%s", "bool": "%d"}.get(t, "%d")

    def _printf(self, args) -> str:
        if not args:
            return 'printf("\\n")'
        fmt_parts, values = [], []
        glued = getattr(self, "_printf_glued", False) or any(
            isinstance(a, ir.Literal) and isinstance(a.value, str)
            and a.value.endswith(("=", ":")) for a in args)
        for i, arg in enumerate(args):
            if i and not glued:
                fmt_parts.append(" ")
            if isinstance(arg, ir.Literal) and isinstance(arg.value, str):
                fmt_parts.append(arg.value.replace("%", "%%"))
            elif isinstance(arg, ir.Literal) and isinstance(arg.value, bool):
                fmt_parts.append("true" if arg.value else "false")
            else:
                fmt_parts.append(self._format_for(arg))
                values.append(self.expr(arg))
        fmt = "".join(fmt_parts) + "\\n"
        if values:
            return f'printf("{fmt}", ' + ", ".join(values) + ")"
        return f'printf("{fmt}")'

    def list_lit(self, node):
        return "{" + ", ".join(self.expr(i) for i in node.items) + "}"

    def stmt_Comment(self, node, depth):
        return [self.pad(depth, f"// {node.text}".rstrip())]

    def stmt_VarDecl(self, node, depth):
        inferred = self.note_type(node.name, node.type_hint, node.init)
        if node.name in self.declared:
            if node.init is None:
                return []
            return [self.pad(depth, f"{node.name} = {self.expr(node.init)};")]
        self.declared.add(node.name)
        if inferred == "list" or isinstance(node.init, ir.ListLit):
            items = node.init.items if isinstance(node.init, ir.ListLit) else []
            elem = _infer_type(items[0], self.types) if items else "int"
            elem_text = C_TYPE_TEXT.get(elem or "int", "int")
            size = len(items)
            if node.init is None:
                return [self.pad(depth, f"{elem_text} {node.name}[1] = {{0}};")]
            return [self.pad(depth, f"{elem_text} {node.name}[{size}] = "
                                    f"{self.list_lit(node.init)};")]
        type_text = C_TYPE_TEXT.get(inferred or "int", "int")
        if inferred is None:
            self.warn(f"type of '{node.name}' guessed as int")
        if node.init is None:
            default = {"int": "0", "double": "0.0", "const char *": '""',
                       "bool": "false"}.get(type_text, "0")
            return [self.pad(depth, f"{type_text} {node.name} = {default};")]
        return [self.pad(depth, f"{type_text} {node.name} = "
                                f"{self.expr(node.init)};")]

    def stmt_Assign(self, node, depth):
        return [self.pad(depth, f"{self.expr(node.target)} {node.op} "
                                f"{self.expr(node.value)};")]

    def stmt_ExprStmt(self, node, depth):
        return [self.pad(depth, f"{self.expr(node.expr)};")]

    def stmt_Print(self, node, depth):
        expanded = self.flatten_concat(node.args)
        self._printf_glued = len(expanded) != len(node.args)
        try:
            return [self.pad(depth, self._printf(expanded) + ";")]
        finally:
            self._printf_glued = False

    def stmt_If(self, node, depth):
        out = [self.pad(depth, f"if ({self.expr(node.cond)}) {{")]
        out += self.lines(node.body, depth + 1)
        if node.orelse:
            if len(node.orelse) == 1 and isinstance(node.orelse[0], ir.If):
                out.append(self.pad(depth, "} else " +
                                     self.stmt_If(node.orelse[0], 0)[0].strip()))
                out += self.lines(node.orelse[0].body, depth + 1)
                rest = node.orelse[0].orelse
                while rest:
                    if len(rest) == 1 and isinstance(rest[0], ir.If):
                        out.append(self.pad(depth, "} else " +
                                             self.stmt_If(rest[0], 0)[0].strip()))
                        out += self.lines(rest[0].body, depth + 1)
                        rest = rest[0].orelse
                    else:
                        out.append(self.pad(depth, "} else {"))
                        out += self.lines(rest, depth + 1)
                        rest = []
                out.append(self.pad(depth, "}"))
                return out
            out.append(self.pad(depth, "} else {"))
            out += self.lines(node.orelse, depth + 1)
        out.append(self.pad(depth, "}"))
        return out

    def stmt_While(self, node, depth):
        return [self.pad(depth, f"while ({self.expr(node.cond)}) {{")] + \
            self.lines(node.body, depth + 1) + [self.pad(depth, "}")]

    def stmt_ForRange(self, node, depth):
        step = node.step
        step_val = _literal_number(step)
        if step is None or step_val == 1:
            step_text, cmp_op = f"{node.var}++", "<"
        elif step_val == -1:
            step_text, cmp_op = f"{node.var}--", ">"
        elif step_val is not None and step_val > 0:
            step_text, cmp_op = f"{node.var} += {step_val}", "<"
        elif step_val is not None:
            step_text, cmp_op = f"{node.var} -= {-step_val}", ">"
        else:
            step_text, cmp_op = f"{node.var} += {self.expr(step)}", "<"
            self.warn("for-range with non-literal step assumes ascending order")
        header = (f"for (int {node.var} = {self.expr(node.start)}; "
                  f"{node.var} {cmp_op} {self.expr(node.stop)}; {step_text}) {{")
        return [self.pad(depth, header)] + self.lines(node.body, depth + 1) + \
            [self.pad(depth, "}")]

    def stmt_ForEach(self, node, depth):
        if isinstance(node.iterable, ir.Name) \
                and node.iterable.id in self.list_info:
            length, elem = self.list_info[node.iterable.id]
            elem_text = C_TYPE_TEXT.get(elem, "int")
            header = f"for (int _i = 0; _i < {length}; _i++) {{"
            out = [self.pad(depth, header),
                   self.pad(depth + 1, f"{elem_text} {node.var} = "
                                       f"{node.iterable.id}[_i];")]
            out += self.lines(node.body, depth + 1)
            out.append(self.pad(depth, "}"))
            return out
        self.warn("for-each over a collection needs its length in C; "
                  "generated loop assumes a NUL-terminated string or fixed bound")
        header = (f"for (int _i = 0; _i < (int)strlen({self.expr(node.iterable)}); "
                  f"_i++) {{")
        self._needs_string = True
        out = [self.pad(depth, header),
               self.pad(depth + 1, f"char {node.var} = "
                                   f"{self.expr(node.iterable)}[_i];")]
        out += self.lines(node.body, depth + 1)
        out.append(self.pad(depth, "}"))
        return out

    def _inline_stmt(self, node) -> str:
        if node is None:
            return ""
        if isinstance(node, list):
            return ", ".join(self._inline_stmt(s) for s in node)
        lines = self.stmt(node, 0)
        return " ".join(line.strip().rstrip(";") for line in lines)

    def stmt_For(self, node, depth):
        header = (f"for ({self._inline_stmt(node.init)}; "
                  f"{self.expr(node.cond) if node.cond is not None else ''}; "
                  f"{self._inline_stmt(node.step)}) {{")
        return [self.pad(depth, header)] + self.lines(node.body, depth + 1) + \
            [self.pad(depth, "}")]

    def stmt_Function(self, node, depth):
        saved_declared = self.declared
        self.declared = set()
        for name, hint, _d in node.params:
            self.declared.add(name)
            if hint:
                self.types[name] = hint
        ret = node.return_type
        if ret is None:
            ret = self._infer_return(node.body) or "void"
        params = []
        for name, hint, default in node.params:
            ptype = C_TYPE_TEXT.get(hint or _infer_type(default, self.types)
                                    or "int", "int")
            if hint == "list":
                params.append(f"int {name}[]")
            else:
                params.append(f"{ptype} {name}" if not ptype.endswith("*")
                              else f"{ptype}{name}")
            if default is not None:
                self.warn(f"default value for parameter '{name}' dropped in C")
        param_text = ", ".join(params) if params else "void"
        out = [self.pad(depth, f"{C_TYPE_TEXT.get(ret, 'int')} {node.name}"
                               f"({param_text}) {{")]
        out += self.lines(node.body, depth + 1)
        out.append(self.pad(depth, "}"))
        self.declared = saved_declared
        return out

    def _infer_return(self, stmts):
        for stmt in stmts:
            if isinstance(stmt, ir.Return) and stmt.value is not None:
                return _infer_type(stmt.value, self.types)
            for attr in ("body", "orelse"):
                nested = getattr(stmt, attr, None)
                if isinstance(nested, list):
                    found = self._infer_return(nested)
                    if found:
                        return found
        return None

    def stmt_Return(self, node, depth):
        if node.value is None:
            return [self.pad(depth, "return;")]
        return [self.pad(depth, f"return {self.expr(node.value)};")]

    def stmt_Break(self, node, depth):
        return [self.pad(depth, "break;")]

    def stmt_Continue(self, node, depth):
        return [self.pad(depth, "continue;")]


GENERATORS = {"python": PythonGen, "javascript": JavaScriptGen, "c": CGen}
