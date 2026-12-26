"""Generators for C++, Java, C#, Go, Rust, TypeScript, PHP and Ruby."""
from __future__ import annotations

import json

from . import ir
from .generate import BaseGen, JavaScriptGen, _infer_type, _is_main, _literal_number, _main_body


def _split_program(program):
    functions = [s for s in program.body if isinstance(s, ir.Function)]
    others = [s for s in program.body if not isinstance(s, ir.Function)]
    main = next((f for f in functions if f.name == "main"), None)
    helpers = [f for f in functions if f.name != "main"]
    globals_, main_stmts = [], []
    for stmt in others:
        if isinstance(stmt, ir.VarDecl) and (
                stmt.init is None or isinstance(stmt.init, ir.Literal)):
            globals_.append(stmt)
        else:
            main_stmts.append(stmt)
    if main is not None:
        main_stmts = main_stmts + _main_body(main)
    return helpers, globals_, main_stmts


class BraceGen(JavaScriptGen):
    """Shared brace-language generation; subclasses set type/print rules."""

    type_text: dict = {}
    list_type = "{elem}[]"
    decl_keyword = None  # e.g. "var" when types are not written
    foreach_template = "for ({decl} {var} : {iterable}) {{"

    def scan_types(self, helpers, globals_, main_stmts):
        for fn in helpers:
            for name, hint, default in fn.params:
                self.types[name] = hint or _infer_type(default, self.types) or "int"
            ret = fn.return_type or self._infer_return(fn.body)
            if ret:
                self.types[fn.name] = ret
        for stmt in globals_ + main_stmts:
            if isinstance(stmt, ir.VarDecl):
                self.note_type(stmt.name, stmt.type_hint, stmt.init)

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

    def type_name(self, hint, init=None, name=""):
        inferred = hint or _infer_type(init, self.types)
        if inferred == "list":
            elem = "int"
            if isinstance(init, ir.ListLit) and init.items:
                elem = _infer_type(init.items[0], self.types) or "int"
            return self.list_type.format(
                elem=self.type_text.get(elem, self.type_text.get("int", "int")))
        if inferred is None:
            self.warn(f"type of '{name}' guessed as int")
            inferred = "int"
        return self.type_text.get(inferred, self.type_text.get("int", "int"))

    def stmt_VarDecl(self, node, depth):
        inferred = self.note_type(node.name, node.type_hint, node.init)
        if node.name in self.declared:
            if node.init is None:
                return []
            return [self.pad(depth, f"{self.var_name(node.name)} = "
                                    f"{self.expr(node.init)};")]
        self.declared.add(node.name)
        if self.decl_keyword:
            if node.init is None:
                return [self.pad(depth, f"{self.decl_keyword} "
                                        f"{self.var_name(node.name)};")]
            return [self.pad(depth, f"{self.decl_keyword} "
                                    f"{self.var_name(node.name)} = "
                                    f"{self.expr(node.init)};")]
        type_text = self.type_name(inferred, node.init, node.name)
        if node.init is None:
            default = self.default_value(inferred)
            return [self.pad(depth, f"{type_text} {self.var_name(node.name)}"
                                    f" = {default};")]
        return [self.pad(depth, f"{type_text} {self.var_name(node.name)} = "
                                f"{self.expr(node.init)};")]

    def default_value(self, inferred):
        return {"int": "0", "float": "0.0", "str": '""',
                "bool": "false", "list": "{}"}.get(inferred, "0")

    def var_name(self, name):
        return name

    def expr(self, node, parent_prec=0):
        if isinstance(node, ir.Name):
            return self.var_name(node.id)
        return super().expr(node, parent_prec)

    def call(self, node):
        if isinstance(node.func, ir.Name):
            name = node.func.id
            if name == "len" and node.args:
                return self.len_expr(node.args[0])
            if name == "print":
                return self.print_call(node.args)
            if name == "str":
                return self.str_call(node.args)
            if name == "int" and node.args:
                return f"({self.type_text.get('int', 'int')})({self.expr(node.args[0])})"
            if name == "float" and node.args:
                return f"({self.type_text.get('float', 'double')})({self.expr(node.args[0])})"
            if name == "abs" and node.args:
                return self.abs_call(node.args[0])
            if name in ("min", "max") and len(node.args) == 2:
                return self.minmax_call(name, node.args)
        return super().call(node)

    def len_expr(self, arg):
        return f"{self.expr(arg, 12)}.length"

    def str_call(self, args):
        return self.expr(args[0]) if args else '""'

    def abs_call(self, arg):
        a = self.expr(arg)
        return f"({a} < 0 ? -({a}) : ({a}))"

    def minmax_call(self, name, args):
        a, b = self.expr(args[0]), self.expr(args[1])
        cmp_op = "<" if name == "min" else ">"
        return f"(({a}) {cmp_op} ({b}) ? ({a}) : ({b}))"

    def print_call(self, args):  # pragma: no cover - overridden
        raise NotImplementedError

    def stmt_Print(self, node, depth):
        return [self.pad(depth, self.print_call(node.args) + ";")]

    def joined_print_args(self, args):
        """Join print pieces with + for Java/C#-style printing."""
        expanded = self.flatten_concat(args)
        glued = len(expanded) != len(args)
        pieces = []
        for i, arg in enumerate(expanded):
            if i and not glued:
                pieces.append(ir.Literal(" "))
            pieces.append(arg)
        if not pieces:
            return '""'
        return " + ".join(self.expr(p, 9) for p in pieces)

    def stmt_ForEach(self, node, depth):
        elem_type = self.type_text.get("int", "int")
        decl = self.decl_keyword or elem_type
        header = self.foreach_template.format(
            decl=decl, var=self.var_name(node.var),
            iterable=self.expr(node.iterable))
        return [self.pad(depth, header)] + self.lines(node.body, depth + 1) + \
            [self.pad(depth, "}")]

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
        decl = self.decl_keyword or self.type_text.get("int", "int")
        header = (f"for ({decl} {self.var_name(node.var)} = "
                  f"{self.expr(node.start)}; {self.var_name(node.var)} "
                  f"{cmp_op} {self.expr(node.stop)}; {step_text}) {{")
        return [self.pad(depth, header)] + self.lines(node.body, depth + 1) + \
            [self.pad(depth, "}")]

    def function_header(self, node, ret_text, params_text):
        return f"{ret_text} {node.name}({params_text}) {{"

    def stmt_Function(self, node, depth):
        saved = self.declared
        self.declared = set(p[0] for p in node.params)
        for name, hint, default in node.params:
            self.types[name] = hint or _infer_type(default, self.types) or "int"
        ret = node.return_type or self._infer_return(node.body) or "void"
        ret_text = self.type_text.get(ret, self.type_text.get("int", "int"))
        params = []
        for name, hint, default in node.params:
            ptype = self.type_name(hint or self.types.get(name), default, name)
            text = f"{ptype} {self.var_name(name)}"
            if default is not None:
                text += f" = {self.expr(default)}"
            params.append(text)
        out = [self.pad(depth, self.function_header(
            node, ret_text, ", ".join(params)))]
        out += self.lines(node.body, depth + 1)
        out.append(self.pad(depth, "}"))
        self.declared = saved
        return out


# ----------------------------------------------------------------------- C++
class CppGen(BraceGen):
    lang = "cpp"
    type_text = {"int": "int", "float": "double", "str": "std::string",
                 "bool": "bool", "void": "void"}
    list_type = "std::vector<{elem}>"
    foreach_template = "for (auto {var} : {iterable}) {{"

    def generate(self, program):
        helpers, globals_, main_stmts = _split_program(program)
        self.scan_types(helpers, globals_, main_stmts)
        out = ["#include <iostream>", "#include <string>",
               "#include <vector>", "#include <cmath>", ""]
        for stmt in globals_:
            out += self.stmt(stmt, 0)
        if globals_:
            out.append("")
        for fn in helpers:
            out += self.stmt_Function(fn, 0)
            out.append("")
        out.append("int main() {")
        out += self.lines(main_stmts, 1)
        out.append(self.pad(1, "return 0;"))
        out.append("}")
        return "\n".join(out).rstrip() + "\n"

    def print_call(self, args):
        expanded = self.flatten_concat(args)
        glued = len(expanded) != len(args)
        pieces = []
        for i, arg in enumerate(expanded):
            if i and not glued:
                pieces.append('" "')
            pieces.append(self.expr(arg, 1))
        if not pieces:
            return "std::cout << std::endl"
        return "std::cout << " + " << ".join(pieces) + " << std::endl"

    def len_expr(self, arg):
        return f"(int){self.expr(arg, 12)}.size()"

    def str_call(self, args):
        return f"std::to_string({self.expr(args[0])})" if args else '""'

    def abs_call(self, arg):
        return f"std::abs({self.expr(arg)})"

    def minmax_call(self, name, args):
        return f"std::{name}({self.expr(args[0])}, {self.expr(args[1])})"

    def power(self, node):
        return f"std::pow({self.expr(node.left)}, {self.expr(node.right)})"

    def list_lit(self, node):
        return "{" + ", ".join(self.expr(i) for i in node.items) + "}"

    def binop(self, node, parent_prec=0):
        if node.op == "//":
            self.warn("floor division // approximated with integer division in C++")
            node = ir.BinOp("/", node.left, node.right)
        return super().binop(node, parent_prec)


# ---------------------------------------------------------------------- Java
class JavaGen(BraceGen):
    lang = "java"
    type_text = {"int": "int", "float": "double", "str": "String",
                 "bool": "boolean", "void": "void"}
    list_type = "{elem}[]"
    foreach_template = "for (int {var} : {iterable}) {{"

    def generate(self, program):
        helpers, globals_, main_stmts = _split_program(program)
        self.scan_types(helpers, globals_, main_stmts)
        out = ["public class Main {"]
        for stmt in globals_:
            lines = self.stmt(stmt, 1)
            out += [self.pad(1, "static " + line.strip()) for line in lines]
        for fn in helpers:
            out += self.stmt_Function(fn, 1)
        out.append(self.pad(1, "public static void main(String[] args) {"))
        out += self.lines(main_stmts, 2)
        out.append(self.pad(1, "}"))
        out.append("}")
        return "\n".join(out).rstrip() + "\n"

    def function_header(self, node, ret_text, params_text):
        return f"static {ret_text} {node.name}({params_text}) {{"

    def print_call(self, args):
        return f"System.out.println({self.joined_print_args(args)})"

    def len_expr(self, arg):
        if isinstance(arg, ir.Name) and self.types.get(arg.id) == "str":
            return f"{self.expr(arg, 12)}.length()"
        return f"{self.expr(arg, 12)}.length"

    def str_call(self, args):
        return f"String.valueOf({self.expr(args[0])})" if args else '""'

    def abs_call(self, arg):
        return f"Math.abs({self.expr(arg)})"

    def minmax_call(self, name, args):
        return f"Math.{name}({self.expr(args[0])}, {self.expr(args[1])})"

    def power(self, node):
        return f"Math.pow({self.expr(node.left)}, {self.expr(node.right)})"

    def list_lit(self, node):
        elem = _infer_type(node.items[0], self.types) if node.items else "int"
        elem_text = self.type_text.get(elem or "int", "int")
        items = ", ".join(self.expr(i) for i in node.items)
        return f"new {elem_text}[]{{{items}}}"

    def stmt_VarDecl(self, node, depth):
        # Avoid `int[] xs = new int[]{...}` duplication issues: keep as is,
        # it is valid Java.
        return super().stmt_VarDecl(node, depth)


# ------------------------------------------------------------------------ C#
class CSharpGen(BraceGen):
    lang = "csharp"
    type_text = {"int": "int", "float": "double", "str": "string",
                 "bool": "bool", "void": "void"}
    list_type = "{elem}[]"
    foreach_template = "foreach (var {var} in {iterable}) {{"

    def generate(self, program):
        helpers, globals_, main_stmts = _split_program(program)
        self.scan_types(helpers, globals_, main_stmts)
        out = ["using System;", "", "class Program {"]
        for stmt in globals_:
            lines = self.stmt(stmt, 1)
            out += [self.pad(1, "static " + line.strip()) for line in lines]
        for fn in helpers:
            out += self.stmt_Function(fn, 1)
        out.append(self.pad(1, "static void Main() {"))
        out += self.lines(main_stmts, 2)
        out.append(self.pad(1, "}"))
        out.append("}")
        return "\n".join(out).rstrip() + "\n"

    def function_header(self, node, ret_text, params_text):
        return f"static {ret_text} {node.name}({params_text}) {{"

    def print_call(self, args):
        return f"Console.WriteLine({self.joined_print_args(args)})"

    def len_expr(self, arg):
        return f"{self.expr(arg, 12)}.Length"

    def str_call(self, args):
        return f"Convert.ToString({self.expr(args[0])})" if args else '""'

    def abs_call(self, arg):
        return f"Math.Abs({self.expr(arg)})"

    def minmax_call(self, name, args):
        fn = "Min" if name == "min" else "Max"
        return f"Math.{fn}({self.expr(args[0])}, {self.expr(args[1])})"

    def power(self, node):
        return f"Math.Pow({self.expr(node.left)}, {self.expr(node.right)})"

    def list_lit(self, node):
        elem = _infer_type(node.items[0], self.types) if node.items else "int"
        elem_text = self.type_text.get(elem or "int", "int")
        items = ", ".join(self.expr(i) for i in node.items)
        return f"new {elem_text}[] {{ {items} }}"


# ------------------------------------------------------------------ TypeScript
class TypeScriptGen(JavaScriptGen):
    lang = "typescript"
    type_text = {"int": "number", "float": "number", "str": "string",
                 "bool": "boolean", "void": "void", "list": "number[]"}

    def stmt_VarDecl(self, node, depth):
        inferred = self.note_type(node.name, node.type_hint, node.init)
        if node.name in self.declared:
            if node.init is None:
                return []
            return [self.pad(depth, f"{node.name} = {self.expr(node.init)};")]
        self.declared.add(node.name)
        type_text = self.type_text.get(inferred or "", "")
        if inferred == "list":
            elem = "number"
            if isinstance(node.init, ir.ListLit) and node.init.items:
                elem = self.type_text.get(
                    _infer_type(node.init.items[0], self.types) or "int",
                    "number")
            type_text = f"{elem}[]"
        annotation = f": {type_text}" if type_text else ""
        if node.init is None:
            return [self.pad(depth, f"let {node.name}{annotation};")]
        return [self.pad(depth, f"let {node.name}{annotation} = "
                                f"{self.expr(node.init)};")]

    def stmt_Function(self, node, depth):
        saved = self.declared
        self.declared = set(self.declared) | {p[0] for p in node.params}
        params = []
        for name, hint, default in node.params:
            ptype = self.type_text.get(
                hint or _infer_type(default, self.types) or "int", "number")
            text = f"{name}: {ptype}"
            if default is not None:
                text += f" = {self.expr(default)}"
            params.append(text)
        ret = node.return_type
        if ret is None:
            # infer from return statements
            def find(stmts):
                for stmt in stmts:
                    if isinstance(stmt, ir.Return) and stmt.value is not None:
                        return _infer_type(stmt.value, self.types)
                    for attr in ("body", "orelse"):
                        nested = getattr(stmt, attr, None)
                        if isinstance(nested, list):
                            found = find(nested)
                            if found:
                                return found
                return None
            ret = find(node.body) or "void"
        ret_text = self.type_text.get(ret, "void")
        out = [self.pad(depth, f"function {node.name}({', '.join(params)}): "
                               f"{ret_text} {{")]
        out += self.lines(node.body, depth + 1)
        out.append(self.pad(depth, "}"))
        self.declared = saved
        return out


# ------------------------------------------------------------------------ Go
class GoGen(BraceGen):
    lang = "go"
    type_text = {"int": "int", "float": "float64", "str": "string",
                 "bool": "bool", "void": ""}
    list_type = "[]{elem}"
    foreach_template = "for _, {var} := range {iterable} {{"

    def generate(self, program):
        helpers, globals_, main_stmts = _split_program(program)
        self.scan_types(helpers, globals_, main_stmts)
        needs_fmt = self._uses_print(program)
        out = ["package main", ""]
        if needs_fmt:
            out += ['import "fmt"', ""]
        for stmt in globals_:
            if isinstance(stmt, ir.VarDecl) and stmt.init is not None:
                self.declared.add(stmt.name)
                out.append(f"var {stmt.name} = {self.expr(stmt.init)}")
            else:
                out += self.stmt(stmt, 0)
        if globals_:
            out.append("")
        for fn in helpers:
            out += self.stmt_Function(fn, 0)
            out.append("")
        out.append("func main() {")
        out += self.lines(main_stmts, 1)
        out.append("}")
        return "\n".join(out).rstrip() + "\n"

    def _uses_print(self, node) -> bool:
        if isinstance(node, ir.Print):
            return True
        if isinstance(node, (list, tuple)):
            return any(self._uses_print(x) for x in node)
        if hasattr(node, "__dict__"):
            return any(self._uses_print(v) for v in vars(node).values())
        return False

    def stmt_VarDecl(self, node, depth):
        inferred = self.note_type(node.name, node.type_hint, node.init)
        if node.name in self.declared:
            if node.init is None:
                return []
            return [self.pad(depth, f"{node.name} = {self.expr(node.init)}")]
        self.declared.add(node.name)
        if node.init is None:
            type_text = self.type_name(inferred, None, node.name)
            return [self.pad(depth, f"var {node.name} {type_text}")]
        return [self.pad(depth, f"{node.name} := {self.expr(node.init)}")]

    def stmt_Assign(self, node, depth):
        return [self.pad(depth, f"{self.expr(node.target)} {node.op} "
                                f"{self.expr(node.value)}")]

    def stmt_ExprStmt(self, node, depth):
        return [self.pad(depth, self.expr(node.expr))]

    def stmt_Print(self, node, depth):
        args = ", ".join(self.expr(a) for a in node.args)
        return [self.pad(depth, f"fmt.Println({args})")]

    def print_call(self, args):
        return "fmt.Println(" + ", ".join(self.expr(a) for a in args) + ")"

    def len_expr(self, arg):
        return f"len({self.expr(arg)})"

    def str_call(self, args):
        self.warn("str() approximated with fmt.Sprint in Go")
        return f"fmt.Sprint({self.expr(args[0])})" if args else '""'

    def power(self, node):
        self.warn("** approximated; Go needs math.Pow and float conversion")
        return f"math.Pow(float64({self.expr(node.left)}), float64({self.expr(node.right)}))"

    def list_lit(self, node):
        elem = _infer_type(node.items[0], self.types) if node.items else "int"
        elem_text = self.type_text.get(elem or "int", "int")
        items = ", ".join(self.expr(i) for i in node.items)
        return f"[]{elem_text}{{{items}}}"

    def stmt_If(self, node, depth):
        out = [self.pad(depth, f"if {self.expr(node.cond)} {{")]
        out += self.lines(node.body, depth + 1)
        if node.orelse:
            if len(node.orelse) == 1 and isinstance(node.orelse[0], ir.If):
                inner = self.stmt_If(node.orelse[0], depth)
                out.append(self.pad(depth, "} else " + inner[0].strip()))
                out += inner[1:]
                return out
            out.append(self.pad(depth, "} else {"))
            out += self.lines(node.orelse, depth + 1)
        out.append(self.pad(depth, "}"))
        return out

    def stmt_While(self, node, depth):
        return [self.pad(depth, f"for {self.expr(node.cond)} {{")] + \
            self.lines(node.body, depth + 1) + [self.pad(depth, "}")]

    def stmt_ForRange(self, node, depth):
        step_val = _literal_number(node.step)
        if node.step is None or step_val == 1:
            step_text, cmp_op = f"{node.var}++", "<"
        elif step_val == -1:
            step_text, cmp_op = f"{node.var}--", ">"
        elif step_val is not None and step_val > 0:
            step_text, cmp_op = f"{node.var} += {step_val}", "<"
        elif step_val is not None:
            step_text, cmp_op = f"{node.var} -= {-step_val}", ">"
        else:
            step_text, cmp_op = f"{node.var} += {self.expr(node.step)}", "<"
        header = (f"for {node.var} := {self.expr(node.start)}; "
                  f"{node.var} {cmp_op} {self.expr(node.stop)}; {step_text} {{")
        return [self.pad(depth, header)] + self.lines(node.body, depth + 1) + \
            [self.pad(depth, "}")]

    def stmt_For(self, node, depth):
        header = (f"for {self._inline_stmt(node.init)}; "
                  f"{self.expr(node.cond) if node.cond is not None else ''}; "
                  f"{self._inline_stmt(node.step)} {{")
        return [self.pad(depth, header)] + self.lines(node.body, depth + 1) + \
            [self.pad(depth, "}")]

    def function_header(self, node, ret_text, params_text):
        suffix = f" {ret_text}" if ret_text else ""
        return f"func {node.name}({params_text}){suffix} {{"

    def stmt_Function(self, node, depth):
        saved = self.declared
        self.declared = set(p[0] for p in node.params)
        for name, hint, default in node.params:
            self.types[name] = hint or _infer_type(default, self.types) or "int"
        ret = node.return_type or self._infer_return(node.body) or "void"
        ret_text = self.type_text.get(ret, "int")
        params = []
        for name, hint, default in node.params:
            ptype = self.type_name(hint or self.types.get(name), default, name)
            params.append(f"{name} {ptype}")
            if default is not None:
                self.warn(f"default value for parameter '{name}' dropped in Go")
        out = [self.pad(depth, self.function_header(
            node, ret_text, ", ".join(params)))]
        out += self.lines(node.body, depth + 1)
        out.append(self.pad(depth, "}"))
        self.declared = saved
        return out

    def stmt_Return(self, node, depth):
        if node.value is None:
            return [self.pad(depth, "return")]
        return [self.pad(depth, f"return {self.expr(node.value)}")]

    def stmt_Break(self, node, depth):
        return [self.pad(depth, "break")]

    def stmt_Continue(self, node, depth):
        return [self.pad(depth, "continue")]

    def ternary(self, node, parent_prec=0):
        # Go has no ternary operator; use an immediately-invoked func.
        ret = _infer_type(node.then, self.types) or "int"
        ret_text = self.type_text.get(ret, "int")
        return (f"func() {ret_text} {{ if {self.expr(node.cond)} "
                f"{{ return {self.expr(node.then)} }}; "
                f"return {self.expr(node.otherwise)} }}()")


# ---------------------------------------------------------------------- Rust
class RustGen(BraceGen):
    lang = "rust"
    type_text = {"int": "i32", "float": "f64", "str": "String",
                 "bool": "bool", "void": "()"}
    list_type = "Vec<{elem}>"
    foreach_template = "for {var} in {iterable}.iter() {{"

    def generate(self, program):
        helpers, globals_, main_stmts = _split_program(program)
        self.scan_types(helpers, globals_, main_stmts)
        out = []
        if globals_:
            self.warn("global variables moved into main() in Rust; "
                      "helper functions cannot see them")
            main_stmts = globals_ + main_stmts
        for fn in helpers:
            out += self.stmt_Function(fn, 0)
            out.append("")
        out.append("fn main() {")
        out += self.lines(main_stmts, 1)
        out.append("}")
        return "\n".join(out).rstrip() + "\n"

    def stmt_VarDecl(self, node, depth):
        inferred = self.note_type(node.name, node.type_hint, node.init)
        if node.name in self.declared:
            if node.init is None:
                return []
            return [self.pad(depth, f"{node.name} = {self.expr(node.init)};")]
        self.declared.add(node.name)
        if node.init is None:
            default = {"int": "0", "float": "0.0", "str": 'String::new()',
                       "bool": "false", "list": "Vec::new()"}.get(inferred, "0")
            return [self.pad(depth, f"let mut {node.name} = {default};")]
        init = self.expr(node.init)
        if inferred == "str" and isinstance(node.init, ir.Literal):
            init = f"{init}.to_string()"
        return [self.pad(depth, f"let mut {node.name} = {init};")]

    def stmt_Print(self, node, depth):
        expanded = self.flatten_concat(node.args)
        glued = len(expanded) != len(node.args)
        fmt_parts, values = [], []
        for i, arg in enumerate(expanded):
            if i and not glued:
                fmt_parts.append(" ")
            if isinstance(arg, ir.Literal) and isinstance(arg.value, str):
                fmt_parts.append(arg.value.replace("{", "{{").replace("}", "}}"))
            elif isinstance(arg, ir.Literal) and isinstance(arg.value, bool):
                fmt_parts.append("true" if arg.value else "false")
            else:
                fmt_parts.append("{}")
                values.append(self.expr(arg))
        fmt = "".join(fmt_parts)
        if values:
            return [self.pad(depth, f'println!("{fmt}", ' +
                             ", ".join(values) + ");")]
        return [self.pad(depth, f'println!("{fmt}");')]

    def print_call(self, args):
        return self.stmt_Print(ir.Print(args), 0)[0].strip().rstrip(";")

    def len_expr(self, arg):
        return f"{self.expr(arg, 12)}.len() as i32"

    def str_call(self, args):
        return f"format!(\"{{}}\", {self.expr(args[0])})" if args else 'String::new()'

    def abs_call(self, arg):
        return f"({self.expr(arg)}).abs()"

    def power(self, node):
        self.warn("** approximated with pow(); check integer/float types in Rust")
        return f"({self.expr(node.left)}).pow({self.expr(node.right)} as u32)"

    def binop(self, node, parent_prec=0):
        if node.op == "//":
            node = ir.BinOp("/", node.left, node.right)
        return super().binop(node, parent_prec)

    def list_lit(self, node):
        return "vec![" + ", ".join(self.expr(i) for i in node.items) + "]"

    def stmt_If(self, node, depth):
        out = [self.pad(depth, f"if {self.expr(node.cond)} {{")]
        out += self.lines(node.body, depth + 1)
        if node.orelse:
            if len(node.orelse) == 1 and isinstance(node.orelse[0], ir.If):
                inner = self.stmt_If(node.orelse[0], depth)
                out.append(self.pad(depth, "} else " + inner[0].strip()))
                out += inner[1:]
                return out
            out.append(self.pad(depth, "} else {"))
            out += self.lines(node.orelse, depth + 1)
        out.append(self.pad(depth, "}"))
        return out

    def stmt_While(self, node, depth):
        return [self.pad(depth, f"while {self.expr(node.cond)} {{")] + \
            self.lines(node.body, depth + 1) + [self.pad(depth, "}")]

    def stmt_ForRange(self, node, depth):
        step_val = _literal_number(node.step)
        if node.step is None or step_val == 1:
            header = (f"for {node.var} in {self.expr(node.start)}.."
                      f"{self.expr(node.stop)} {{")
            return [self.pad(depth, header)] + \
                self.lines(node.body, depth + 1) + [self.pad(depth, "}")]
        # stepped / descending ranges need an explicit while loop
        self.warn("stepped range converted to a while loop in Rust")
        init = ir.VarDecl(node.var, node.start, "int")
        cmp_op = ">" if (step_val is not None and step_val < 0) else "<"
        cond = ir.BinOp(cmp_op, ir.Name(node.var), node.stop)
        step_stmt = ir.Assign(ir.Name(node.var),
                              node.step or ir.Literal(1), "+=")
        out = self.stmt(init, depth)
        out.append(self.pad(depth, f"while {self.expr(cond)} {{"))
        out += self.lines(node.body, depth + 1)
        out += self.stmt(step_stmt, depth + 1)
        out.append(self.pad(depth, "}"))
        return out

    def stmt_ForEach(self, node, depth):
        header = f"for &{node.var} in {self.expr(node.iterable)}.iter() {{"
        self.warn("for-each copies elements in Rust (&pattern); "
                  "non-Copy element types may need adjustment")
        return [self.pad(depth, header)] + self.lines(node.body, depth + 1) + \
            [self.pad(depth, "}")]

    def stmt_For(self, node, depth):
        out = []
        if node.init is not None:
            out += self.stmt(node.init, depth) \
                if not isinstance(node.init, list) \
                else self.lines(node.init, depth)
        cond = self.expr(node.cond) if node.cond is not None else "true"
        out.append(self.pad(depth, f"while {cond} {{"))
        out += self.lines(node.body, depth + 1)
        if node.step is not None:
            out += self.stmt(node.step, depth + 1)
        out.append(self.pad(depth, "}"))
        return out

    def function_header(self, node, ret_text, params_text):
        suffix = f" -> {ret_text}" if ret_text != "()" else ""
        return f"fn {node.name}({params_text}){suffix} {{"

    def stmt_Function(self, node, depth):
        saved = self.declared
        self.declared = set(p[0] for p in node.params)
        for name, hint, default in node.params:
            self.types[name] = hint or _infer_type(default, self.types) or "int"
        ret = node.return_type or self._infer_return(node.body) or "void"
        ret_text = self.type_text.get(ret, "i32")
        params = []
        for name, hint, default in node.params:
            ptype = self.type_name(hint or self.types.get(name), default, name)
            if ptype == "String":
                ptype = "&str"
            params.append(f"{name}: {ptype}")
            if default is not None:
                self.warn(f"default value for parameter '{name}' dropped in Rust")
        self._ret_type = ret
        out = [self.pad(depth, self.function_header(
            node, ret_text, ", ".join(params)))]
        out += self.lines(node.body, depth + 1)
        out.append(self.pad(depth, "}"))
        self._ret_type = None
        self.declared = saved
        return out

    def unary(self, node):
        if node.op.endswith(("pre", "post")):
            sign = "+=" if node.op.startswith("++") else "-="
            return f"{self.expr(node.operand)} {sign} 1"
        return super().unary(node)

    def ternary(self, node, parent_prec=0):
        return (f"(if {self.expr(node.cond)} {{ {self.expr(node.then)} }} "
                f"else {{ {self.expr(node.otherwise)} }})")

    def stmt_Return(self, node, depth):
        if node.value is None:
            return [self.pad(depth, "return;")]
        value = self.expr(node.value)
        if getattr(self, "_ret_type", None) == "str" and \
                isinstance(node.value, ir.Literal) and \
                isinstance(node.value.value, str):
            value += ".to_string()"
        return [self.pad(depth, f"return {value};")]


# ----------------------------------------------------------------------- PHP
class PhpGen(BraceGen):
    lang = "php"
    type_text = {"int": "int", "float": "float", "str": "string",
                 "bool": "bool", "void": "void"}
    decl_keyword = ""
    foreach_template = "foreach ({iterable} as ${var}) {{"

    def generate(self, program):
        helpers, globals_, main_stmts = _split_program(program)
        self.scan_types(helpers, globals_, main_stmts)
        out = ["<?php"]
        for stmt in globals_:
            out += self.stmt(stmt, 0)
        for fn in helpers:
            out += self.stmt_Function(fn, 0)
            out.append("")
        out += self.lines(main_stmts, 0)
        return "\n".join(out).rstrip() + "\n"

    def var_name(self, name):
        return f"${name}"

    def stmt_VarDecl(self, node, depth):
        self.note_type(node.name, node.type_hint, node.init)
        if node.init is None:
            if node.name in self.declared:
                return []
            self.declared.add(node.name)
            default = {"int": "0", "float": "0.0", "str": '""',
                       "bool": "false", "list": "[]"}.get(node.type_hint, "null")
            return [self.pad(depth, f"${node.name} = {default};")]
        self.declared.add(node.name)
        return [self.pad(depth, f"${node.name} = {self.expr(node.init)};")]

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
        return [self.pad(depth, f"echo {text};")]

    def print_call(self, args):
        return "echo " + " . ".join(self.expr(a) for a in args)

    def len_expr(self, arg):
        return f"count({self.expr(arg)})"

    def str_call(self, args):
        return f"(string)({self.expr(args[0])})" if args else '""'

    def abs_call(self, arg):
        return f"abs({self.expr(arg)})"

    def minmax_call(self, name, args):
        return f"{name}({self.expr(args[0])}, {self.expr(args[1])})"

    def binop(self, node, parent_prec=0):
        if node.op == "+" and (_infer_type(node.left, self.types) == "str"
                                or _infer_type(node.right, self.types) == "str"):
            prec = 9
            text = f"{self.expr(node.left, prec)} . {self.expr(node.right, prec + 1)}"
            return f"({text})" if prec < parent_prec else text
        if node.op == "//":
            return f"intdiv({self.expr(node.left)}, {self.expr(node.right)})"
        return super().binop(node, parent_prec)

    def call(self, node):
        if isinstance(node.func, ir.Name) and node.func.id not in (
                "len", "print", "str", "int", "float", "abs", "min", "max"):
            args = ", ".join(self.expr(a) for a in node.args)
            return f"{node.func.id}({args})"
        return super().call(node)

    def stmt_ForEach(self, node, depth):
        header = f"foreach ({self.expr(node.iterable)} as ${node.var}) {{"
        return [self.pad(depth, header)] + self.lines(node.body, depth + 1) + \
            [self.pad(depth, "}")]

    def stmt_ForRange(self, node, depth):
        step_val = _literal_number(node.step)
        if node.step is None or step_val == 1:
            step_text, cmp_op = f"${node.var}++", "<"
        elif step_val == -1:
            step_text, cmp_op = f"${node.var}--", ">"
        elif step_val is not None and step_val > 0:
            step_text, cmp_op = f"${node.var} += {step_val}", "<"
        elif step_val is not None:
            step_text, cmp_op = f"${node.var} -= {-step_val}", ">"
        else:
            step_text, cmp_op = f"${node.var} += {self.expr(node.step)}", "<"
        header = (f"for (${node.var} = {self.expr(node.start)}; "
                  f"${node.var} {cmp_op} {self.expr(node.stop)}; "
                  f"{step_text}) {{")
        return [self.pad(depth, header)] + self.lines(node.body, depth + 1) + \
            [self.pad(depth, "}")]

    def function_header(self, node, ret_text, params_text):
        return f"function {node.name}({params_text}) {{"

    def stmt_Function(self, node, depth):
        saved = self.declared
        self.declared = set(p[0] for p in node.params)
        params = []
        for name, hint, default in node.params:
            text = f"${name}"
            if default is not None:
                text += f" = {self.expr(default)}"
            params.append(text)
        out = [self.pad(depth, f"function {node.name}({', '.join(params)}) {{")]
        out += self.lines(node.body, depth + 1)
        out.append(self.pad(depth, "}"))
        self.declared = saved
        return out


# ---------------------------------------------------------------------- Ruby
class RubyGen(BaseGen):
    lang = "ruby"

    def generate(self, program):
        helpers, globals_, main_stmts = _split_program(program)
        out = []
        for stmt in globals_:
            out += self.stmt(stmt, 0)
        for fn in helpers:
            out += self.stmt_Function(fn, 0)
            out.append("")
        out += self.lines(main_stmts, 0)
        return "\n".join(out).rstrip() + "\n" if out else ""

    def literal(self, value):
        if isinstance(value, bool):
            return "true" if value else "false"
        if value is None:
            return "nil"
        if isinstance(value, str):
            return json.dumps(value, ensure_ascii=False)
        return repr(value)

    def op_text(self, op):
        return {"&&": "and", "||": "or", "!": "not "}.get(op, op)

    def binop(self, node, parent_prec=0):
        if node.op == "//":
            node = ir.BinOp("/", node.left, node.right)
        return super().binop(node, parent_prec)

    def unary(self, node):
        if node.op.endswith(("pre", "post")):
            sign = "+=" if node.op.startswith("++") else "-="
            return f"{self.expr(node.operand)} {sign} 1"
        if node.op == "!":
            return f"not {self.expr(node.operand, 3)}"
        return super().unary(node)

    def call(self, node):
        if isinstance(node.func, ir.Name):
            name = node.func.id
            if name == "len" and node.args:
                return f"{self.expr(node.args[0], 12)}.length"
            if name == "print":
                return "puts " + ", ".join(self.expr(a) for a in node.args)
            if name == "str":
                return f"({self.expr(node.args[0])}).to_s" if node.args else '""'
            if name == "int" and node.args:
                return f"({self.expr(node.args[0])}).to_i"
            if name == "float" and node.args:
                return f"({self.expr(node.args[0])}).to_f"
            if name == "abs" and node.args:
                return f"({self.expr(node.args[0])}).abs"
            if name in ("min", "max") and len(node.args) == 2:
                return (f"[{self.expr(node.args[0])}, "
                        f"{self.expr(node.args[1])}].{name}")
        return super().call(node)

    def _block(self, stmts, depth):
        lines = self.lines(stmts, depth)
        return lines if lines else [self.pad(depth, "# pass")]

    def stmt_Comment(self, node, depth):
        return [self.pad(depth, f"# {node.text}".rstrip())]

    def stmt_VarDecl(self, node, depth):
        self.note_type(node.name, node.type_hint, node.init)
        if node.init is None:
            default = {"int": "0", "float": "0.0", "str": '""',
                       "bool": "false", "list": "[]"}.get(node.type_hint, "nil")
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
        if len(expanded) > 1 and (glued or any(
                isinstance(a, ir.Literal) and isinstance(a.value, str)
                and a.value.endswith(("=", ":")) for a in expanded)):
            parts = []
            for arg in expanded:
                if isinstance(arg, ir.Literal) and isinstance(arg.value, str):
                    parts.append(arg.value.replace("\\", "\\\\")
                                 .replace('"', '\\"').replace("\n", "\\n"))
                else:
                    parts.append("#{" + self.expr(arg) + "}")
            return [self.pad(depth, 'puts "' + "".join(parts) + '"')]
        args = ", ".join(self.expr(a) for a in node.args)
        return [self.pad(depth, f"puts {args}".rstrip())]

    def stmt_If(self, node, depth):
        out = [self.pad(depth, f"if {self.expr(node.cond)}")]
        out += self._block(node.body, depth + 1)
        if node.orelse:
            if len(node.orelse) == 1 and isinstance(node.orelse[0], ir.If):
                inner = self.stmt_If(node.orelse[0], depth)
                inner[0] = self.pad(depth, "els" + inner[0].strip())
                out += inner
                return out
            out.append(self.pad(depth, "else"))
            out += self._block(node.orelse, depth + 1)
        out.append(self.pad(depth, "end"))
        return out

    def stmt_While(self, node, depth):
        return [self.pad(depth, f"while {self.expr(node.cond)}")] + \
            self._block(node.body, depth + 1) + [self.pad(depth, "end")]

    def stmt_ForRange(self, node, depth):
        step_val = _literal_number(node.step)
        if node.step is None or step_val == 1:
            header = (f"for {node.var} in {self.expr(node.start)}..."
                      f"{self.expr(node.stop)}")
            return [self.pad(depth, header)] + \
                self._block(node.body, depth + 1) + [self.pad(depth, "end")]
        out = [self.pad(depth, f"{node.var} = {self.expr(node.start)}")]
        cmp_op = ">" if (step_val is not None and step_val < 0) else "<"
        out.append(self.pad(depth, f"while {node.var} {cmp_op} "
                                   f"{self.expr(node.stop)}"))
        out += self.lines(node.body, depth + 1)
        out.append(self.pad(depth + 1, f"{node.var} += "
                                       f"{self.expr(node.step)}"))
        out.append(self.pad(depth, "end"))
        return out

    def stmt_ForEach(self, node, depth):
        header = f"for {node.var} in {self.expr(node.iterable)}"
        return [self.pad(depth, header)] + \
            self._block(node.body, depth + 1) + [self.pad(depth, "end")]

    def stmt_For(self, node, depth):
        out = []
        if node.init is not None:
            out += self.stmt(node.init, depth) \
                if not isinstance(node.init, list) \
                else self.lines(node.init, depth)
        cond = self.expr(node.cond) if node.cond is not None else "true"
        out.append(self.pad(depth, f"while {cond}"))
        out += self.lines(node.body, depth + 1)
        if node.step is not None:
            out += self.stmt(node.step, depth + 1)
        out.append(self.pad(depth, "end"))
        return out

    def stmt_Function(self, node, depth):
        params = ", ".join(
            name if default is None else f"{name} = {self.expr(default)}"
            for name, _hint, default in node.params)
        header = f"def {node.name}({params})" if params else f"def {node.name}"
        out = [self.pad(depth, header)]
        out += self._block(node.body, depth + 1)
        out.append(self.pad(depth, "end"))
        return out

    def stmt_Return(self, node, depth):
        if node.value is None:
            return [self.pad(depth, "return")]
        return [self.pad(depth, f"return {self.expr(node.value)}")]

    def stmt_Break(self, node, depth):
        return [self.pad(depth, "break")]

    def stmt_Continue(self, node, depth):
        return [self.pad(depth, "next")]


GENERATORS_MORE = {
    "cpp": CppGen, "java": JavaGen, "csharp": CSharpGen, "go": GoGen,
    "rust": RustGen, "typescript": TypeScriptGen, "php": PhpGen,
    "ruby": RubyGen,
}


# -------------------------------------------------------------------- Kotlin
class KotlinGen(BraceGen):
    lang = "kotlin"
    type_text = {"int": "Int", "float": "Double", "str": "String",
                 "bool": "Boolean", "void": "Unit"}
    list_type = "List<{elem}>"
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
        out.append("fun main() {")
        out += self.lines(main_stmts, 1)
        out.append("}")
        return "\n".join(out).rstrip() + "\n"

    def stmt_VarDecl(self, node, depth):
        inferred = self.note_type(node.name, node.type_hint, node.init)
        if node.name in self.declared:
            if node.init is None:
                return []
            return [self.pad(depth, f"{node.name} = {self.expr(node.init)}")]
        self.declared.add(node.name)
        if node.init is None:
            type_text = self.type_name(inferred, None, node.name)
            default = self.default_value(inferred)
            return [self.pad(depth, f"var {node.name}: {type_text} = {default}")]
        return [self.pad(depth, f"var {node.name} = {self.expr(node.init)}")]

    def stmt_Assign(self, node, depth):
        return [self.pad(depth, f"{self.expr(node.target)} {node.op} "
                                f"{self.expr(node.value)}")]

    def stmt_ExprStmt(self, node, depth):
        return [self.pad(depth, self.expr(node.expr))]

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
                    parts.append("${" + self.expr(arg) + "}")
            return [self.pad(depth, 'println("' + "".join(parts) + '")')]
        args = " + \" \" + ".join(self.expr(a, 9) for a in node.args) \
            if len(node.args) > 1 else \
            (self.expr(node.args[0]) if node.args else '""')
        return [self.pad(depth, f"println({args})")]

    def print_call(self, args):
        return "println(" + ", ".join(self.expr(a) for a in args) + ")"

    def len_expr(self, arg):
        return f"{self.expr(arg, 12)}.size"

    def list_lit(self, node):
        return "listOf(" + ", ".join(self.expr(i) for i in node.items) + ")"

    def stmt_ForRange(self, node, depth):
        step_val = _literal_number(node.step)
        if node.step is None or step_val == 1:
            header = (f"for ({node.var} in {self.expr(node.start)} until "
                      f"{self.expr(node.stop)}) {{")
        elif step_val is not None and step_val > 0:
            header = (f"for ({node.var} in {self.expr(node.start)} until "
                      f"{self.expr(node.stop)} step {step_val}) {{")
        elif step_val is not None:
            header = (f"for ({node.var} in {self.expr(node.start)} downTo "
                      f"{self.expr(node.stop)} + 1 step {-step_val}) {{")
        else:
            header = (f"for ({node.var} in {self.expr(node.start)} until "
                      f"{self.expr(node.stop)} step {self.expr(node.step)}) {{")
        return [self.pad(depth, header)] + self.lines(node.body, depth + 1) + \
            [self.pad(depth, "}")]

    def function_header(self, node, ret_text, params_text):
        suffix = f": {ret_text}" if ret_text != "Unit" else ""
        return f"fun {node.name}({params_text}){suffix} {{"

    def stmt_Function(self, node, depth):
        saved = self.declared
        self.declared = set(p[0] for p in node.params)
        for name, hint, default in node.params:
            self.types[name] = hint or _infer_type(default, self.types) or "int"
        ret = node.return_type or self._infer_return(node.body) or "void"
        ret_text = self.type_text.get(ret, "Int")
        params = []
        for name, hint, default in node.params:
            ptype = self.type_name(hint or self.types.get(name), default, name)
            text = f"{name}: {ptype}"
            if default is not None:
                text += f" = {self.expr(default)}"
            params.append(text)
        out = [self.pad(depth, self.function_header(
            node, ret_text, ", ".join(params)))]
        out += self.lines(node.body, depth + 1)
        out.append(self.pad(depth, "}"))
        self.declared = saved
        return out

    def stmt_Return(self, node, depth):
        if node.value is None:
            return [self.pad(depth, "return")]
        return [self.pad(depth, f"return {self.expr(node.value)}")]

    def stmt_Break(self, node, depth):
        return [self.pad(depth, "break")]

    def stmt_Continue(self, node, depth):
        return [self.pad(depth, "continue")]

    def ternary(self, node, parent_prec=0):
        # Kotlin/Scala have no ?: operator; if is an expression.
        return (f"(if ({self.expr(node.cond)}) {self.expr(node.then)} "
                f"else {self.expr(node.otherwise)})")


# --------------------------------------------------------------------- Swift
class SwiftGen(KotlinGen):
    lang = "swift"
    type_text = {"int": "Int", "float": "Double", "str": "String",
                 "bool": "Bool", "void": "Void"}
    list_type = "[{elem}]"
    foreach_template = "for {var} in {iterable} {{"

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

    def stmt_Print(self, node, depth):
        expanded = self.flatten_concat(node.args)
        glued = len(expanded) != len(node.args)
        if len(expanded) > 1 and glued:
            parts = []
            for arg in expanded:
                if isinstance(arg, ir.Literal) and isinstance(arg.value, str):
                    parts.append(arg.value.replace("\\", "\\\\")
                                 .replace('"', '\\"').replace("\n", "\\n"))
                else:
                    parts.append("\\(" + self.expr(arg) + ")")
            return [self.pad(depth, 'print("' + "".join(parts) + '")')]
        args = ", ".join(self.expr(a) for a in node.args)
        return [self.pad(depth, f"print({args})")]

    def print_call(self, args):
        return "print(" + ", ".join(self.expr(a) for a in args) + ")"

    def len_expr(self, arg):
        return f"{self.expr(arg, 12)}.count"

    def list_lit(self, node):
        return "[" + ", ".join(self.expr(i) for i in node.items) + "]"

    def stmt_If(self, node, depth):
        out = [self.pad(depth, f"if {self.expr(node.cond)} {{")]
        out += self.lines(node.body, depth + 1)
        if node.orelse:
            if len(node.orelse) == 1 and isinstance(node.orelse[0], ir.If):
                inner = self.stmt_If(node.orelse[0], depth)
                out.append(self.pad(depth, "} else " + inner[0].strip()))
                out += inner[1:]
                return out
            out.append(self.pad(depth, "} else {"))
            out += self.lines(node.orelse, depth + 1)
        out.append(self.pad(depth, "}"))
        return out

    def stmt_While(self, node, depth):
        return [self.pad(depth, f"while {self.expr(node.cond)} {{")] + \
            self.lines(node.body, depth + 1) + [self.pad(depth, "}")]

    def stmt_ForRange(self, node, depth):
        step_val = _literal_number(node.step)
        if node.step is None or step_val == 1:
            header = (f"for {node.var} in {self.expr(node.start)}..<"
                      f"{self.expr(node.stop)} {{")
            return [self.pad(depth, header)] + \
                self.lines(node.body, depth + 1) + [self.pad(depth, "}")]
        return BraceGen.stmt_ForRange(self, node, depth)

    def ternary(self, node, parent_prec=0):
        return BraceGen.ternary(self, node, parent_prec)

    def function_header(self, node, ret_text, params_text):
        suffix = f" -> {ret_text}" if ret_text != "Void" else ""
        return f"func {node.name}({params_text}){suffix} {{"


# ---------------------------------------------------------------------- Dart
class DartGen(BraceGen):
    lang = "dart"
    type_text = {"int": "int", "float": "double", "str": "String",
                 "bool": "bool", "void": "void"}
    list_type = "List<{elem}>"
    foreach_template = "for (var {var} in {iterable}) {{"

    def generate(self, program):
        helpers, globals_, main_stmts = _split_program(program)
        self.scan_types(helpers, globals_, main_stmts)
        out = []
        for stmt in globals_:
            out += self.stmt(stmt, 0)
        for fn in helpers:
            out += self.stmt_Function(fn, 0)
            out.append("")
        out.append("void main() {")
        out += self.lines(main_stmts, 1)
        out.append("}")
        return "\n".join(out).rstrip() + "\n"

    def print_call(self, args):
        expanded = self.flatten_concat(args)
        glued = len(expanded) != len(args)
        if len(expanded) > 1 and glued:
            parts = []
            for arg in expanded:
                if isinstance(arg, ir.Literal) and isinstance(arg.value, str):
                    parts.append(arg.value.replace("\\", "\\\\")
                                 .replace('"', '\\"').replace("$", "\\$")
                                 .replace("\n", "\\n"))
                else:
                    parts.append("${" + self.expr(arg) + "}")
            return 'print("' + "".join(parts) + '")'
        if len(args) > 1:
            joined = ' + " " + '.join(
                f"({self.expr(a)}).toString()" if not (
                    isinstance(a, ir.Literal) and isinstance(a.value, str))
                else self.expr(a) for a in args)
            return f"print({joined})"
        return "print(" + (self.expr(args[0]) if args else '""') + ")"

    def len_expr(self, arg):
        return f"{self.expr(arg, 12)}.length"

    def str_call(self, args):
        return f"({self.expr(args[0])}).toString()" if args else '""'

    def abs_call(self, arg):
        return f"({self.expr(arg)}).abs()"

    def power(self, node):
        self.warn("** needs dart:math pow() in Dart")
        return f"pow({self.expr(node.left)}, {self.expr(node.right)})"


# --------------------------------------------------------------------- Scala
class ScalaGen(KotlinGen):
    lang = "scala"
    type_text = {"int": "Int", "float": "Double", "str": "String",
                 "bool": "Boolean", "void": "Unit"}
    list_type = "List[{elem}]"
    foreach_template = "for ({var} <- {iterable}) {{"

    def generate(self, program):
        helpers, globals_, main_stmts = _split_program(program)
        self.scan_types(helpers, globals_, main_stmts)
        out = ["object Main {"]
        for stmt in globals_:
            out += self.stmt(stmt, 1)
        for fn in helpers:
            out += self.stmt_Function(fn, 1)
        out.append(self.pad(1, "def main(args: Array[String]): Unit = {"))
        out += self.lines(main_stmts, 2)
        out.append(self.pad(1, "}"))
        out.append("}")
        return "\n".join(out).rstrip() + "\n"

    def list_lit(self, node):
        return "List(" + ", ".join(self.expr(i) for i in node.items) + ")"

    def stmt_ForRange(self, node, depth):
        step_val = _literal_number(node.step)
        if node.step is None or step_val == 1:
            header = (f"for ({node.var} <- {self.expr(node.start)} until "
                      f"{self.expr(node.stop)}) {{")
        elif step_val is not None and step_val > 0:
            header = (f"for ({node.var} <- {self.expr(node.start)} until "
                      f"{self.expr(node.stop)} by {step_val}) {{")
        elif step_val is not None:
            header = (f"for ({node.var} <- {self.expr(node.start)} to "
                      f"{self.expr(node.stop)} + 1 by {step_val}) {{")
        else:
            header = (f"for ({node.var} <- {self.expr(node.start)} until "
                      f"{self.expr(node.stop)} by {self.expr(node.step)}) {{")
        return [self.pad(depth, header)] + self.lines(node.body, depth + 1) + \
            [self.pad(depth, "}")]

    def function_header(self, node, ret_text, params_text):
        return f"def {node.name}({params_text}): {ret_text} = {{"


GENERATORS_MORE.update({
    "kotlin": KotlinGen, "swift": SwiftGen, "dart": DartGen,
    "scala": ScalaGen,
})


# ------------------------------------------------------------------- B language
class BGen(BraceGen):
    """B (C's predecessor): typeless, auto/extrn, *n escapes."""

    lang = "b"
    type_text = {"int": "", "float": "", "str": "", "bool": "", "void": ""}

    def generate(self, program):
        helpers, globals_, main_stmts = _split_program(program)
        self.scan_types(helpers, globals_, main_stmts)
        out = []
        if globals_:
            self.warn("global variables moved into main() in B; "
                      "helper functions cannot see them")
            main_stmts = globals_ + main_stmts
        for fn in helpers:
            out += self.stmt_Function(fn, 0)
            out.append("")
        out.append("main() {")
        out.append(self.pad(1, "extrn printf;"))
        out += self.lines(main_stmts, 1)
        out.append("}")
        return "\n".join(out).rstrip() + "\n"

    def stmt_Comment(self, node, depth):
        return [self.pad(depth, f"/* {node.text} */".rstrip())]

    def literal(self, value):
        if isinstance(value, bool):
            return "1" if value else "0"
        if value is None:
            return "0"
        if isinstance(value, str):
            text = value.replace("*", "**").replace("\n", "*n") \
                        .replace("\t", "*t").replace('"', '*"')
            return f'"{text}"'
        if isinstance(value, float):
            self.warn("B has no floating point; float literal truncated")
            return str(int(value))
        return repr(value)

    def stmt_VarDecl(self, node, depth):
        self.note_type(node.name, node.type_hint, node.init)
        if node.name in self.declared:
            if node.init is None:
                return []
            return [self.pad(depth, f"{node.name} = {self.expr(node.init)};")]
        self.declared.add(node.name)
        if isinstance(node.init, ir.ListLit):
            lines = [self.pad(depth, f"auto {node.name}[{len(node.init.items)}];")]
            for i, item in enumerate(node.init.items):
                lines.append(self.pad(
                    depth, f"{node.name}[{i}] = {self.expr(item)};"))
            return lines
        if node.init is None:
            return [self.pad(depth, f"auto {node.name};")]
        return [self.pad(depth, f"auto {node.name};"),
                self.pad(depth, f"{node.name} = {self.expr(node.init)};")]

    def stmt_Print(self, node, depth):
        fmt_parts, values = [], []
        expanded = self.flatten_concat(node.args)
        glued = len(expanded) != len(node.args)
        for i, arg in enumerate(expanded):
            if i and not glued:
                fmt_parts.append(" ")
            if isinstance(arg, ir.Literal) and isinstance(arg.value, str):
                fmt_parts.append(arg.value.replace("%", "%%"))
            else:
                t = _infer_type(arg, self.types)
                fmt_parts.append("%s" if t == "str" else "%d")
                values.append(self.expr(arg))
        fmt = "".join(fmt_parts) + "*n"
        if values:
            return [self.pad(depth, f'printf("{fmt}", ' +
                             ", ".join(values) + ");")]
        return [self.pad(depth, f'printf("{fmt}");')]

    def print_call(self, args):
        return self.stmt_Print(ir.Print(args), 0)[0].strip().rstrip(";")

    def len_expr(self, arg):
        self.warn("B has no length operator; len() approximated")
        return f"len({self.expr(arg)})"

    def stmt_ForRange(self, node, depth):
        out = [self.pad(depth, f"auto {node.var};"),
               self.pad(depth, f"{node.var} = {self.expr(node.start)};")]
        cmp_op = ">" if (node.step is not None and
                         (_literal_number(node.step) or 1) < 0) else "<"
        out.append(self.pad(depth, f"while ({node.var} {cmp_op} "
                                   f"{self.expr(node.stop)}) {{"))
        out += self.lines(node.body, depth + 1)
        step = node.step or ir.Literal(1)
        out.append(self.pad(depth + 1, f"{node.var} = {node.var} + "
                                       f"{self.expr(step)};"))
        out.append(self.pad(depth, "}"))
        return out

    def stmt_ForEach(self, node, depth):
        self.warn("for-each approximated with an index loop in B; "
                  "array length is not tracked")
        out = [self.pad(depth, "auto _i;"),
               self.pad(depth, "_i = 0;"),
               self.pad(depth, "while (_i < 100) {"),
               self.pad(depth + 1, f"auto {node.var};"),
               self.pad(depth + 1, f"{node.var} = "
                                   f"{self.expr(node.iterable)}[_i];")]
        out += self.lines(node.body, depth + 1)
        out.append(self.pad(depth + 1, "_i = _i + 1;"))
        out.append(self.pad(depth, "}"))
        return out

    def function_header(self, node, ret_text, params_text):
        return f"{node.name}({params_text}) {{"

    def stmt_Function(self, node, depth):
        saved = self.declared
        self.declared = set(p[0] for p in node.params)
        params = ", ".join(name for name, _h, _d in node.params)
        out = [self.pad(depth, f"{node.name}({params}) {{")]
        out += self.lines(node.body, depth + 1)
        out.append(self.pad(depth, "}"))
        self.declared = saved
        return out


GENERATORS_MORE["b"] = BGen
