"""Intermediate representation shared by every LangBridge front/back end.

The IR deliberately models the common teaching-code subset shared by
C, Python and JavaScript rather than any one language in full.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional


# ---------------------------------------------------------------- expressions
@dataclass
class Literal:
    value: Any  # int | float | str | bool | None


@dataclass
class Name:
    id: str


@dataclass
class BinOp:
    op: str  # + - * / // % ** == != < <= > >= && || & | ^ << >>
    left: Any
    right: Any


@dataclass
class UnaryOp:
    op: str  # - + ! ~ ++x --x x++ x--
    operand: Any


@dataclass
class Call:
    func: Any  # Name or Member
    args: list = field(default_factory=list)


@dataclass
class Member:
    obj: Any
    attr: str


@dataclass
class Index:
    obj: Any
    index: Any


@dataclass
class ListLit:
    items: list = field(default_factory=list)


@dataclass
class Ternary:
    cond: Any
    then: Any
    otherwise: Any


# ----------------------------------------------------------------- statements
@dataclass
class Comment:
    text: str


@dataclass
class VarDecl:
    name: str
    init: Any = None
    type_hint: Optional[str] = None  # int | float | str | bool | void | list


@dataclass
class Assign:
    target: Any  # Name or Index
    value: Any
    op: str = "="  # = += -= *= /= %=


@dataclass
class ExprStmt:
    expr: Any


@dataclass
class Print:
    args: list = field(default_factory=list)


@dataclass
class If:
    cond: Any
    body: list = field(default_factory=list)
    orelse: list = field(default_factory=list)


@dataclass
class While:
    cond: Any
    body: list = field(default_factory=list)


@dataclass
class For:
    """C-style for (init; cond; step). init/step are statements or None."""
    init: Any = None
    cond: Any = None
    step: Any = None
    body: list = field(default_factory=list)


@dataclass
class ForRange:
    var: str
    start: Any
    stop: Any
    step: Any = None
    body: list = field(default_factory=list)


@dataclass
class ForEach:
    var: str
    iterable: Any
    body: list = field(default_factory=list)


@dataclass
class Function:
    name: str
    params: list = field(default_factory=list)  # list[(name, type_hint|None, default|None)]
    body: list = field(default_factory=list)
    return_type: Optional[str] = None


@dataclass
class Return:
    value: Any = None


@dataclass
class Break:
    pass


@dataclass
class Continue:
    pass


@dataclass
class Program:
    body: list = field(default_factory=list)


class ConversionError(Exception):
    """Raised when source code cannot be parsed into the supported subset."""


@dataclass
class ConversionResult:
    code: str
    warnings: list = field(default_factory=list)
    source_language: str = ""
    target_language: str = ""
