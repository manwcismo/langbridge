"""x86-64 NASM assembly subset + raw machine-code subset.

IR -> assembly generates a complete Linux program (``_start``, syscalls,
no libc) for the teaching subset: integer/string variables, arithmetic,
if/while/for, functions with recursion, printing integers and strings,
fixed-size arrays.  Assembly -> IR parses that same subset (plus simple
hand-written straight-line / loop code) back into structured IR.

Binary target is raw x86-64 machine code for the same instruction subset,
shown as a hex dump in text contexts (the CLI writes raw bytes to ``.bin``
files).  Binary source is disassembled; only the simple instruction subset
(mov/add/sub/cmp/conditional jumps/ret and friends) is lifted to IR.
Arbitrary binaries cannot be turned back into high-level code, and this
module does not pretend otherwise.
"""

from __future__ import annotations

import re
import struct

from . import ir
from .generate import _infer_type, _literal_number
from .ir import ConversionError

ARG_REGS = ["rdi", "rsi", "rdx", "rcx", "r8", "r9"]

PRINT_ROUTINES = """\
; --- runtime: print helpers (write syscall, no libc) ---
print_str:              ; rdi = NUL-terminated string
    push rbx
    mov rbx, rdi
    xor rcx, rcx
print_str_len:
    mov al, [rbx + rcx]
    cmp al, 0
    je print_str_write
    inc rcx
    jmp print_str_len
print_str_write:
    mov rdx, rcx
    mov rsi, rbx
    mov rdi, 1
    mov rax, 1
    syscall
    pop rbx
    ret
print_int:              ; rdi = signed integer
    push rbx
    sub rsp, 40
    lea rbx, [rsp + 39]
    mov rax, rdi
    cmp rax, 0
    jge print_int_digits
    neg rax
print_int_digits:
    mov rcx, 10
    xor rdx, rdx
    div rcx
    add dl, 48
    mov [rbx], dl
    dec rbx
    cmp rax, 0
    jne print_int_digits
    cmp rdi, 0
    jge print_int_write
    mov byte [rbx], 45
    dec rbx
print_int_write:
    lea rsi, [rbx + 1]
    lea rdx, [rsp + 39]
    sub rdx, rbx
    mov rdi, 1
    mov rax, 1
    syscall
    add rsp, 40
    pop rbx
    ret
str_len:                ; rdi = string, returns length in rax
    xor rax, rax
str_len_loop:
    mov cl, [rdi + rax]
    cmp cl, 0
    je str_len_done
    inc rax
    jmp str_len_loop
str_len_done:
    ret
print_newline:
    push rdi
    lea rdi, [rel str_newline]
    call print_str
    pop rdi
    ret
print_space:
    push rdi
    lea rdi, [rel str_space]
    call print_str
    pop rdi
    ret
"""


def _collect_locals(stmts, into):
    for stmt in stmts:
        if isinstance(stmt, ir.VarDecl):
            into.setdefault(stmt.name, stmt)
        elif isinstance(stmt, ir.ForRange):
            into.setdefault(stmt.var, None)
            _collect_locals(stmt.body, into)
        elif isinstance(stmt, ir.ForEach):
            into.setdefault(stmt.var, None)
            _collect_locals(stmt.body, into)
        elif isinstance(stmt, ir.For):
            if isinstance(stmt.init, ir.VarDecl):
                into.setdefault(stmt.init.name, stmt.init)
            _collect_locals(stmt.body, into)
        elif isinstance(stmt, ir.If):
            _collect_locals(stmt.body, into)
            _collect_locals(stmt.orelse, into)
        elif isinstance(stmt, ir.While):
            _collect_locals(stmt.body, into)


class AsmGen:
    def __init__(self):
        self.warnings = []
        self.strings = []          # (label, text)
        self.string_labels = {}
        self.globals = {}          # name -> size (qwords)
        self.global_types = {}
        self.types = {}
        self.locals = {}           # name -> (offset, size)
        self.label_counter = 0
        self.loop_stack = []       # (continue_label, break_label)
        self.array_sizes = {}

    def warn(self, msg):
        if msg not in self.warnings:
            self.warnings.append(msg)

    def new_label(self, prefix):
        self.label_counter += 1
        return f"{prefix}_{self.label_counter}"

    def string_label(self, text):
        if text not in self.string_labels:
            label = f"str_{len(self.strings)}"
            self.string_labels[text] = label
            self.strings.append((label, text))
        return self.string_labels[text]

    # ------------------------------------------------------------ program
    def generate(self, program):
        helpers, globals_, main_stmts = [], [], []
        for stmt in program.body:
            if isinstance(stmt, ir.Function):
                helpers.append(stmt)
            elif isinstance(stmt, ir.VarDecl):
                globals_.append(stmt)
            else:
                main_stmts.append(stmt)
        for decl in globals_:
            size = 1
            if isinstance(decl.init, ir.ListLit):
                size = max(1, len(decl.init.items))
                self.array_sizes[decl.name] = size
            self.globals[decl.name] = size
            self.global_types[decl.name] = _infer_type(
                decl.init, self.global_types) if decl.init else decl.type_hint
        self.types = dict(self.global_types)
        self.fn_return_types = {}
        for fn in helpers:
            found = []
            def _scan(stmts):
                for st in stmts:
                    if isinstance(st, ir.Return) and st.value is not None:
                        found.append(_infer_type(st.value, self.global_types))
                    for attr in ("body", "orelse"):
                        if hasattr(st, attr):
                            _scan(getattr(st, attr))
            _scan(fn.body)
            known = [t for t in found if t]
            if known:
                self.fn_return_types[fn.name] = known[0]

        code = []
        code.append("section .text")
        code.append("    global _start")
        code.append("_start:")
        code.append("    call main")
        code.append("    mov rdi, rax")
        code.append("    mov rax, 60")
        code.append("    syscall")
        code.append("")
        main_init = [s for s in globals_ if s.init is not None]
        code += self.function("main", [], main_init + main_stmts,
                              is_main=True)
        for fn in helpers:
            code.append("")
            code += self.function(fn.name, fn.params, fn.body)
        code.append("")
        code += PRINT_ROUTINES.rstrip("\n").split("\n")

        data = ["section .data",
                '    str_newline db 10, 0',
                '    str_space db " ", 0']
        for label, text in self.strings:
            data.append(f"    {label} db {self._db_bytes(text)}, 0")
        bss = ["section .bss"]
        for name, size in self.globals.items():
            bss.append(f"    {name} resq {size}")
        header = ["; Generated by LangBridge -- x86-64 NASM, Linux syscalls",
                  "; Assemble: nasm -f elf64 prog.asm && ld prog.o -o prog",
                  ""]
        return "\n".join(header + data + [""] + bss + [""] + code) + "\n"

    @staticmethod
    def _db_bytes(text):
        parts, buf = [], ""
        for ch in text:
            if 32 <= ord(ch) < 127 and ch not in '"\\':
                buf += ch
            else:
                if buf:
                    parts.append(f'"{buf}"')
                    buf = ""
                parts.append(str(ord(ch)))
        if buf:
            parts.append(f'"{buf}"')
        return ", ".join(parts) if parts else '""'

    def function(self, name, params, body, is_main=False):
        param_names = [p[0] for p in params]
        locals_found = {}
        _collect_locals(body, locals_found)
        self.locals = {}
        offset = 0
        for pname in param_names:
            offset += 8
            self.locals[pname] = (offset, 1)
        for lname, decl in locals_found.items():
            if lname in self.locals or lname in self.globals:
                continue
            size = 1
            if decl is not None and isinstance(decl.init, ir.ListLit):
                size = max(1, len(decl.init.items))
                self.array_sizes[lname] = size
            offset += 8 * size
            self.locals[lname] = (offset, size)
        for i in range(1, 9):
            offset += 8
            self.locals[f"_idx_{i}"] = (offset, 1)
        frame = (offset + 15) // 16 * 16
        saved_types = self.types
        self.types = dict(self.global_types)
        for pname, hint, _d in params:
            if hint:
                self.types[pname] = hint
        lines = [f"; function {name}({', '.join(param_names)})",
                 f"{name}:",
                 "    push rbp",
                 "    mov rbp, rsp"]
        if frame:
            lines.append(f"    sub rsp, {frame}")
        for i, pname in enumerate(param_names[:len(ARG_REGS)]):
            off, _ = self.locals[pname]
            lines.append(f"    mov [rbp - {off}], {ARG_REGS[i]} ; {pname}")
        if len(param_names) > len(ARG_REGS):
            self.warn("assembly subset passes at most 6 arguments")
        lines += self.stmts(body)
        if is_main:
            lines.append("    xor eax, eax")
        lines.append("    leave")
        lines.append("    ret")
        self.types = saved_types
        return lines

    # ------------------------------------------------------------ helpers
    def slot(self, name):
        """Memory operand for a variable, or None."""
        if name in self.locals:
            return f"[rbp - {self.locals[name][0]}]"
        if name in self.globals:
            return f"[rel {name}]"
        return None

    def array_base(self, name):
        if name in self.locals:
            return [f"    lea rax, [rbp - {self.locals[name][0]}] ; {name}"]
        if name in self.globals:
            return [f"    lea rax, [rel {name}]"]
        self.warn(f"unknown array '{name}' in assembly output")
        return ["    xor eax, eax"]

    # ------------------------------------------------------------ stmts
    def stmts(self, body):
        lines = []
        for stmt in body:
            lines += self.stmt(stmt)
        return lines

    def stmt(self, node):
        handler = getattr(self, f"stmt_{type(node).__name__}", None)
        if handler is None:
            self.warn(f"{type(node).__name__} not supported in assembly "
                      "subset; skipped")
            return [f"    ; skipped {type(node).__name__}"]
        return handler(node)

    def stmt_Comment(self, node):
        return [f"    ; {node.text}".rstrip()]

    def stmt_VarDecl(self, node):
        if node.init is not None:
            self.types[node.name] = _infer_type(node.init, self.types)
        if node.init is None:
            return []
        if isinstance(node.init, ir.ListLit):
            lines = []
            for i, item in enumerate(node.init.items):
                lines += self.expr(item)
                lines += self.store_index(ir.Name(node.name), ir.Literal(i))
            return lines
        lines = self.expr(node.init)
        lines += self.store_name(node.name)
        return lines

    def store_name(self, name):
        slot = self.slot(name)
        if slot is None:
            self.warn(f"assignment to unknown variable '{name}' skipped")
            return []
        return [f"    mov {slot}, rax ; {name}"]

    def store_index(self, base, index):
        lines = ["    push rax"]
        if isinstance(base, ir.Name):
            lines += self.array_base(base.id)
        else:
            lines += self.expr(base)
        lines.append("    push rax")
        lines += self.expr(index)
        lines.append("    pop rcx")
        lines.append("    pop rdx")
        lines.append("    mov [rcx + rax * 8], rdx")
        return lines

    def stmt_Assign(self, node):
        value = node.value
        if node.op != "=":
            value = ir.BinOp(node.op.rstrip("="), node.target, value)
        lines = self.expr(value)
        if isinstance(node.target, ir.Name):
            self.types[node.target.id] = _infer_type(value, self.types)
            lines += self.store_name(node.target.id)
        elif isinstance(node.target, ir.Index):
            lines += self.store_index(node.target.base, node.target.index)
        else:
            self.warn("unsupported assignment target in assembly subset")
        return lines



    def stmt_ExprStmt(self, node):
        return self.expr(node.expr)

    def stmt_Return(self, node):
        lines = self.expr(node.value) if node.value is not None \
            else ["    xor eax, eax"]
        lines += ["    leave", "    ret"]
        return lines

    def stmt_Break(self, node):
        if self.loop_stack:
            return [f"    jmp {self.loop_stack[-1][1]}"]
        return []

    def stmt_Continue(self, node):
        if self.loop_stack:
            return [f"    jmp {self.loop_stack[-1][0]}"]
        return []

    def stmt_Print(self, node):
        args = []
        glued = False
        for arg in node.args:
            flat = self._flatten_concat(arg)
            if len(flat) > 1:
                glued = True
            args += flat
        lines = []
        for i, arg in enumerate(args):
            if i and not glued:
                lines.append("    call print_space")
            lines += self.expr(arg)
            lines.append("    mov rdi, rax")
            arg_type = _infer_type(arg, self.types)
            if isinstance(arg, ir.Call) and isinstance(arg.func, ir.Name):
                arg_type = self.fn_return_types.get(arg.func.id, arg_type)
            if arg_type == "str":
                lines.append("    call print_str")
            else:
                lines.append("    call print_int")
        lines.append("    call print_newline")
        return lines

    def _flatten_concat(self, expr):
        if isinstance(expr, ir.BinOp) and expr.op == "+" and (
                _infer_type(expr.left, self.types) == "str"
                or _infer_type(expr.right, self.types) == "str"):
            return self._flatten_concat(expr.left) + \
                self._flatten_concat(expr.right)
        return [expr]

    def stmt_If(self, node):
        else_label = self.new_label("else")
        end_label = self.new_label("endif")
        lines = self.expr(node.cond)
        lines.append("    cmp rax, 0")
        lines.append(f"    je {else_label if node.orelse else end_label}")
        lines += self.stmts(node.body)
        if node.orelse:
            lines.append(f"    jmp {end_label}")
            lines.append(f"{else_label}:")
            lines += self.stmts(node.orelse)
        lines.append(f"{end_label}:")
        return lines

    def stmt_While(self, node):
        start = self.new_label("while")
        end = self.new_label("endwhile")
        lines = [f"{start}:"]
        lines += self.expr(node.cond)
        lines.append("    cmp rax, 0")
        lines.append(f"    je {end}")
        self.loop_stack.append((start, end))
        lines += self.stmts(node.body)
        self.loop_stack.pop()
        lines.append(f"    jmp {start}")
        lines.append(f"{end}:")
        return lines

    def stmt_ForRange(self, node):
        init = ir.Assign(node.var and ir.Name(node.var), node.start)
        step = node.step or ir.Literal(1)
        step_val = _literal_number(step)
        if step_val is not None and step_val < 0:
            cond = ir.BinOp(">", ir.Name(node.var), node.stop)
        else:
            cond = ir.BinOp("<", ir.Name(node.var), node.stop)
        body = node.body + [ir.Assign(ir.Name(node.var), step, "+=")]
        return self.stmt_Assign(init) + self.stmt_While(ir.While(cond, body))

    def stmt_For(self, node):
        lines = []
        if node.init is not None:
            lines += self.stmt(node.init)
        cond = node.cond or ir.Literal(True)
        body = list(node.body)
        if node.step is not None:
            body.append(ir.ExprStmt(node.step))
        lines += self.stmt_While(ir.While(cond, body))
        return lines

    def stmt_ForEach(self, node):
        size = None
        if isinstance(node.iterable, ir.Name):
            size = self.array_sizes.get(node.iterable.name)
        if size is None:
            self.warn("for-each in assembly needs a fixed-size array "
                      "declared in this program; loop skipped")
            return ["    ; skipped for-each (unknown length)"]
        idx = f"_idx_{self.label_counter + 1}"; self.label_counter += 1
        # reuse a hidden local slot if available via the loop variable frame:
        body = [ir.Assign(ir.Name(node.var),
                          ir.Index(node.iterable, ir.Name(idx)))] + node.body
        return self.stmt_ForRange(ir.ForRange(idx, ir.Literal(0),
                                              ir.Literal(size), None, body))

    # ------------------------------------------------------------ exprs
    def expr(self, node):
        handler = getattr(self, f"expr_{type(node).__name__}", None)
        if handler is None:
            self.warn(f"{type(node).__name__} not supported in assembly "
                      "subset; treated as 0")
            return ["    xor eax, eax"]
        return handler(node)

    def expr_Literal(self, node):
        value = node.value
        if isinstance(value, bool):
            return [f"    mov rax, {1 if value else 0}"]
        if value is None:
            return ["    xor eax, eax"]
        if isinstance(value, str):
            return [f"    lea rax, [rel {self.string_label(value)}]"]
        if isinstance(value, float):
            self.warn("assembly subset is integer-only; float truncated")
            value = int(value)
        return [f"    mov rax, {value}"]

    def expr_Name(self, node):
        slot = self.slot(node.id)
        if slot is None:
            self.warn(f"unknown variable '{node.id}' in assembly output")
            return ["    xor eax, eax"]
        if self.array_sizes.get(node.id) and \
                self.types.get(node.id) == "list":
            return self.array_base(node.id)
        return [f"    mov rax, {slot} ; {node.id}"]

    def expr_ListLit(self, node):
        self.warn("list literal outside a declaration is not supported "
                  "in assembly subset; treated as 0")
        return ["    xor eax, eax"]

    def expr_Index(self, node):
        lines = []
        if isinstance(node.obj, ir.Name):
            lines += self.array_base(node.obj.id)
        else:
            lines += self.expr(node.obj)
        lines.append("    push rax")
        lines += self.expr(node.index)
        lines.append("    pop rcx")
        lines.append("    mov rax, [rcx + rax * 8]")
        return lines

    def expr_UnaryOp(self, node):
        if node.op in ("++pre", "--pre", "++post", "--post") and \
                isinstance(node.operand, ir.Name):
            delta = "add" if node.op.startswith("++") else "sub"
            postfix = node.op.endswith("post")
            lines = self.expr_Name(node.operand)
            if postfix:
                lines.append("    push rax")
            lines.append(f"    {delta} rax, 1")
            lines += self.store_name(node.operand.id)
            if postfix:
                lines.append("    pop rax")
            return lines
        lines = self.expr(node.operand)
        if node.op == "-":
            lines.append("    neg rax")
        elif node.op == "+":
            pass
        elif node.op == "~":
            lines.append("    not rax")
        elif node.op in ("!", "not"):
            lines += ["    cmp rax, 0", "    sete al",
                      "    movzx rax, al"]
        else:
            self.warn(f"unary {node.op} approximated in assembly")
        return lines

    _CMP = {"==": "sete", "!=": "setne", "<": "setl", "<=": "setle",
            ">": "setg", ">=": "setge"}

    def expr_BinOp(self, node):
        if node.op == "+" and (
                _infer_type(node.left, self.types) == "str"
                or _infer_type(node.right, self.types) == "str"):
            self.warn("string concatenation outside print is not supported "
                      "in assembly subset; left side used")
            return self.expr(node.left)
        lines = self.expr(node.left)
        lines.append("    push rax")
        lines += self.expr(node.right)
        lines.append("    mov rcx, rax")
        lines.append("    pop rax")
        op = node.op
        if op == "+":
            lines.append("    add rax, rcx")
        elif op == "-":
            lines.append("    sub rax, rcx")
        elif op == "*":
            lines.append("    imul rax, rcx")
        elif op in ("/", "//"):
            if op == "/":
                self.warn("assembly subset is integer-only; / is integer "
                          "division")
            lines += ["    cqo", "    idiv rcx"]
        elif op == "%":
            lines += ["    cqo", "    idiv rcx", "    mov rax, rdx"]
        elif op == "<<":
            lines.append("    shl rax, cl")
        elif op == ">>":
            lines.append("    sar rax, cl")
        elif op == "&":
            lines.append("    and rax, rcx")
        elif op == "|":
            lines.append("    or rax, rcx")
        elif op == "^":
            lines.append("    xor rax, rcx")
        elif op in self._CMP:
            lines += ["    cmp rax, rcx", f"    {self._CMP[op]} al",
                      "    movzx rax, al"]
        elif op in ("&&", "||", "and", "or"):
            lines += ["    cmp rax, 0", "    setne al",
                      "    movzx rax, al",
                      "    cmp rcx, 0", "    setne cl",
                      "    movzx rcx, cl",
                      f"    {'and' if op in ('and', '&&') else 'or'} rax, rcx"]
        elif op == "**":
            self.warn("** approximated as multiplication in assembly")
            lines.append("    imul rax, rcx")
        else:
            self.warn(f"operator {op} approximated in assembly")
        return lines

    def expr_Ternary(self, node):
        else_label = self.new_label("tern_else")
        end_label = self.new_label("tern_end")
        lines = self.expr(node.cond)
        lines.append("    cmp rax, 0")
        lines.append(f"    je {else_label}")
        lines += self.expr(node.then)
        lines.append(f"    jmp {end_label}")
        lines.append(f"{else_label}:")
        lines += self.expr(node.otherwise)
        lines.append(f"{end_label}:")
        return lines

    def expr_Call(self, node):
        if not isinstance(node.func, ir.Name):
            self.warn("indirect call not supported in assembly subset")
            return ["    xor eax, eax"]
        name = node.func.id
        if name == "len" and node.args:
            arg = node.args[0]
            if isinstance(arg, ir.Name) and arg.id in self.array_sizes:
                return [f"    mov rax, {self.array_sizes[arg.id]}"]
            arg_type = _infer_type(arg, self.types)
            if isinstance(arg, ir.Call) and isinstance(arg.func, ir.Name):
                arg_type = self.fn_return_types.get(arg.func.id, arg_type)
            if arg_type == "str":
                lines = self.expr(arg)
                lines += ["    mov rdi, rax", "    call str_len"]
                return lines
            self.warn("len() approximated as 0 in assembly")
            return ["    xor eax, eax"]
        if name in ("str", "int", "float", "bool") and node.args:
            return self.expr(node.args[0])
        if name == "abs" and node.args:
            lines = self.expr(node.args[0])
            label = self.new_label("abs_end")
            lines += ["    cmp rax, 0", f"    jge {label}", "    neg rax",
                      f"{label}:"]
            return lines
        lines = []
        for arg in node.args:
            lines += self.expr(arg)
            lines.append("    push rax")
        for i in range(len(node.args) - 1, -1, -1):
            if i < len(ARG_REGS):
                lines.append(f"    pop {ARG_REGS[i]}")
            else:
                lines.append("    pop rax")
        lines.append(f"    call {name}")
        return lines


def generate_asm(program):
    gen = AsmGen()
    return gen.generate(program), gen.warnings


# ------------------------------------------------------------ asm -> IR
_REG_RE = r"(?:r(?:ax|bx|cx|dx|si|di|sp|bp|8|9|1[0-5])|e(?:ax|bx|cx|dx|si|di)|[abcd][lh]|[abcd]x)"
_RUNTIME_LABELS = {"print_str", "print_int", "print_newline", "print_space",
                   "str_len", "_start"}


def _parse_asm_lines(source):
    """Return (data_strings, bss_vars, items) where items are
    ('label', name) or ('instr', mnemonic, operands, comment)."""
    data, bss, items = {}, {}, []
    section = "text"
    for raw in source.splitlines():
        line = raw.strip()
        comment = ""
        if ";" in line:
            # keep semicolons inside quoted strings intact (simple scan)
            in_str = False
            for i, ch in enumerate(line):
                if ch == '"':
                    in_str = not in_str
                elif ch == ";" and not in_str:
                    comment = line[i + 1:].strip()
                    line = line[:i].strip()
                    break
        if not line:
            continue
        low = line.lower()
        if low.startswith("section "):
            section = low.split()[1].lstrip(".")
            continue
        if low.startswith(("global ", "extern ", "bits ", "default ")):
            continue
        m = re.match(r"^(\w+)\s+db\s+(.+)$", line)
        if m and section == "data":
            data[m.group(1)] = _parse_db(m.group(2))
            continue
        m = re.match(r"^(\w+)\s+res[bwdq]\s+(\d+)$", line)
        if m and section == "bss":
            bss[m.group(1)] = int(m.group(2))
            continue
        m = re.match(r"^([A-Za-z_.$][\w.$]*):(.*)$", line)
        if m:
            items.append(("label", m.group(1)))
            line = m.group(2).strip()
            if not line:
                continue
        parts = line.split(None, 1)
        mnemonic = parts[0].lower()
        operands = parts[1].strip() if len(parts) > 1 else ""
        items.append(("instr", mnemonic, operands, comment))
    return data, bss, items


def _parse_db(text):
    out = []
    i = 0
    while i < len(text):
        ch = text[i]
        if ch == '"':
            j = text.index('"', i + 1)
            out.append(text[i + 1:j])
            i = j + 1
        elif ch.isdigit() or ch == "-":
            m = re.match(r"-?\d+", text[i:])
            value = int(m.group(0))
            if value:
                out.append(chr(value))
            i += len(m.group(0))
        else:
            i += 1
    return "".join(out)


class _AsmParser:
    """Symbolic lift of the generated/hand-written subset to IR."""

    def __init__(self, source):
        self.data, self.bss, self.items = _parse_asm_lines(source)
        self.warnings = []
        self.label_index = {}
        for i, item in enumerate(self.items):
            if item[0] == "label":
                self.label_index[item[1]] = i
        self.declared = set()
        self.local_names = {}   # (function, offset) -> name
        self.current_fn = "main"
        self.fn_params = {}

    def warn(self, msg):
        if msg not in self.warnings:
            self.warnings.append(msg)

    def parse(self):
        # split into functions at labels that are call targets / main / _start
        call_targets = set()
        for item in self.items:
            if item[0] == "instr" and item[1] == "call":
                call_targets.add(item[2].strip())
        starts = []
        for i, item in enumerate(self.items):
            if item[0] == "label" and (item[1] in call_targets
                                       or item[1] in ("main", "_start")):
                starts.append((i, item[1]))
        if not starts:
            starts = [(0, "main")]
            body = self._lift_range(0, len(self.items), top_level=True)
            return ir.Program(body), self.warnings
        # pre-detect params so call sites trim register arguments
        for idx, (start, name) in enumerate(starts):
            end = starts[idx + 1][0] if idx + 1 < len(starts) else len(self.items)
            if name not in _RUNTIME_LABELS:
                saved = self.current_fn
                self.current_fn = name
                self.fn_params[name] = self._detect_params(start, end)
                self.current_fn = saved
        functions = {}
        order = []
        for idx, (start, name) in enumerate(starts):
            end = starts[idx + 1][0] if idx + 1 < len(starts) else len(self.items)
            if name in _RUNTIME_LABELS and name != "_start":
                continue
            if name == "_start" and any(n == "main" for _i, n in starts):
                continue
            self.current_fn = name
            self.declared = set()
            self.current_reg_vars = not any(
                item[0] == "instr" and item[1] == "push" and
                item[2].strip() == "rbp"
                for item in self.items[start:end])
            params = self._detect_params(start, end)
            self.fn_params[name] = params
            body = self._lift_range(start + 1, end)
            functions[name] = (params, body)
            order.append(name)
        program_body = []
        for name in order:
            if name not in ("main", "_start"):
                params, body = functions[name]
                program_body.append(ir.Function(
                    name, [(p, None, None) for p in params], body, None))
        if "main" in functions:
            program_body += functions["main"][1]
        elif "_start" in functions:
            program_body += functions["_start"][1]
        elif order:
            program_body += functions[order[0]][1]
        return ir.Program(program_body), self.warnings

    def _detect_params(self, start, end):
        params = []
        for item in self.items[start:end]:
            if item[0] == "instr" and item[1] == "mov":
                m = re.match(r"\[rbp - (\d+)\],\s*(rdi|rsi|rdx|rcx|r8|r9)$",
                             item[2])
                if m and item[3]:
                    params.append(item[3])
                    self.local_names[(self.current_fn, int(m.group(1)))] = item[3]
                    self.declared.add(item[3])
        return params

    # symbolic state helpers
    def _operand_expr(self, operand, state, comment=""):
        operand = operand.strip()
        if re.fullmatch(r"-?\d+", operand):
            return ir.Literal(int(operand))
        if re.fullmatch(r"0x[0-9a-fA-F]+", operand):
            return ir.Literal(int(operand, 16))
        if re.fullmatch(_REG_RE, operand):
            return state["regs"].get(operand, ir.Name(operand))
        m = re.fullmatch(r"\[rbp - (\d+)\]", operand)
        if m:
            name = comment or self.local_names.get(
                (self.current_fn, int(m.group(1))), f"local_{m.group(1)}")
            return ir.Name(name)
        m = re.fullmatch(r"\[(?:rel )?(\w+)\]", operand)
        if m:
            return ir.Name(m.group(1))
        m = re.fullmatch(r"\[(\w+) \+ (\w+) \* 8\]", operand)
        if m:
            base = state["regs"].get(m.group(1), ir.Name(m.group(1)))
            index = state["regs"].get(m.group(2), ir.Name(m.group(2)))
            if isinstance(base, ir.Name) and base.id.startswith("__addr_"):
                base = ir.Name(base.id[len("__addr_"):])
            return ir.Index(base, index)
        self.warn(f"assembly operand '{operand}' approximated")
        return ir.Name(operand)

    def _store_target(self, operand, comment):
        operand = operand.strip()
        m = re.fullmatch(r"\[rbp - (\d+)\]", operand)
        if m:
            name = comment or self.local_names.get(
                (self.current_fn, int(m.group(1))), f"local_{m.group(1)}")
            self.local_names[(self.current_fn, int(m.group(1)))] = name
            return ir.Name(name)
        m = re.fullmatch(r"\[(?:rel )?(\w+)\]", operand)
        if m:
            return ir.Name(m.group(1))
        return None

    def _emit_store(self, stmts, target, value):
        if isinstance(target, ir.Name):
            if target.id in self.declared or target.id in self.bss:
                stmts.append(ir.Assign(target, value))
            else:
                self.declared.add(target.id)
                stmts.append(ir.VarDecl(target.id, value, None))
        elif target is not None:
            stmts.append(ir.Assign(target, value))

    def _lift_range(self, start, end, top_level=False):
        stmts = []
        state = {"regs": {}, "stack": [], "cmp": None,
                 "reg_vars": getattr(self, "current_reg_vars", False)}
        i = start
        while i < end:
            item = self.items[i]
            if item[0] == "label":
                label = item[1]
                if re.match(r"(while|for)_\d+$", label) or \
                        self._is_loop_head(i, end):
                    loop, nxt = self._lift_loop(i, end, state)
                    if loop is not None:
                        stmts.append(loop)
                        i = nxt
                        continue
                i += 1
                continue
            _, mnemonic, operands, comment = item
            # conditional jump after cmp rax, 0 -> if statement
            if mnemonic in ("je", "jne") and state["cmp"] is not None:
                cond_expr, cmp_zero = state["cmp"]
                if cmp_zero and operands.strip().startswith("tern_else"):
                    tern, nxt = self._lift_ternary(i, end, cond_expr)
                    if tern is not None:
                        state["regs"]["rax"] = tern
                        state["cmp"] = None
                        i = nxt
                        continue
                if cmp_zero:
                    if_stmt, nxt = self._lift_if(i, end, cond_expr, mnemonic)
                    if if_stmt is not None:
                        stmts.append(if_stmt)
                        i = nxt
                        state = {"regs": {}, "stack": [], "cmp": None}
                        continue
            nxt = self._lift_instr(i, end, stmts, state, top_level)
            i = nxt if nxt is not None else i + 1
        return [s for s in stmts if s is not None]

    def _is_loop_head(self, i, end):
        label = self.items[i][1]
        for j in range(i + 1, min(end, i + 60)):
            item = self.items[j]
            if item[0] == "instr" and item[1] == "jmp" and \
                    item[2].strip() == label:
                return True
        return False

    def _lift_loop(self, i, end, state):
        label = self.items[i][1]
        # find back-jump and exit label
        back = None
        for j in range(i + 1, end):
            item = self.items[j]
            if item[0] == "instr" and item[1] == "jmp" and \
                    item[2].strip() == label:
                back = j
                break
        if back is None:
            return None, i + 1
        # exit: je endwhile_N within loop head region
        exit_label, cond_end = None, None
        probe_state = {"regs": {}, "stack": [], "cmp": None}
        probe_stmts = []
        j = i + 1
        while j < back:
            item = self.items[j]
            if item[0] == "instr" and item[1] in ("je", "jne") and \
                    probe_state["cmp"] is not None:
                target = item[2].strip()
                if target in self.label_index and \
                        self.label_index[target] > back:
                    exit_label, cond_end = target, j
                    break
            self._lift_instr(j, back, probe_stmts, probe_state)
            j += 1
        if exit_label is None:
            # hand-written: cmp a, b / jge exit / body / jmp label / exit:
            return self._lift_hand_loop(i, end, back)
        cond_expr = probe_state["cmp"][0]
        body = self._lift_range(cond_end + 1, back)
        nxt = self.label_index[exit_label] + 1
        return ir.While(cond_expr, body), nxt

    def _lift_hand_loop(self, i, end, back):
        # scan head for cmp + conditional jump out of the loop
        state = {"regs": {}, "stack": [], "cmp": None,
                 "reg_vars": getattr(self, "current_reg_vars", False)}
        stmts = []
        j = i + 1
        while j < back:
            item = self.items[j]
            if item[0] == "instr" and item[1].startswith("j") and \
                    item[1] != "jmp" and state["cmp"] is not None:
                target = item[2].strip()
                if target in self.label_index and \
                        self.label_index[target] > back:
                    cond = self._jump_condition(item[1], state["cmp"])
                    body = self._lift_range(j + 1, back)
                    nxt = self.label_index[target] + 1
                    return ir.While(cond, body), nxt
            self._lift_instr(j, back, stmts, state)
            j += 1
        return None, i + 1

    def _jump_condition(self, mnemonic, cmp_state):
        left, right = cmp_state
        ops = {"je": "==", "jne": "!=", "jl": "<", "jle": "<=",
               "jg": ">", "jge": ">="}
        # loop continues while the exit jump is NOT taken
        negated = {"==": "!=", "!=": "==", "<": ">=", "<=": ">",
                   ">": "<=", ">=": "<"}
        return ir.BinOp(negated[ops[mnemonic]], left, right)

    def _lift_if(self, i, end, cond_expr, mnemonic):
        target = self.items[i][2].strip()
        if target not in self.label_index:
            return None, i + 1
        target_idx = self.label_index[target]
        if target_idx <= i or target_idx > end:
            return None, i + 1
        cond = cond_expr if mnemonic == "je" else \
            ir.UnaryOp("!", cond_expr)
        # else branch: jmp end before target label
        else_body, then_end, nxt = [], target_idx, target_idx + 1
        for j in range(i + 1, target_idx):
            item = self.items[j]
            if item[0] == "instr" and item[1] == "jmp" and j == target_idx - 1:
                end_label = item[2].strip()
                if end_label in self.label_index:
                    then_end = j
                    else_body = self._lift_range(target_idx + 1,
                                                 self.label_index[end_label])
                    nxt = self.label_index[end_label] + 1
                break
        then_body = self._lift_range(i + 1, then_end)
        return ir.If(cond, then_body, else_body), nxt

    def _lift_ternary(self, i, end, cond_expr):
        else_label = self.items[i][2].strip()
        if else_label not in self.label_index:
            return None, i + 1
        else_idx = self.label_index[else_label]
        # then value: instructions until jmp end_label
        then_state = {"regs": {}, "stack": [], "cmp": None}
        then_stmts = []
        j = i + 1
        end_label = None
        while j < else_idx:
            item = self.items[j]
            if item[0] == "instr" and item[1] == "jmp":
                end_label = item[2].strip()
                break
            self._lift_instr(j, else_idx, then_stmts, then_state)
            j += 1
        if end_label is None or end_label not in self.label_index:
            return None, i + 1
        else_state = {"regs": {}, "stack": [], "cmp": None}
        else_stmts = []
        for k in range(else_idx + 1, self.label_index[end_label]):
            if self.items[k][0] == "instr":
                self._lift_instr(k, end, else_stmts, else_state)
        return ir.Ternary(cond_expr,
                          then_state["regs"].get("rax", ir.Literal(0)),
                          else_state["regs"].get("rax", ir.Literal(0))), \
            self.label_index[end_label] + 1

    def _lift_instr(self, i, end, stmts, state, top_level=False):
        item = self.items[i]
        _, mnemonic, operands, comment = item
        ops = [o.strip() for o in operands.split(",")] if operands else []
        _norm = {"eax": "rax", "ebx": "rbx", "ecx": "rcx", "edx": "rdx",
                 "esi": "rsi", "edi": "rdi"}
        ops = [_norm.get(o, o) for o in ops]
        regs = state["regs"]
        if mnemonic in ("push",):
            state["stack"].append(self._operand_expr(ops[0], state))
        elif mnemonic == "pop":
            value = state["stack"].pop() if state["stack"] else ir.Name("rax")
            regs[ops[0]] = value
        elif mnemonic == "mov" and len(ops) == 2:
            dst, src = ops
            if re.fullmatch(_REG_RE, dst):
                if dst == "rdi" and src == "rax":
                    regs["__print_arg"] = regs.get("rax", ir.Name("rax"))
                regs[dst] = self._operand_expr(src, state, comment)
                if state.get("reg_vars") and dst not in ("rsp", "rbp"):
                    value = ir.Name(src) if re.fullmatch(_REG_RE, src) \
                        else regs[dst]
                    self._emit_store(stmts, ir.Name(dst), value)
            else:
                target = self._store_target(dst, comment)
                if target is not None:
                    # parameter prologue store: skip (already a param)
                    if not (isinstance(target, ir.Name) and
                            target.id in self.fn_params.get(self.current_fn, [])
                            and src in ARG_REGS):
                        self._emit_store(
                            stmts, target,
                            self._operand_expr(src, state, comment))
                elif dst.startswith("[") and "+" in dst:
                    m = re.fullmatch(r"\[(\w+) \+ (\w+) \* 8\]", dst)
                    if m:
                        base = regs.get(m.group(1), ir.Name(m.group(1)))
                        if isinstance(base, ir.Name) and \
                                base.id.startswith("__addr_"):
                            base = ir.Name(base.id[len("__addr_"):])
                        index = regs.get(m.group(2), ir.Name(m.group(2)))
                        stmts.append(ir.Assign(
                            ir.Index(base, index),
                            self._operand_expr(src, state, comment)))
        elif mnemonic == "lea" and len(ops) == 2:
            m = re.fullmatch(r"\[(?:rel )?(\w+)\]", ops[1])
            if m and m.group(1) in self.data:
                regs[ops[0]] = ir.Literal(self.data[m.group(1)])
            elif m:
                regs[ops[0]] = ir.Name(f"__addr_{m.group(1)}")
            else:
                m = re.fullmatch(r"\[rbp - (\d+)\]", ops[1])
                if m:
                    name = comment or self.local_names.get(
                        (self.current_fn, int(m.group(1))),
                        f"local_{m.group(1)}")
                    regs[ops[0]] = ir.Name(f"__addr_{name}")
                else:
                    regs[ops[0]] = ir.Name(ops[0])
        elif mnemonic in ("add", "sub", "imul", "and", "or", "xor",
                          "shl", "sar", "shr") and len(ops) == 2:
            dst, src = ops
            if re.fullmatch(_REG_RE, dst):
                op_map = {"add": "+", "sub": "-", "imul": "*",
                          "and": "&", "or": "|", "xor": "^",
                          "shl": "<<", "sar": ">>", "shr": ">>"}
                left = regs.get(dst, ir.Name(dst))
                if mnemonic == "xor" and dst == src:
                    regs[dst] = ir.Literal(0)
                else:
                    regs[dst] = ir.BinOp(op_map[mnemonic], left,
                                         self._operand_expr(src, state))
                if state.get("reg_vars"):
                    right = ir.Name(src) if re.fullmatch(_REG_RE, src) \
                        else self._operand_expr(src, state)
                    value = ir.Literal(0) if mnemonic == "xor" and \
                        dst == src else ir.BinOp(op_map[mnemonic],
                                                 ir.Name(dst), right)
                    self._emit_store(stmts, ir.Name(dst), value)
            else:
                target = self._store_target(dst, comment)
                if target is not None:
                    op_map = {"add": "+", "sub": "-"}
                    if mnemonic in op_map:
                        self._emit_store(stmts, target, ir.BinOp(
                            op_map[mnemonic], target,
                            self._operand_expr(src, state)))
        elif mnemonic in ("inc", "dec") and ops:
            if re.fullmatch(_REG_RE, ops[0]):
                regs[ops[0]] = ir.BinOp(
                    "+" if mnemonic == "inc" else "-",
                    regs.get(ops[0], ir.Name(ops[0])), ir.Literal(1))
                if state.get("reg_vars"):
                    self._emit_store(stmts, ir.Name(ops[0]), ir.BinOp(
                        "+" if mnemonic == "inc" else "-",
                        ir.Name(ops[0]), ir.Literal(1)))
        elif mnemonic == "neg" and ops:
            regs[ops[0]] = ir.UnaryOp("-", regs.get(ops[0], ir.Name(ops[0])))
        elif mnemonic == "not" and ops:
            regs[ops[0]] = ir.UnaryOp("~", regs.get(ops[0], ir.Name(ops[0])))
        elif mnemonic == "cmp" and len(ops) == 2:
            if state.get("reg_vars"):
                left = ir.Name(ops[0]) if re.fullmatch(_REG_RE, ops[0]) \
                    else self._operand_expr(ops[0], state)
                right = ir.Name(ops[1]) if re.fullmatch(_REG_RE, ops[1]) \
                    else self._operand_expr(ops[1], state)
            else:
                left = self._operand_expr(ops[0], state)
                right = self._operand_expr(ops[1], state)
            if ops[1] == "0" and ops[0] == "rax":
                state["cmp"] = (left, True)
            else:
                state["cmp"] = (left, right)
        elif mnemonic.startswith("set") and ops:
            cmp_state = state.get("cmp")
            if cmp_state and cmp_state[1] is not True:
                op_map = {"sete": "==", "setne": "!=", "setl": "<",
                          "setle": "<=", "setg": ">", "setge": ">="}
                regs["rax"] = ir.BinOp(op_map.get(mnemonic, "=="),
                                       cmp_state[0], cmp_state[1])
        elif mnemonic == "movzx":
            pass  # rax already holds the setcc result
        elif mnemonic == "cqo":
            pass
        elif mnemonic == "idiv" and ops:
            divisor = self._operand_expr(ops[0], state)
            regs["__divisor"] = divisor
            regs["__dividend"] = regs.get("rax", ir.Name("rax"))
            regs["rax"] = ir.BinOp("//", regs["__dividend"], divisor)
            regs["rdx"] = ir.BinOp("%", regs["__dividend"], divisor)
        elif mnemonic == "call" and ops:
            target = ops[0]
            if target in ("print_int", "print_str"):
                arg = regs.get("__print_arg", regs.get("rdi", ir.Name("rdi")))
                pending = state.setdefault("pending_print", [])
                if pending and not state.get("print_space_pending"):
                    pending[-1] = ir.BinOp("+", pending[-1], arg) \
                        if not isinstance(pending[-1], ir.Literal) or \
                        not isinstance(arg, ir.Literal) else \
                        ir.Literal(str(pending[-1].value) + str(arg.value))
                else:
                    pending.append(arg)
                state["print_space_pending"] = False
            elif target == "print_space":
                state["print_space_pending"] = True
            elif target == "print_newline":
                pending = state.pop("pending_print", [])
                if pending:
                    stmts.append(ir.Print(pending))
            elif target == "str_len":
                regs["rax"] = ir.Call(ir.Name("len"),
                                      [regs.get("rdi", ir.Name("rdi"))])
            else:
                args = [regs.get(r, ir.Name(r)) for r in ARG_REGS]
                # trim trailing untouched register args
                known = self.fn_params.get(target)
                if known is not None:
                    args = args[:len(known)]
                else:
                    while args and isinstance(args[-1], ir.Name) and \
                            args[-1].id in ARG_REGS:
                        args.pop()
                call = ir.Call(ir.Name(target), args)
                regs["rax"] = call
                # if next instr doesn't consume rax, still fine: expression
                # statement emitted only when value is discarded at ret/end
                state["pending_call"] = call
        elif mnemonic == "ret":
            value = ir.Name("rax") if state.get("reg_vars") and \
                "rax" in self.declared else regs.get("rax")
            if self.current_fn in ("main", "_start") or top_level:
                if value is not None and not (
                        isinstance(value, ir.Literal) and value.value == 0):
                    if top_level or self.current_fn == "_start":
                        stmts.append(ir.Print([value]))
                    else:
                        stmts.append(ir.Return(value))
            elif value is not None:
                stmts.append(ir.Return(value))
            return end
        elif mnemonic in ("leave", "nop", "syscall"):
            pass
        elif mnemonic == "jmp":
            target = ops[0] if ops else ""
            if target in self.label_index and \
                    i < self.label_index[target] <= end:
                return self.label_index[target] + 1
        elif mnemonic.startswith("j"):
            pass  # handled by if/loop lifting; stray jumps ignored
        else:
            self.warn(f"assembly instruction '{mnemonic}' not in the "
                      "supported subset; skipped")
        return None


def parse_asm(source):
    parser = _AsmParser(source)
    program, warnings = parser.parse()
    return program, warnings


# ------------------------------------------------------------ machine code
_REGS = {"rax": 0, "rcx": 1, "rdx": 2, "rbx": 3, "rsp": 4, "rbp": 5,
         "rsi": 6, "rdi": 7, "r8": 8, "r9": 9, "r10": 10, "r11": 11,
         "r12": 12, "r13": 13, "r14": 14, "r15": 15}
_REG_NAMES = {v: k for k, v in _REGS.items()}
_BYTE_REGS = {"al": 0, "cl": 1, "dl": 2, "bl": 3}
_CC = {"o": 0, "no": 1, "b": 2, "ae": 3, "e": 4, "ne": 5, "be": 6, "a": 7,
       "s": 8, "ns": 9, "p": 10, "np": 11, "l": 12, "ge": 13, "le": 14,
       "g": 15}
_CC_NAMES = {v: k for k, v in _CC.items()}
_ALU = {"add": 0, "or": 1, "adc": 2, "sbb": 3, "and": 4, "sub": 5,
        "xor": 6, "cmp": 7}


def _rex(w=1, r=0, x=0, b=0):
    return bytes([0x40 | (w << 3) | (r << 2) | (x << 1) | b])


def _modrm(mod, reg, rm):
    return bytes([(mod << 6) | ((reg & 7) << 3) | (rm & 7)])


def _encode_instr(mnemonic, operands, addr, labels, data_labels):
    """Encode one instruction; labels maps name->offset (code) and
    data_labels name->offset for data/bss. Returns bytes."""
    ops = [o.strip() for o in operands.split(",")] if operands else []
    norm = {"eax": "rax", "ebx": "rbx", "ecx": "rcx", "edx": "rdx",
            "esi": "rsi", "edi": "rdi", "esp": "rsp", "ebp": "rbp"}
    ops = [norm.get(o, o) for o in ops]

    def imm(text):
        return int(text, 0)

    def is_reg(text):
        return text in _REGS

    def mem_parts(text):
        inner = text.strip()[1:-1].strip()
        return inner

    if mnemonic == "ret":
        return b"\xc3"
    if mnemonic == "leave":
        return b"\xc9"
    if mnemonic == "nop":
        return b"\x90"
    if mnemonic == "syscall":
        return b"\x0f\x05"
    if mnemonic == "cqo":
        return b"\x48\x99"
    if mnemonic in ("push", "pop"):
        reg = _REGS[ops[0]]
        prefix = b"\x41" if reg >= 8 else b""
        return prefix + bytes([(0x50 if mnemonic == "push" else 0x58)
                               + (reg & 7)])
    if mnemonic == "jmp" or mnemonic == "call" or \
            (mnemonic.startswith("j") and mnemonic[1:] in _CC):
        target = labels.get(ops[0])
        if target is None:
            raise ConversionError(f"unknown label '{ops[0]}' in machine "
                                  "code subset")
        if mnemonic == "jmp":
            return b"\xe9" + struct.pack("<i", target - (addr + 5))
        if mnemonic == "call":
            return b"\xe8" + struct.pack("<i", target - (addr + 5))
        return bytes([0x0f, 0x80 + _CC[mnemonic[1:]]]) + \
            struct.pack("<i", target - (addr + 6))
    if mnemonic.startswith("set") and mnemonic[3:] in _CC:
        return bytes([0x0f, 0x90 + _CC[mnemonic[3:]]]) + \
            _modrm(3, 0, _BYTE_REGS[ops[0]])
    if mnemonic == "movzx":
        return _rex(1) + b"\x0f\xb6" + _modrm(3, _REGS[ops[0]],
                                              _BYTE_REGS[ops[1]])
    if mnemonic in ("inc", "dec", "neg", "not", "idiv", "div"):
        sub = {"inc": 0, "dec": 1, "not": 2, "neg": 3,
               "div": 6, "idiv": 7}[mnemonic]
        reg = _REGS[ops[0]]
        opcode = b"\xff" if mnemonic in ("inc", "dec") else b"\xf7"
        return _rex(1, b=reg >> 3) + opcode + _modrm(3, sub, reg)
    if mnemonic in ("shl", "sar", "shr"):
        sub = {"shl": 4, "shr": 5, "sar": 7}[mnemonic]
        reg = _REGS[ops[0]]
        return _rex(1, b=reg >> 3) + b"\xd3" + _modrm(3, sub, reg)
    if mnemonic == "imul" and len(ops) == 2:
        dst, src = _REGS[ops[0]], _REGS[ops[1]]
        return _rex(1, r=dst >> 3, b=src >> 3) + b"\x0f\xaf" + \
            _modrm(3, dst, src)
    if mnemonic == "lea" and len(ops) == 2:
        dst = _REGS[ops[0]]
        inner = mem_parts(ops[1])
        m = re.fullmatch(r"(?:rel )?(\w+)", inner)
        if m:
            target = data_labels.get(m.group(1), labels.get(m.group(1)))
            if target is None:
                raise ConversionError(f"unknown label '{m.group(1)}'")
            disp = target - (addr + 7)
            return _rex(1, r=dst >> 3) + b"\x8d" + _modrm(0, dst, 5) + \
                struct.pack("<i", disp)
        m = re.fullmatch(r"rbp ([+-]) (\d+)", inner)
        if m:
            disp = int(m.group(2)) * (1 if m.group(1) == "+" else -1)
            return _rex(1, r=dst >> 3) + b"\x8d" + _modrm(1, dst, 5) + \
                struct.pack("<b", disp)
        m = re.fullmatch(r"rsp \+ (\d+)", inner)
        if m:
            return _rex(1, r=dst >> 3) + b"\x8d" + _modrm(1, dst, 4) + \
                b"\x24" + struct.pack("<b", int(m.group(1)))
        m = re.fullmatch(r"(\w+) ([+-]) (\d+)", inner)
        if m and m.group(1) in _REGS:
            base = _REGS[m.group(1)]
            disp = int(m.group(3)) * (1 if m.group(2) == "+" else -1)
            return _rex(1, r=dst >> 3, b=base >> 3) + b"\x8d" + \
                _modrm(1, dst, base) + struct.pack("<b", disp)
        raise ConversionError(f"lea operand '{ops[1]}' not in machine "
                              "code subset")
    if mnemonic == "mov" and len(ops) == 2:
        dst, src = ops
        byte_dst = dst.startswith("byte ")
        if byte_dst:
            dst = dst[5:].strip()
        if is_reg(dst) and re.fullmatch(r"-?\d+|0x[0-9a-fA-F]+", src):
            reg, value = _REGS[dst], imm(src)
            if -2**31 <= value < 2**31:
                return _rex(1, b=reg >> 3) + b"\xc7" + _modrm(3, 0, reg) + \
                    struct.pack("<i", value)
            return _rex(1, b=reg >> 3) + bytes([0xb8 + (reg & 7)]) + \
                struct.pack("<q", value)
        if is_reg(dst) and is_reg(src):
            d, s = _REGS[dst], _REGS[src]
            return _rex(1, r=s >> 3, b=d >> 3) + b"\x89" + _modrm(3, s, d)
        if dst in _BYTE_REGS and src.startswith("["):
            inner = mem_parts(src)
            m = re.fullmatch(r"(\w+) \+ (\w+)", inner)
            if m:
                base, index = _REGS[m.group(1)], _REGS[m.group(2)]
                sib = bytes([(0 << 6) | ((index & 7) << 3) | (base & 7)])
                return b"\x8a" + _modrm(0, _BYTE_REGS[dst], 4) + sib
        if dst.startswith("[") and src in _BYTE_REGS:
            inner = mem_parts(dst)
            if re.fullmatch(r"\w+", inner):
                base = _REGS[inner]
                return _rex(0, r=_BYTE_REGS[src] >> 3, b=base >> 3) + \
                    b"\x88" + _modrm(0, _BYTE_REGS[src], base)
            m = re.fullmatch(r"rsp \+ (\d+)", inner)
            if m:
                return b"\x88" + _modrm(1, _BYTE_REGS[src], 4) + b"\x24" + \
                    struct.pack("<b", int(m.group(1)))
            raise ConversionError(f"mov operand '{dst}' not in subset")
        if byte_dst and dst.startswith("["):
            inner = mem_parts(dst)
            value = imm(src)
            if re.fullmatch(r"\w+", inner):
                base = _REGS[inner]
                return _rex(0, b=base >> 3) + b"\xc6" + _modrm(0, 0, base) + \
                    struct.pack("<b", value)
            raise ConversionError(f"mov operand '{dst}' not in subset")
        if is_reg(dst) and src.startswith("["):
            reg = _REGS[dst]
            inner = mem_parts(src)
            m = re.fullmatch(r"rbp - (\d+)", inner)
            if m:
                return _rex(1, r=reg >> 3) + b"\x8b" + _modrm(1, reg, 5) + \
                    struct.pack("<b", -int(m.group(1)))
            m = re.fullmatch(r"(?:rel )?(\w+)", inner)
            if m and m.group(1) not in _REGS:
                target = data_labels.get(m.group(1), labels.get(m.group(1)))
                if target is None:
                    raise ConversionError(f"unknown label '{m.group(1)}'")
                return _rex(1, r=reg >> 3) + b"\x8b" + _modrm(0, reg, 5) + \
                    struct.pack("<i", target - (addr + 7))
            m = re.fullmatch(r"(\w+) \+ (\w+) \* 8", inner)
            if m:
                base, index = _REGS[m.group(1)], _REGS[m.group(2)]
                sib = bytes([(3 << 6) | ((index & 7) << 3) | (base & 7)])
                return _rex(1, r=reg >> 3, x=index >> 3, b=base >> 3) + \
                    b"\x8b" + _modrm(0, reg, 4) + sib
            raise ConversionError(f"mov operand '{src}' not in subset")
        if dst.startswith("[") and is_reg(src):
            reg = _REGS[src]
            inner = mem_parts(dst)
            m = re.fullmatch(r"rbp - (\d+)", inner)
            if m:
                return _rex(1, r=reg >> 3) + b"\x89" + _modrm(1, reg, 5) + \
                    struct.pack("<b", -int(m.group(1)))
            m = re.fullmatch(r"(?:rel )?(\w+)", inner)
            if m and m.group(1) not in _REGS:
                target = data_labels.get(m.group(1), labels.get(m.group(1)))
                if target is None:
                    raise ConversionError(f"unknown label '{m.group(1)}'")
                return _rex(1, r=reg >> 3) + b"\x89" + _modrm(0, reg, 5) + \
                    struct.pack("<i", target - (addr + 7))
            m = re.fullmatch(r"(\w+) \+ (\w+) \* 8", inner)
            if m:
                base, index = _REGS[m.group(1)], _REGS[m.group(2)]
                sib = bytes([(3 << 6) | ((index & 7) << 3) | (base & 7)])
                return _rex(1, r=reg >> 3, x=index >> 3, b=base >> 3) + \
                    b"\x89" + _modrm(0, reg, 4) + sib
            raise ConversionError(f"mov operand '{dst}' not in subset")
    if mnemonic in _ALU and len(ops) == 2:
        dst, src = ops
        if dst in _BYTE_REGS and re.fullmatch(r"-?\d+", src):
            if dst == "al":
                opcode = 0x04 + _ALU[mnemonic] * 8
                return bytes([opcode, imm(src) & 0xff])
            return b"\x80" + _modrm(3, _ALU[mnemonic],
                                     _BYTE_REGS[dst]) + \
                bytes([imm(src) & 0xff])
        if is_reg(dst) and is_reg(src):
            d, s = _REGS[dst], _REGS[src]
            opcode = 0x01 + _ALU[mnemonic] * 8
            return _rex(1, r=s >> 3, b=d >> 3) + bytes([opcode]) + \
                _modrm(3, s, d)
        if is_reg(dst) and re.fullmatch(r"-?\d+|0x[0-9a-fA-F]+", src):
            d, value = _REGS[dst], imm(src)
            if -128 <= value <= 127:
                return _rex(1, b=d >> 3) + b"\x83" + \
                    _modrm(3, _ALU[mnemonic], d) + struct.pack("<b", value)
            return _rex(1, b=d >> 3) + b"\x81" + \
                _modrm(3, _ALU[mnemonic], d) + struct.pack("<i", value)
    raise ConversionError(f"instruction '{mnemonic} {operands}' is not in "
                          "the machine-code subset")


def assemble_to_bytes(asm_source):
    """Assemble the NASM subset to raw position-independent machine code
    (code, then .data, then zero-filled .bss)."""
    data, bss, items = _parse_asm_lines(asm_source)
    # data layout (strings with NUL), bss after data
    data_offsets, blob = {}, bytearray()
    for name, text in data.items():
        data_offsets[name] = len(blob)
        blob += text.encode() + b"\x00"
    bss_offsets = {}
    for name, count in bss.items():
        bss_offsets[name] = len(blob)
        blob += b"\x00" * (8 * count)
    # two passes for label addresses (instruction sizes are label-independent)
    class _DummyLabels(dict):
        def get(self, key, default=None):
            return super().get(key, 0)
    labels = {}
    # sizing pass: dummy label addresses (sizes are label-independent)
    addr = 0
    for item in items:
        if item[0] == "label":
            labels[item[1]] = addr
            continue
        _, mnemonic, operands, _comment = item
        encoded = _encode_instr(mnemonic, operands, addr,
                                _DummyLabels(labels), _DummyLabels())
        addr += len(encoded)
    data_labels = {name: off + addr for name, off in
                   {**data_offsets, **bss_offsets}.items()}
    # final pass with correct data label addresses
    addr, code = 0, bytearray()
    for item in items:
        if item[0] == "label":
            labels[item[1]] = addr
            continue
        _, mnemonic, operands, _comment = item
        encoded = _encode_instr(mnemonic, operands, addr, labels, data_labels)
        code += encoded
        addr += len(encoded)
    return bytes(code) + bytes(blob)


def hex_dump(data_bytes):
    lines = []
    for offset in range(0, len(data_bytes), 16):
        chunk = data_bytes[offset:offset + 16]
        hex_part = " ".join(f"{b:02x}" for b in chunk)
        lines.append(f"{offset:08x}  {hex_part:<47}")
    return "\n".join(lines) + ("\n" if lines else "")


def parse_hex_dump(text):
    """Accept a hex dump, plain hex string, or 0b binary text."""
    text = text.strip()
    if not text:
        return b""
    if re.fullmatch(r"[01\s]+", text) and len(text.replace(" ", "")
                                               .replace("\n", "")) % 8 == 0 \
            and len(text) > 16:
        bits = re.sub(r"\s+", "", text)
        return bytes(int(bits[i:i + 8], 2) for i in range(0, len(bits), 8))
    out = bytearray()
    for line in text.splitlines():
        line = re.sub(r"^\s*[0-9a-fA-F]{4,8}\s{2,}", "", line)
        line = line.split("|")[0]
        for token in line.split():
            if re.fullmatch(r"[0-9a-fA-F]{2}", token):
                out.append(int(token, 16))
            elif re.fullmatch(r"[0-9a-fA-F]+", token) and len(token) % 2 == 0:
                out += bytes.fromhex(token)
    if not out and re.fullmatch(r"[0-9a-fA-F\s]+", text):
        compact = re.sub(r"\s+", "", text)
        if len(compact) % 2 == 0:
            out = bytearray.fromhex(compact)
    return bytes(out)


def disassemble(code):
    """Decode the instruction subset to NASM-style text with labels."""
    instrs = []   # (offset, text, target_offset or None)
    i = 0
    truncated = None
    while i < len(code):
        try:
            text, size, target = _decode_instr(code, i)
        except ConversionError:
            if not instrs:
                raise
            truncated = i
            break
        instrs.append((i, text, target))
        i += size
    targets = {t for _o, _t, t in instrs if t is not None}
    lines = []
    for offset, text, target in instrs:
        if offset in targets:
            lines.append(f"L{offset}:")
        if target is not None:
            text = text.replace("@TARGET@", f"L{target}")
        lines.append(f"    {text}")
    if truncated is not None:
        lines.append(f"    ; ... data / unsupported bytes from offset "
                     f"{truncated} not disassembled")
    return "\n".join(lines) + "\n"


def _decode_instr(code, i):
    start = i
    rex = 0
    if i < len(code) and 0x40 <= code[i] <= 0x4f:
        rex = code[i]
        i += 1
    if i >= len(code):
        raise ConversionError(f"truncated instruction at offset {start}")
    op = code[i]
    i += 1
    rex_r = (rex >> 2) & 1
    rex_x = (rex >> 1) & 1
    rex_b = rex & 1

    def reg_name(n, byte=False):
        if byte:
            return {0: "al", 1: "cl", 2: "dl", 3: "bl"}.get(n, f"r{n}b")
        return _REG_NAMES[n]

    def modrm_operands(byte=False):
        nonlocal i
        modrm = code[i]
        i += 1
        mod, reg, rm = modrm >> 6, ((modrm >> 3) & 7) | (rex_r << 3), \
            (modrm & 7) | (rex_b << 3)
        if mod == 3:
            return reg, reg_name(rm, byte)
        if rm & 7 == 4 and mod != 3:
            sib = code[i]
            i += 1
            scale, index, base = sib >> 6, ((sib >> 3) & 7) | (rex_x << 3), \
                (sib & 7) | (rex_b << 3)
            text = f"[{reg_name(base)} + {reg_name(index)}"
            if scale:
                text += f" * {1 << scale}"
            text += "]"
            return reg, text
        if mod == 0 and (rm & 7) == 5:
            disp = struct.unpack_from("<i", code, i)[0]
            i += 4
            return reg, f"[rel data_{i + disp}]"
        if mod == 1:
            disp = struct.unpack_from("<b", code, i)[0]
            i += 1
            sign = "+" if disp >= 0 else "-"
            if (rm & 7) == 4:
                sib = code[i - 1]  # not expected in subset
                return reg, f"[rsp {sign} {abs(disp)}]"
            return reg, f"[{reg_name(rm)} {sign} {abs(disp)}]"
        if mod == 2:
            disp = struct.unpack_from("<i", code, i)[0]
            i += 4
            return reg, f"[{reg_name(rm)} + {disp}]"
        return reg, f"[{reg_name(rm)}]"

    if op == 0xc3:
        return "ret", i - start, None
    if op == 0xc9:
        return "leave", i - start, None
    if op == 0x90:
        return "nop", i - start, None
    if op == 0x0f:
        op2 = code[i]
        i += 1
        if op2 == 0x05:
            return "syscall", i - start, None
        if 0x80 <= op2 <= 0x8f:
            disp = struct.unpack_from("<i", code, i)[0]
            i += 4
            return f"j{_CC_NAMES[op2 - 0x80]} @TARGET@", i - start, i + disp
        if 0x90 <= op2 <= 0x9f:
            reg, rm = modrm_operands(byte=True)
            return f"set{_CC_NAMES[op2 - 0x90]} {rm}", i - start, None
        if op2 == 0xaf:
            reg, rm = modrm_operands()
            return f"imul {reg_name(reg)}, {rm}", i - start, None
        if op2 == 0xb6:
            reg, rm = modrm_operands(byte=True)
            return f"movzx {reg_name(reg)}, {rm}", i - start, None
        raise ConversionError(f"unsupported opcode 0f {op2:02x} at {start}")
    if 0x50 <= op <= 0x57:
        return f"push {reg_name((op - 0x50) | (rex_b << 3))}", i - start, None
    if 0x58 <= op <= 0x5f:
        return f"pop {reg_name((op - 0x58) | (rex_b << 3))}", i - start, None
    if op in (0xe8, 0xe9):
        disp = struct.unpack_from("<i", code, i)[0]
        i += 4
        name = "call" if op == 0xe8 else "jmp"
        return f"{name} @TARGET@", i - start, i + disp
    if op in (0xeb,) or 0x70 <= op <= 0x7f:
        disp = struct.unpack_from("<b", code, i)[0]
        i += 1
        name = "jmp" if op == 0xeb else f"j{_CC_NAMES[op - 0x70]}"
        return f"{name} @TARGET@", i - start, i + disp
    if 0xb8 <= op <= 0xbf:
        if rex & 8:
            value = struct.unpack_from("<q", code, i)[0]
            i += 8
        else:
            value = struct.unpack_from("<i", code, i)[0]
            i += 4
        return f"mov {reg_name((op - 0xb8) | (rex_b << 3))}, {value}", \
            i - start, None
    if op == 0x99:
        return "cqo", i - start, None
    if op == 0xff:
        reg, rm = modrm_operands()
        sub = (code[start + (1 if rex else 0) + 1] >> 3) & 7
        return f"{'inc' if sub == 0 else 'dec'} {rm}", i - start, None
    if op == 0xf7:
        reg, rm = modrm_operands()
        names = {0: "test", 2: "not", 3: "neg", 6: "div", 7: "idiv"}
        sub = (code[start + (1 if rex else 0) + 1] >> 3) & 7
        if sub == 0:
            value = struct.unpack_from("<i", code, i)[0]
            i += 4
            return f"test {rm}, {value}", i - start, None
        return f"{names.get(sub, 'f7')} {rm}", i - start, None
    if op in (0xd3, 0xc1):
        reg, rm = modrm_operands()
        sub = (code[start + (1 if rex else 0) + 1] >> 3) & 7
        name = {4: "shl", 5: "shr", 7: "sar"}.get(sub, "shift")
        if op == 0xd3:
            return f"{name} {rm}, cl", i - start, None
        value = code[i]
        i += 1
        return f"{name} {rm}, {value}", i - start, None
    if op == 0x8d:
        reg, rm = modrm_operands()
        return f"lea {reg_name(reg)}, {rm}", i - start, None
    if op in (0x89, 0x8b, 0x88, 0x8a):
        byte = op in (0x88, 0x8a)
        reg, rm = modrm_operands(byte=byte)
        if op in (0x89, 0x88):
            return f"mov {rm}, {reg_name(reg, byte)}", i - start, None
        return f"mov {reg_name(reg, byte)}, {rm}", i - start, None
    if op == 0xc7:
        reg, rm = modrm_operands()
        value = struct.unpack_from("<i", code, i)[0]
        i += 4
        return f"mov {rm}, {value}", i - start, None
    if op == 0xc6:
        reg, rm = modrm_operands(byte=True)
        value = code[i]
        i += 1
        return f"mov byte {rm}, {value}", i - start, None
    if op == 0x80:
        reg, rm = modrm_operands(byte=True)
        name = {v: k for k, v in _ALU.items()}[
            (code[start + (1 if rex else 0) + 1] >> 3) & 7]
        value = code[i]
        i += 1
        return f"{name} {rm}, {value}", i - start, None
    if op in (0x83, 0x81):
        reg, rm = modrm_operands()
        name = {v: k for k, v in _ALU.items()}[
            (code[start + (1 if rex else 0) + 1] >> 3) & 7]
        if op == 0x83:
            value = struct.unpack_from("<b", code, i)[0]
            i += 1
        else:
            value = struct.unpack_from("<i", code, i)[0]
            i += 4
        return f"{name} {rm}, {value}", i - start, None
    if op % 8 == 1 and op <= 0x3d:
        name = {v: k for k, v in _ALU.items()}[op >> 3]
        reg, rm = modrm_operands()
        return f"{name} {rm}, {reg_name(reg)}", i - start, None
    if op % 8 == 4 and op <= 0x3c:
        name = {v: k for k, v in _ALU.items()}[op >> 3]
        value = code[i]
        i += 1
        return f"{name} al, {value}", i - start, None
    raise ConversionError(f"unsupported opcode {op:02x} at offset {start}; "
                          "only the LangBridge machine-code subset can "
                          "be disassembled")


def generate_binary(program):
    asm_source, warnings = generate_asm(program)
    code = assemble_to_bytes(asm_source)
    return code, warnings


def parse_binary(code):
    """Lift simple machine code to IR via disassembly + asm parser."""
    asm_source = disassemble(code)
    program, warnings = parse_asm(asm_source)
    warnings = ["binary source: only the LangBridge x86-64 instruction "
                "subset was disassembled and lifted; arbitrary binaries "
                "cannot be recovered as high-level code"] + warnings
    return program, warnings


def wrap_elf(code, base=0x400000):
    """Wrap raw machine code in a minimal ELF64 executable (for running
    generated code; the binary target itself stays raw bytes)."""
    ehdr_size, phdr_size = 64, 56
    entry = base + ehdr_size + phdr_size
    total = ehdr_size + phdr_size + len(code)
    ehdr = struct.pack("<16sHHIQQQIHHHHHH",
                       b"\x7fELF\x02\x01\x01" + b"\x00" * 9,
                       2, 0x3e, 1, entry, ehdr_size, 0, 0,
                       ehdr_size, phdr_size, 1, 0, 0, 0)
    phdr = struct.pack("<IIQQQQQQ", 1, 7, 0, base, base, total, total, 0x1000)
    return ehdr + phdr + code
