"""Generators for Lua, Perl, R, Julia and Haskell."""
from __future__ import annotations

import json

from . import ir
from .generate import BaseGen, _infer_type
from .generate_more import BraceGen, RubyGen, _split_program


# ----------------------------------------------------------------------- Lua
class LuaGen(RubyGen):
    lang = "lua"

    def literal(self, value):
        if isinstance(value, bool):
            return "true" if value else "false"
        if value is None:
            return "nil"
        if isinstance(value, str):
            return json.dumps(value, ensure_ascii=False)
        return repr(value)

    def op_text(self, op):
        return {"&&": "and", "||": "or", "!": "not ", "!=": "~="}.get(op, op)

    def binop(self, node, parent_prec=0):
        if node.op == "+" and (_infer_type(node.left, self.types) == "str"
                                or _infer_type(node.right, self.types) == "str"):
            return f"{self.expr(node.left, 9)} .. {self.expr(node.right, 10)}"
        if node.op == "//":
            return f"math.floor({self.expr(node.left, 10)} / {self.expr(node.right, 11)})"
        return super().binop(node, parent_prec)

    def call(self, node):
        if isinstance(node.func, ir.Name):
            name = node.func.id
            if name == "len" and node.args:
                return f"#{self.expr(node.args[0], 12)}"
            if name == "print":
                return "print(" + ", ".join(self.expr(a) for a in node.args) + ")"
            if name == "str":
                return f"tostring({self.expr(node.args[0])})" if node.args else '""'
            if name == "int" and node.args:
                return f"math.floor({self.expr(node.args[0])})"
            if name == "abs" and node.args:
                return f"math.abs({self.expr(node.args[0])})"
            if name in ("min", "max"):
                return f"math.{name}(" + ", ".join(
                    self.expr(a) for a in node.args) + ")"
        return super().call(node)

    def list_lit(self, node):
        return "{" + ", ".join(self.expr(i) for i in node.items) + "}"

    def stmt_Comment(self, node, depth):
        return [self.pad(depth, f"-- {node.text}".rstrip())]

    def stmt_VarDecl(self, node, depth):
        self.note_type(node.name, node.type_hint, node.init)
        if node.name in self.declared:
            if node.init is None:
                return []
            return [self.pad(depth, f"{node.name} = {self.expr(node.init)}")]
        self.declared.add(node.name)
        if node.init is None:
            default = {"int": "0", "float": "0.0", "str": '""',
                       "bool": "false", "list": "{}"}.get(node.type_hint, "nil")
            return [self.pad(depth, f"local {node.name} = {default}")]
        return [self.pad(depth, f"local {node.name} = {self.expr(node.init)}")]

    def stmt_Print(self, node, depth):
        args = ", ".join(self.expr(a) for a in node.args)
        return [self.pad(depth, f"print({args})")]

    def stmt_If(self, node, depth):
        out = [self.pad(depth, f"if {self.expr(node.cond)} then")]
        out += self._block(node.body, depth + 1)
        if node.orelse:
            if len(node.orelse) == 1 and isinstance(node.orelse[0], ir.If):
                inner = self.stmt_If(node.orelse[0], depth)
                inner[0] = self.pad(depth, "else" + inner[0].strip())
                out += inner
                return out
            out.append(self.pad(depth, "else"))
            out += self._block(node.orelse, depth + 1)
        out.append(self.pad(depth, "end"))
        return out

    def stmt_While(self, node, depth):
        return [self.pad(depth, f"while {self.expr(node.cond)} do")] + \
            self._block(node.body, depth + 1) + [self.pad(depth, "end")]

    def stmt_ForRange(self, node, depth):
        # Lua numeric for is inclusive: stop-1
        stop = node.stop
        if isinstance(stop, ir.Literal) and isinstance(stop.value, int):
            stop_text = str(stop.value - 1)
        else:
            stop_text = f"({self.expr(stop)}) - 1"
        step = ""
        if node.step is not None:
            step = f", {self.expr(node.step)}"
        header = (f"for {node.var} = {self.expr(node.start)}, "
                  f"{stop_text}{step} do")
        return [self.pad(depth, header)] + \
            self._block(node.body, depth + 1) + [self.pad(depth, "end")]

    def stmt_ForEach(self, node, depth):
        header = f"for _, {node.var} in ipairs({self.expr(node.iterable)}) do"
        return [self.pad(depth, header)] + \
            self._block(node.body, depth + 1) + [self.pad(depth, "end")]

    def stmt_For(self, node, depth):
        out = []
        if node.init is not None:
            out += self.stmt(node.init, depth) \
                if not isinstance(node.init, list) \
                else self.lines(node.init, depth)
        cond = self.expr(node.cond) if node.cond is not None else "true"
        out.append(self.pad(depth, f"while {cond} do"))
        out += self.lines(node.body, depth + 1)
        if node.step is not None:
            out += self.stmt(node.step, depth + 1)
        out.append(self.pad(depth, "end"))
        return out

    def stmt_Function(self, node, depth):
        saved = self.declared
        self.declared = set(p[0] for p in node.params)
        params = ", ".join(name for name, _h, _d in node.params)
        for name, _hint, default in node.params:
            if default is not None:
                self.warn(f"default value for parameter '{name}' dropped in Lua")
        out = [self.pad(depth, f"function {node.name}({params})")]
        out += self._block(node.body, depth + 1)
        out.append(self.pad(depth, "end"))
        self.declared = saved
        return out

    def ternary(self, node, parent_prec=0):
        self.warn("ternary converted to Lua and/or idiom; "
                  "a false/nil 'then' value would fall through")
        return (f"({self.expr(node.cond)} and {self.expr(node.then)} "
                f"or {self.expr(node.otherwise)})")

    def stmt_Continue(self, node, depth):
        self.warn("Lua has no continue; emitted as goto continue (needs a label)")
        return [self.pad(depth, "goto continue")]


# ---------------------------------------------------------------------- Julia
class JuliaGen(RubyGen):
    lang = "julia"

    def literal(self, value):
        if isinstance(value, bool):
            return "true" if value else "false"
        if value is None:
            return "nothing"
        if isinstance(value, str):
            return json.dumps(value, ensure_ascii=False)
        return repr(value)

    def call(self, node):
        if isinstance(node.func, ir.Name):
            name = node.func.id
            if name == "print":
                return "println(" + ", ".join(self.expr(a) for a in node.args) + ")"
            if name == "str":
                return f"string({self.expr(node.args[0])})" if node.args else '""'
            if name == "int" and node.args:
                return f"Int({self.expr(node.args[0])})"
            if name == "float" and node.args:
                return f"Float64({self.expr(node.args[0])})"
            if name in ("min", "max"):
                return f"{name}(" + ", ".join(self.expr(a) for a in node.args) + ")"
        return super().call(node)

    def stmt_Print(self, node, depth):
        expanded = self.flatten_concat(node.args)
        glued = len(expanded) != len(node.args)
        if len(expanded) > 1 and glued:
            parts = []
            for arg in expanded:
                if isinstance(arg, ir.Literal) and isinstance(arg.value, str):
                    parts.append(arg.value.replace("\\", "\\\\")
                                 .replace('"', '\\"').replace("$", "\\$")
                                 .replace("\n", "\\n"))
                else:
                    parts.append("$(" + self.expr(arg) + ")")
            return [self.pad(depth, 'println("' + "".join(parts) + '")')]
        args = ", ".join(self.expr(a) for a in node.args)
        return [self.pad(depth, f"println({args})")]

    def stmt_Function(self, node, depth):
        saved = self.declared
        self.declared = set(p[0] for p in node.params)
        params = ", ".join(
            name if default is None else f"{name} = {self.expr(default)}"
            for name, _h, default in node.params)
        out = [self.pad(depth, f"function {node.name}({params})")]
        out += self._block(node.body, depth + 1)
        out.append(self.pad(depth, "end"))
        self.declared = saved
        return out

    def stmt_If(self, node, depth):
        out = [self.pad(depth, f"if {self.expr(node.cond)}")]
        out += self._block(node.body, depth + 1)
        if node.orelse:
            if len(node.orelse) == 1 and isinstance(node.orelse[0], ir.If):
                inner = self.stmt_If(node.orelse[0], depth)
                inner[0] = self.pad(depth, "else" + inner[0].strip())
                out += inner
                return out
            out.append(self.pad(depth, "else"))
            out += self._block(node.orelse, depth + 1)
        out.append(self.pad(depth, "end"))
        return out

    def stmt_ForRange(self, node, depth):
        step_val = node.step
        stop = node.stop
        if isinstance(stop, ir.Literal) and isinstance(stop.value, int):
            stop_text = str(stop.value - 1)
        else:
            stop_text = f"({self.expr(stop)}) - 1"
        if step_val is None:
            header = f"for {node.var} in {self.expr(node.start)}:{stop_text}"
        else:
            header = (f"for {node.var} in {self.expr(node.start)}:"
                      f"{self.expr(step_val)}:{stop_text}")
        return [self.pad(depth, header)] + \
            self._block(node.body, depth + 1) + [self.pad(depth, "end")]


# ----------------------------------------------------------------------- Perl
class PerlGen(BraceGen):
    lang = "perl"
    type_text = {"int": "int", "float": "float", "str": "string",
                 "bool": "bool", "void": "void"}
    foreach_template = "foreach my ${var} (@{iterable}) {{"

    def generate(self, program):
        helpers, globals_, main_stmts = _split_program(program)
        self.scan_types(helpers, globals_, main_stmts)
        out = ["use strict;", "use warnings;", ""]
        for stmt in globals_:
            out += self.stmt(stmt, 0)
        for fn in helpers:
            out += self.stmt_Function(fn, 0)
            out.append("")
        out += self.lines(main_stmts, 0)
        return "\n".join(out).rstrip() + "\n"

    def stmt_Comment(self, node, depth):
        return [self.pad(depth, f"# {node.text}".rstrip())]

    def var_name(self, name):
        if self.types.get(name) == "list":
            return f"@{name}"
        return f"${name}"

    def expr(self, node, parent_prec=0):
        if isinstance(node, ir.Name):
            return self.var_name(node.id)
        if isinstance(node, ir.Index):
            obj = node.obj
            if isinstance(obj, ir.Name):
                return f"${obj.id}[{self.expr(node.index)}]"
            return f"{self.expr(obj, 12)}[{self.expr(node.index)}]"
        return super().expr(node, parent_prec)

    def stmt_VarDecl(self, node, depth):
        inferred = self.note_type(node.name, node.type_hint, node.init)
        if node.name in self.declared:
            if node.init is None:
                return []
            return [self.pad(depth, f"{self.var_name(node.name)} = "
                                    f"{self.expr(node.init)};")]
        self.declared.add(node.name)
        if inferred == "list" or isinstance(node.init, ir.ListLit):
            self.types[node.name] = "list"
            items = node.init.items if isinstance(node.init, ir.ListLit) else []
            text = "(" + ", ".join(self.expr(i) for i in items) + ")"
            return [self.pad(depth, f"my @{node.name} = {text};")]
        if node.init is None:
            default = {"int": "0", "float": "0.0", "str": '""',
                       "bool": "0"}.get(inferred, "undef")
            return [self.pad(depth, f"my ${node.name} = {default};")]
        return [self.pad(depth, f"my ${node.name} = {self.expr(node.init)};")]

    def stmt_Print(self, node, depth):
        expanded = self.flatten_concat(node.args)
        glued = len(expanded) != len(node.args)
        pieces = []
        for i, arg in enumerate(expanded):
            if i and not glued:
                pieces.append(ir.Literal(" "))
            pieces.append(arg)
        pieces.append(ir.Literal("\n"))
        text = " . ".join(self.expr(p, 9) for p in pieces)
        return [self.pad(depth, f"print {text};")]

    def print_call(self, args):
        return "print " + " . ".join(self.expr(a) for a in args)

    def len_expr(self, arg):
        if isinstance(arg, ir.Name):
            return f"scalar(@{arg.id})"
        return f"length({self.expr(arg)})"

    def str_call(self, args):
        return self.expr(args[0]) if args else '""'

    def binop(self, node, parent_prec=0):
        if node.op == "+" and (_infer_type(node.left, self.types) == "str"
                                or _infer_type(node.right, self.types) == "str"):
            return f"{self.expr(node.left, 9)} . {self.expr(node.right, 10)}"
        if node.op == "//":
            return f"int({self.expr(node.left, 10)} / {self.expr(node.right, 11)})"
        return super().binop(node, parent_prec)

    def literal(self, value):
        if isinstance(value, bool):
            return "1" if value else "0"
        if value is None:
            return "undef"
        return super().literal(value)

    def call(self, node):
        if isinstance(node.func, ir.Name) and node.func.id not in (
                "len", "print", "str", "int", "float", "abs", "min", "max"):
            args = ", ".join(self.expr(a) for a in node.args)
            return f"{node.func.id}({args})"
        return super().call(node)

    def stmt_If(self, node, depth):
        out = [self.pad(depth, f"if ({self.expr(node.cond)}) {{")]
        out += self.lines(node.body, depth + 1)
        if node.orelse:
            if len(node.orelse) == 1 and isinstance(node.orelse[0], ir.If):
                inner = self.stmt_If(node.orelse[0], depth)
                inner[0] = self.pad(depth, "} els" + inner[0].strip())
                out += inner
                return out
            out.append(self.pad(depth, "} else {"))
            out += self.lines(node.orelse, depth + 1)
        out.append(self.pad(depth, "}"))
        return out

    def stmt_ForRange(self, node, depth):
        step_val = node.step
        if step_val is None:
            step_text, cmp_op = f"${node.var}++", "<"
        else:
            from .generate import _literal_number
            value = _literal_number(step_val)
            if value is not None and value < 0:
                step_text, cmp_op = f"${node.var} += {value}", ">"
            else:
                step_text, cmp_op = f"${node.var} += {self.expr(step_val)}", "<"
        header = (f"for (my ${node.var} = {self.expr(node.start)}; "
                  f"${node.var} {cmp_op} {self.expr(node.stop)}; "
                  f"{step_text}) {{")
        return [self.pad(depth, header)] + self.lines(node.body, depth + 1) + \
            [self.pad(depth, "}")]

    def stmt_ForEach(self, node, depth):
        iterable = node.iterable
        if isinstance(iterable, ir.Name):
            header = f"foreach my ${node.var} (@{iterable.id}) {{"
        else:
            header = f"foreach my ${node.var} ({self.expr(iterable)}) {{"
        return [self.pad(depth, header)] + self.lines(node.body, depth + 1) + \
            [self.pad(depth, "}")]

    def stmt_Function(self, node, depth):
        saved = self.declared
        self.declared = set(p[0] for p in node.params)
        out = [self.pad(depth, f"sub {node.name} {{")]
        if node.params:
            params = ", ".join(f"${name}" for name, _h, _d in node.params)
            out.append(self.pad(depth + 1, f"my ({params}) = @_;"))
        out += self.lines(node.body, depth + 1)
        out.append(self.pad(depth, "}"))
        self.declared = saved
        return out

    def stmt_Break(self, node, depth):
        return [self.pad(depth, "last;")]

    def stmt_Continue(self, node, depth):
        return [self.pad(depth, "next;")]


# -------------------------------------------------------------------------- R
class RGen(BraceGen):
    lang = "r"
    type_text = {"int": "int", "float": "float", "str": "string",
                 "bool": "bool", "void": "void"}
    foreach_template = "for ({var} in {iterable}) {{"

    def generate(self, program):
        helpers, globals_, main_stmts = _split_program(program)
        self.scan_types(helpers, globals_, main_stmts)
        out = []
        for stmt in globals_:
            out += self.stmt(stmt, 0)
        for fn in helpers:
            out += self.stmt_Function(fn, 0)
            out.append("")
        out += self.lines(main_stmts, 0)
        return "\n".join(out).rstrip() + "\n"

    def stmt_Comment(self, node, depth):
        return [self.pad(depth, f"# {node.text}".rstrip())]

    def ternary(self, node, parent_prec=0):
        return (f"ifelse({self.expr(node.cond)}, {self.expr(node.then)}, "
                f"{self.expr(node.otherwise)})")

    def literal(self, value):
        if isinstance(value, bool):
            return "TRUE" if value else "FALSE"
        if value is None:
            return "NULL"
        return super().literal(value)

    def stmt_VarDecl(self, node, depth):
        self.note_type(node.name, node.type_hint, node.init)
        self.declared.add(node.name)
        if node.init is None:
            default = {"int": "0", "float": "0.0", "str": '""',
                       "bool": "FALSE", "list": "c()"}.get(node.type_hint, "NULL")
            return [self.pad(depth, f"{node.name} <- {default}")]
        return [self.pad(depth, f"{node.name} <- {self.expr(node.init)}")]

    def stmt_Assign(self, node, depth):
        if node.op == "=":
            return [self.pad(depth, f"{self.expr(node.target)} <- "
                                    f"{self.expr(node.value)}")]
        # R has no compound assignment
        base_op = node.op[:-1]
        return [self.pad(depth, f"{self.expr(node.target)} <- "
                                f"{self.expr(node.target)} {base_op} "
                                f"{self.expr(node.value)}")]

    def stmt_ExprStmt(self, node, depth):
        return [self.pad(depth, self.expr(node.expr))]

    def stmt_Print(self, node, depth):
        expanded = self.flatten_concat(node.args)
        glued = len(expanded) != len(node.args)
        pieces = []
        for i, arg in enumerate(expanded):
            if i and not glued:
                pieces.append(ir.Literal(" "))
            pieces.append(arg)
        pieces.append(ir.Literal("\n"))
        args = ", ".join(self.expr(p) for p in pieces)
        return [self.pad(depth, f"cat({args}, sep = \"\")")]

    def print_call(self, args):
        return "cat(" + ", ".join(self.expr(a) for a in args) + ")"

    def len_expr(self, arg):
        return f"length({self.expr(arg)})"

    def str_call(self, args):
        return f"as.character({self.expr(args[0])})" if args else '""'

    def list_lit(self, node):
        return "c(" + ", ".join(self.expr(i) for i in node.items) + ")"

    def binop(self, node, parent_prec=0):
        if node.op == "+":
            if _infer_type(node.left, self.types) == "str" or \
                    _infer_type(node.right, self.types) == "str":
                return (f"paste0({self.expr(node.left)}, "
                        f"{self.expr(node.right)})")
        if node.op == "%":
            return f"{self.expr(node.left, 10)} %% {self.expr(node.right, 11)}"
        if node.op == "//":
            return f"{self.expr(node.left, 10)} %/% {self.expr(node.right, 11)}"
        if node.op == "&&":
            return f"{self.expr(node.left, 2)} && {self.expr(node.right, 3)}"
        if node.op == "||":
            return f"{self.expr(node.left, 1)} || {self.expr(node.right, 2)}"
        return super().binop(node, parent_prec)

    def stmt_ForRange(self, node, depth):
        stop = node.stop
        if isinstance(stop, ir.Literal) and isinstance(stop.value, int):
            stop_text = str(stop.value - 1)
        else:
            stop_text = f"({self.expr(stop)} - 1)"
        if node.step is not None:
            self.warn("stepped range approximated with seq() in R")
            header = (f"for ({node.var} in seq({self.expr(node.start)}, "
                      f"{stop_text}, by = {self.expr(node.step)})) {{")
        else:
            header = (f"for ({node.var} in {self.expr(node.start)}:"
                      f"{stop_text}) {{")
        return [self.pad(depth, header)] + self.lines(node.body, depth + 1) + \
            [self.pad(depth, "}")]

    def stmt_For(self, node, depth):
        out = []
        if node.init is not None:
            out += self.stmt(node.init, depth) \
                if not isinstance(node.init, list) \
                else self.lines(node.init, depth)
        cond = self.expr(node.cond) if node.cond is not None else "TRUE"
        out.append(self.pad(depth, f"while ({cond}) {{"))
        out += self.lines(node.body, depth + 1)
        if node.step is not None:
            out += self.stmt(node.step, depth + 1)
        out.append(self.pad(depth, "}"))
        return out

    def stmt_Function(self, node, depth):
        saved = self.declared
        self.declared = set(p[0] for p in node.params)
        params = ", ".join(
            name if default is None else f"{name} = {self.expr(default)}"
            for name, _h, default in node.params)
        out = [self.pad(depth, f"{node.name} <- function({params}) {{")]
        out += self.lines(node.body, depth + 1)
        out.append(self.pad(depth, "}"))
        self.declared = saved
        return out

    def stmt_Return(self, node, depth):
        if node.value is None:
            return [self.pad(depth, "return(NULL)")]
        return [self.pad(depth, f"return({self.expr(node.value)})")]

    def stmt_Break(self, node, depth):
        return [self.pad(depth, "break")]

    def stmt_Continue(self, node, depth):
        return [self.pad(depth, "next")]


# -------------------------------------------------------------------- Haskell
class HaskellGen(BaseGen):
    lang = "haskell"

    def generate(self, program):
        helpers, globals_, main_stmts = _split_program(program)
        self.mutable = set()
        out = ["import Data.IORef", ""]
        if globals_:
            self.warn("global variables moved into main() as IORefs in "
                      "Haskell; helper functions cannot see them")
            main_stmts = globals_ + main_stmts
        for fn in helpers:
            out += self.stmt_Function(fn, 0)
            out.append("")
        out.append("main :: IO ()")
        out.append("main = do")
        body = self.io_lines(main_stmts, 1)
        out += body if body else [self.pad(1, "return ()")]
        return "\n".join(out).rstrip() + "\n"

    def literal(self, value):
        if isinstance(value, bool):
            return "True" if value else "False"
        if value is None:
            return "()"
        if isinstance(value, str):
            return json.dumps(value, ensure_ascii=False)
        return repr(value)

    def op_text(self, op):
        return {"&&": "&&", "||": "||", "!": "not ", "!=": "/="}.get(op, op)

    def binop(self, node, parent_prec=0):
        if node.op == "+":
            if _infer_type(node.left, self.types) == "str" or \
                    _infer_type(node.right, self.types) == "str":
                return f"{self.expr(node.left, 9)} ++ {self.expr(node.right, 10)}"
        if node.op == "//":
            return f"({self.expr(node.left)} `div` {self.expr(node.right)})"
        if node.op == "%":
            return f"({self.expr(node.left)} `mod` {self.expr(node.right)})"
        if node.op == "**":
            return f"({self.expr(node.left)} ^ {self.expr(node.right)})"
        return super().binop(node, parent_prec)

    def unary(self, node):
        if node.op.endswith(("pre", "post")):
            self.warn("++/-- approximated in Haskell expression")
            sign = "+" if node.op.startswith("++") else "-"
            return f"({self.expr(node.operand)} {sign} 1)"
        if node.op == "!":
            return f"not ({self.expr(node.operand)})"
        return super().unary(node)

    def call(self, node):
        if isinstance(node.func, ir.Name):
            name = node.func.id
            if name == "len" and node.args:
                return f"length {self.expr(node.args[0], 12)}"
            if name == "str":
                return f"show ({self.expr(node.args[0])})" if node.args else '""'
            if name == "int" and node.args:
                return f"floor ({self.expr(node.args[0])})"
            if name == "abs" and node.args:
                return f"abs ({self.expr(node.args[0])})"
            if name in ("min", "max") and len(node.args) == 2:
                return f"{name} ({self.expr(node.args[0])}) ({self.expr(node.args[1])})"
            args = " ".join(f"({self.expr(a)})" for a in node.args)
            return f"{name} {args}".rstrip()
        return super().call(node)

    def ternary(self, node, parent_prec=0):
        return (f"(if {self.expr(node.cond)} then {self.expr(node.then)} "
                f"else {self.expr(node.otherwise)})")

    # pure functions
    def stmt_Function(self, node, depth):
        params = " ".join(name for name, _h, _d in node.params)
        for name, _hint, default in node.params:
            if default is not None:
                self.warn(f"default value for parameter '{name}' dropped in Haskell")
        header = f"{node.name} {params} =".rstrip()
        body = self.pure_body(node.body)
        if len(body) == 1:
            return [self.pad(depth, f"{header} {body[0]}")]
        out = [self.pad(depth, header)]
        out += [self.pad(depth + 1, line) for line in body]
        return out

    def pure_body(self, stmts) -> list:
        lines = []
        for stmt in stmts:
            if isinstance(stmt, ir.Comment):
                lines.append(f"-- {stmt.text}")
            elif isinstance(stmt, ir.VarDecl):
                init = self.expr(stmt.init) if stmt.init is not None else "0"
                lines.append(f"let {stmt.name} = {init} in")
            elif isinstance(stmt, ir.Return):
                lines.append(self.expr(stmt.value)
                             if stmt.value is not None else "()")
            elif isinstance(stmt, ir.If):
                then = self.pure_body(stmt.body)
                otherwise = self.pure_body(stmt.orelse) \
                    if stmt.orelse else ["()"]
                lines.append(
                    f"if {self.expr(stmt.cond)} then {' '.join(then)} "
                    f"else {' '.join(otherwise)}")
            elif isinstance(stmt, ir.Print):
                self.warn("print inside a pure Haskell function dropped")
            else:
                self.warn(f"{type(stmt).__name__} in a pure Haskell "
                          "function approximated/dropped")
        return lines or ["()"]

    # IO main with IORef-backed mutable variables
    def _mutable_names(self, node, found=None):
        found = set() if found is None else found
        if isinstance(node, ir.Name) and node.id in self.mutable:
            found.add(node.id)
        if isinstance(node, (list, tuple)):
            for item in node:
                self._mutable_names(item, found)
        elif hasattr(node, "__dict__"):
            for value in vars(node).values():
                self._mutable_names(value, found)
        return found

    def _bind_mutables(self, expr, depth):
        names = sorted(self._mutable_names(expr))
        lines = [self.pad(depth, f"_v_{name} <- readIORef {name}")
                 for name in names]
        return lines, names

    def _expr_with(self, expr, names):
        saved = self.mutable
        # render mutable names as their bound temporaries
        original = {}
        for name in names:
            original[name] = True
        text = self.expr(expr)
        for name in names:
            text = text.replace(name, f"_v_{name}")
        self.mutable = saved
        return text

    def io_lines(self, stmts, depth) -> list:
        out = []
        for stmt in stmts:
            out += self.io_stmt(stmt, depth)
        return out

    def io_stmt(self, node, depth) -> list:
        if isinstance(node, ir.Comment):
            return [self.pad(depth, f"-- {node.text}".rstrip())]
        if isinstance(node, ir.VarDecl):
            self.note_type(node.name, node.type_hint, node.init)
            if node.name in self.mutable:
                binds, names = self._bind_mutables(node.init, depth) \
                    if node.init is not None else ([], [])
                value = self._expr_with(node.init, names) \
                    if node.init is not None else "0"
                return binds + [self.pad(depth, f"writeIORef {node.name} "
                                                f"({value})")]
            self.mutable.add(node.name)
            binds, names = self._bind_mutables(node.init, depth) \
                if node.init is not None else ([], [])
            # the new variable itself is not yet readable
            names = [n for n in names if n != node.name]
            value = self._expr_with(node.init, names) \
                if node.init is not None else "0"
            return binds + [self.pad(depth, f"{node.name} <- newIORef "
                                            f"({value})")]
        if isinstance(node, ir.Assign):
            target = node.target
            if isinstance(target, ir.Name) and target.id in self.mutable:
                binds, names = self._bind_mutables(node.value, depth)
                value = self._expr_with(node.value, names)
                if node.op == "=":
                    return binds + [self.pad(
                        depth, f"writeIORef {target.id} ({value})")]
                base_op = node.op[:-1]
                return binds + [self.pad(
                    depth, f"modifyIORef {target.id} "
                           f"(\\_old -> _old {base_op} ({value}))")]
            self.warn("assignment to a non-variable approximated in Haskell")
            return [self.pad(depth, "return ()")]
        if isinstance(node, ir.Print):
            expanded = self.flatten_concat(node.args)
            glued = len(expanded) != len(node.args)
            if len(expanded) > 1 and glued:
                pieces = []
                binds_all, names_all = [], []
                for arg in expanded:
                    binds, names = self._bind_mutables(arg, depth)
                    binds_all += binds
                    names_all += names
                    if isinstance(arg, ir.Literal) and isinstance(arg.value, str):
                        pieces.append(json.dumps(arg.value, ensure_ascii=False))
                    else:
                        pieces.append(f"show ({self._expr_with(arg, names)})")
                return binds_all + [self.pad(
                    depth, "putStrLn (" + " ++ ".join(pieces) + ")")]
            lines = []
            for arg in node.args:
                binds, names = self._bind_mutables(arg, depth)
                lines += binds
                if isinstance(arg, ir.Literal) and isinstance(arg.value, str):
                    lines.append(self.pad(
                        depth, f"putStrLn {json.dumps(arg.value, ensure_ascii=False)}"))
                else:
                    lines.append(self.pad(
                        depth, f"print ({self._expr_with(arg, names)})"))
            if not node.args:
                lines.append(self.pad(depth, 'putStrLn ""'))
            return lines
        if isinstance(node, ir.If):
            binds, names = self._bind_mutables(node.cond, depth)
            cond = self._expr_with(node.cond, names)
            out = binds + [self.pad(depth, f"if {cond} then do")]
            out += self.io_lines(node.body, depth + 1) or \
                [self.pad(depth + 1, "return ()")]
            if node.orelse:
                out.append(self.pad(depth, "else do"))
                out += self.io_lines(node.orelse, depth + 1) or \
                    [self.pad(depth + 1, "return ()")]
            return out
        if isinstance(node, ir.While):
            self.warn("while loop converted to a recursive IO action in Haskell")
            binds, names = self._bind_mutables(node.cond, depth)
            cond = self._expr_with(node.cond, names)
            out = binds + [self.pad(depth, "let _loop = do")]
            out.append(self.pad(depth + 1, f"if {cond} then do"))
            out += self.io_lines(node.body, depth + 2)
            out.append(self.pad(depth + 2, "_loop"))
            out.append(self.pad(depth + 1, "else return ()"))
            out.append(self.pad(depth, "_loop"))
            return out
        if isinstance(node, ir.ForRange):
            start_binds, start_names = self._bind_mutables(node.start, depth)
            stop_binds, stop_names = self._bind_mutables(node.stop, depth)
            start = self._expr_with(node.start, start_names)
            stop = self._expr_with(node.stop, stop_names)
            step_val = node.step
            if step_val is None:
                range_text = f"[{start} .. ({stop}) - 1]"
            else:
                range_text = (f"[{start}, ({start}) + "
                              f"({self.expr(step_val)}) .. ({stop}) - 1]")
            out = start_binds + stop_binds
            out.append(self.pad(depth, f"mapM_ (\\{node.var} -> do"))
            out += self.io_lines(node.body, depth + 1) or \
                [self.pad(depth + 1, "return ()")]
            out.append(self.pad(depth, f") {range_text}"))
            return out
        if isinstance(node, ir.ForEach):
            binds, names = self._bind_mutables(node.iterable, depth)
            iterable = self._expr_with(node.iterable, names)
            out = binds + [self.pad(depth, f"mapM_ (\\{node.var} -> do")]
            out += self.io_lines(node.body, depth + 1) or \
                [self.pad(depth + 1, "return ()")]
            out.append(self.pad(depth, f") ({iterable})"))
            return out
        if isinstance(node, ir.For):
            out = []
            if node.init is not None:
                out += self.io_stmt(node.init, depth) \
                    if not isinstance(node.init, list) \
                    else self.io_lines(node.init, depth)
            cond = node.cond if node.cond is not None else ir.Literal(True)
            body = list(node.body)
            if node.step is not None:
                body.append(node.step)
            out += self.io_stmt(ir.While(cond, body), depth)
            return out
        if isinstance(node, ir.ExprStmt):
            binds, names = self._bind_mutables(node.expr, depth)
            return binds + [self.pad(
                depth, f"let _ = {self._expr_with(node.expr, names)}")]
        if isinstance(node, ir.Return):
            return [self.pad(depth, "return ()")]
        if isinstance(node, (ir.Break, ir.Continue)):
            self.warn("break/continue cannot be expressed directly in "
                      "the Haskell IO subset")
            return [self.pad(depth, "return ()")]
        self.warn(f"unsupported statement {type(node).__name__} in Haskell main")
        return [self.pad(depth, "return ()")]

    # BaseGen statement dispatch is not used for Haskell main; keep a
    # minimal fallback so stray calls do not crash.
    def stmt_Comment(self, node, depth):
        return [self.pad(depth, f"-- {node.text}".rstrip())]


GENERATORS_SCRIPT = {
    "lua": LuaGen, "perl": PerlGen, "r": RGen, "julia": JuliaGen,
    "haskell": HaskellGen,
}
