"""Python front end: stdlib ``ast`` -> LangBridge IR."""
from __future__ import annotations

import ast
import io
import tokenize as pytokenize

from . import ir
from .ir import ConversionError

_BINOPS = {
    ast.Add: "+", ast.Sub: "-", ast.Mult: "*", ast.Div: "/",
    ast.FloorDiv: "//", ast.Mod: "%", ast.Pow: "**",
    ast.BitAnd: "&", ast.BitOr: "|", ast.BitXor: "^",
    ast.LShift: "<<", ast.RShift: ">>",
}
_CMPOPS = {ast.Eq: "==", ast.NotEq: "!=", ast.Lt: "<", ast.LtE: "<=",
           ast.Gt: ">", ast.GtE: ">="}
_TYPE_NAMES = {"int": "int", "float": "float", "str": "str", "bool": "bool",
               "list": "list", "None": "void"}


class PyFront:
    def __init__(self, src: str):
        self.src = src
        self.warnings: list[str] = []
        try:
            self.tree = ast.parse(src)
        except SyntaxError as exc:
            raise ConversionError(f"line {exc.lineno}: {exc.msg}") from exc
        self.comments = self._extract_comments(src)

    @staticmethod
    def _extract_comments(src: str) -> list[tuple[int, str]]:
        out = []
        try:
            for tok in pytokenize.generate_tokens(io.StringIO(src).readline):
                if tok.type == pytokenize.COMMENT:
                    out.append((tok.start[0], tok.string.lstrip("#").strip()))
        except (pytokenize.TokenError, SyntaxError):
            pass
        return out

    def parse(self) -> ir.Program:
        body = self.convert_body(self.tree.body, 0, 10 ** 9)
        return ir.Program(body)

    def convert_body(self, stmts, start_line, end_line) -> list:
        out = []
        prev_end = start_line
        for stmt in stmts:
            for line, text in self.comments:
                if prev_end < line < stmt.lineno:
                    out.append(ir.Comment(text))
            out.extend(self.convert_stmt(stmt))
            prev_end = getattr(stmt, "end_lineno", stmt.lineno) or stmt.lineno
        for line, text in self.comments:
            if prev_end < line <= end_line:
                out.append(ir.Comment(text))
        return out

    # ------------------------------------------------------------ statements
    def convert_stmt(self, node) -> list:
        if isinstance(node, ast.FunctionDef):
            params = []
            defaults = [None] * (len(node.args.args) - len(node.args.defaults)) \
                + list(node.args.defaults)
            for arg, default in zip(node.args.args, defaults):
                params.append((arg.arg, self._annotation(arg.annotation),
                               self.convert_expr(default) if default else None))
            ret = self._annotation(node.returns)
            body = self.convert_body(node.body, node.lineno,
                                     node.end_lineno or node.lineno)
            # drop a leading docstring
            if body and isinstance(node.body[0], ast.Expr) \
                    and isinstance(node.body[0].value, ast.Constant) \
                    and isinstance(node.body[0].value.value, str):
                body = body[1:]
            return [ir.Function(node.name, params, body, ret)]
        if isinstance(node, ast.Return):
            return [ir.Return(self.convert_expr(node.value) if node.value else None)]
        if isinstance(node, ast.Assign):
            if len(node.targets) != 1:
                self.warnings.append("chained assignment simplified to first target")
            target = self.convert_expr(node.targets[0])
            value = self.convert_expr(node.value)
            if isinstance(target, ir.Name):
                return [ir.VarDecl(target.id, value, None)]
            return [ir.Assign(target, value, "=")]
        if isinstance(node, ast.AnnAssign):
            target = self.convert_expr(node.target)
            value = self.convert_expr(node.value) if node.value else None
            if isinstance(target, ir.Name):
                return [ir.VarDecl(target.id, value, self._annotation(node.annotation))]
            return [ir.Assign(target, value, "=")]
        if isinstance(node, ast.AugAssign):
            op = _BINOPS.get(type(node.op), "+") + "="
            return [ir.Assign(self.convert_expr(node.target),
                              self.convert_expr(node.value), op)]
        if isinstance(node, ast.If):
            body = self.convert_body(node.body, node.lineno, node.end_lineno or 0)
            orelse = self.convert_body(node.orelse, node.lineno,
                                       node.end_lineno or 0) if node.orelse else []
            return [ir.If(self.convert_expr(node.test), body, orelse)]
        if isinstance(node, ast.While):
            if node.orelse:
                self.warnings.append("while...else: else clause dropped")
            return [ir.While(self.convert_expr(node.test),
                             self.convert_body(node.body, node.lineno,
                                               node.end_lineno or 0))]
        if isinstance(node, ast.For):
            return [self.convert_for(node)]
        if isinstance(node, ast.Expr):
            value = node.value
            if isinstance(value, ast.Constant) and isinstance(value.value, str):
                return [ir.Comment(value.value.strip().splitlines()[0]
                                   if value.value.strip() else "")]
            expr = self.convert_expr(value)
            if isinstance(expr, ir.Call) and isinstance(expr.func, ir.Name) \
                    and expr.func.id == "print":
                return [ir.Print(expr.args)]
            return [ir.ExprStmt(expr)]
        if isinstance(node, ast.Break):
            return [ir.Break()]
        if isinstance(node, ast.Continue):
            return [ir.Continue()]
        if isinstance(node, ast.Pass):
            return []
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            self.warnings.append("import statement dropped")
            return []
        if isinstance(node, ast.ClassDef):
            raise ConversionError(
                f"line {node.lineno}: classes are not in the supported subset")
        self.warnings.append(
            f"line {node.lineno}: unsupported statement {type(node).__name__} dropped")
        return []

    def convert_for(self, node: ast.For):
        body = self.convert_body(node.body, node.lineno, node.end_lineno or 0)
        if not isinstance(node.target, ast.Name):
            raise ConversionError(f"line {node.lineno}: unsupported for-loop target")
        var = node.target.id
        it = node.iter
        if isinstance(it, ast.Call) and isinstance(it.func, ast.Name) \
                and it.func.id == "range" and 1 <= len(it.args) <= 3:
            args = [self.convert_expr(a) for a in it.args]
            if len(args) == 1:
                start, stop, step = ir.Literal(0), args[0], None
            elif len(args) == 2:
                start, stop, step = args[0], args[1], None
            else:
                start, stop, step = args
            return ir.ForRange(var, start, stop, step, body)
        return ir.ForEach(var, self.convert_expr(it), body)

    def _annotation(self, node):
        if node is None:
            return None
        if isinstance(node, ast.Name):
            return _TYPE_NAMES.get(node.id)
        if isinstance(node, ast.Constant) and node.value is None:
            return "void"
        return None

    # ------------------------------------------------------------ expressions
    def convert_expr(self, node):
        if node is None:
            return None
        if isinstance(node, ast.Constant):
            if isinstance(node.value, (int, float, str, bool)) or node.value is None:
                return ir.Literal(node.value)
            self.warnings.append(f"unsupported literal {node.value!r}")
            return ir.Literal(str(node.value))
        if isinstance(node, ast.Name):
            return ir.Name(node.id)
        if isinstance(node, ast.BinOp):
            op = _BINOPS.get(type(node.op))
            if op is None:
                raise ConversionError(f"line {node.lineno}: unsupported operator")
            return ir.BinOp(op, self.convert_expr(node.left),
                            self.convert_expr(node.right))
        if isinstance(node, ast.UnaryOp):
            op = {ast.USub: "-", ast.UAdd: "+", ast.Not: "!",
                  ast.Invert: "~"}.get(type(node.op))
            if op is None:
                raise ConversionError(f"line {node.lineno}: unsupported unary operator")
            return ir.UnaryOp(op, self.convert_expr(node.operand))
        if isinstance(node, ast.BoolOp):
            op = "&&" if isinstance(node.op, ast.And) else "||"
            expr = self.convert_expr(node.values[0])
            for value in node.values[1:]:
                expr = ir.BinOp(op, expr, self.convert_expr(value))
            return expr
        if isinstance(node, ast.Compare):
            parts, left = [], node.left
            for op_node, comparator in zip(node.ops, node.comparators):
                op = _CMPOPS.get(type(op_node))
                if op is None:
                    self.warnings.append(
                        f"line {node.lineno}: comparison {type(op_node).__name__} "
                        "approximated as ==")
                    op = "=="
                parts.append(ir.BinOp(op, self.convert_expr(left),
                                      self.convert_expr(comparator)))
                left = comparator
            expr = parts[0]
            for part in parts[1:]:
                expr = ir.BinOp("&&", expr, part)
            return expr
        if isinstance(node, ast.Call):
            if node.keywords:
                self.warnings.append(
                    f"line {node.lineno}: keyword arguments dropped")
            return ir.Call(self.convert_expr(node.func),
                           [self.convert_expr(a) for a in node.args])
        if isinstance(node, ast.Attribute):
            return ir.Member(self.convert_expr(node.value), node.attr)
        if isinstance(node, ast.Subscript):
            return ir.Index(self.convert_expr(node.value),
                            self.convert_expr(node.slice))
        if isinstance(node, (ast.List, ast.Tuple)):
            return ir.ListLit([self.convert_expr(e) for e in node.elts])
        if isinstance(node, ast.IfExp):
            return ir.Ternary(self.convert_expr(node.test),
                              self.convert_expr(node.body),
                              self.convert_expr(node.orelse))
        if isinstance(node, ast.JoinedStr):  # f-string -> concatenation
            expr = None
            for value in node.values:
                if isinstance(value, ast.Constant):
                    piece = ir.Literal(str(value.value))
                elif isinstance(value, ast.FormattedValue):
                    piece = self.convert_expr(value.value)
                else:
                    continue
                if isinstance(piece, ir.Literal) and piece.value == "":
                    continue
                expr = piece if expr is None else ir.BinOp("+", expr, piece)
            return expr if expr is not None else ir.Literal("")
        if isinstance(node, ast.Starred):
            return self.convert_expr(node.value)
        raise ConversionError(
            f"line {getattr(node, 'lineno', '?')}: unsupported expression "
            f"{type(node).__name__}")


def parse_python(src: str):
    front = PyFront(src)
    return front.parse(), front.warnings
