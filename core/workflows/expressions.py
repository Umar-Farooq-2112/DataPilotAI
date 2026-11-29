"""The expression language for `condition.expr` and static path checks (R5, ADR-004).

A small, safe, statically analyzable grammar parsed by a hand-written recursive-descent parser.
There is no `eval`, no `exec`, no third-party expression evaluator and no access to Python
objects: every path segment is resolved by plain dict/list lookups against a JSON-like context
built by the caller, so there is nothing resembling an attribute, a class or a module to reach,
even for adversarial input like `__import__` or `(1).__class__` (the grammar has no
attribute-access-on-arbitrary-expression syntax at all; only an identifier-rooted path may have
dotted/indexed segments).

Grammar (R5)::

    expr     := or
    or       := and ("or" and)*
    and      := not ("and" not)*
    not      := "not" not | cmp
    cmp      := sum (("==" | "!=" | "<" | "<=" | ">" | ">=" | "in" | "not" "in") sum)?
    sum      := term (("+" | "-") term)*
    term     := unary (("*" | "/" | "%") unary)*
    unary    := "-" unary | primary
    primary  := NUMBER | STRING | "true" | "false" | "null" | list | call | path | "(" expr ")"
    list     := "[" (expr ("," expr)*)? "]"
    call     := IDENT "(" (expr ("," expr)*)? ")"
    path     := IDENT ("." IDENT | "[" INT "]")*
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

MAX_EXPR_LENGTH = 500
MAX_AST_DEPTH = 20
MAX_EVAL_STEPS = 1000

_FUNCTIONS: dict[str, tuple[int, int]] = {
    # name -> (min_arity, max_arity); -1 means unbounded
    "len": (1, 1),
    "is_null": (1, 1),
    "contains": (2, 2),
    "lower": (1, 1),
    "upper": (1, 1),
    "coalesce": (1, -1),
    "abs": (1, 1),
}

_KEYWORDS = {"and", "or", "not", "in", "true", "false", "null"}


class ExpressionError(Exception):
    """Base class for every error raised by this module."""


class ExpressionSyntaxError(ExpressionError):
    """Raised by `parse` for malformed input or a limit violation."""


class PathNotFound(ExpressionError):
    """Raised by `evaluate` when a path cannot be resolved against the context."""


class ExpressionTypeError(ExpressionError):
    """Raised by `evaluate` for an operation on incompatible types (comparisons, arithmetic)."""


# --------------------------------------------------------------------------------------
# Tokenizer
# --------------------------------------------------------------------------------------

_TOKEN_SPEC = [
    ("WS", r"[ \t\r\n]+"),
    ("NUMBER", r"\d+\.\d+|\d+"),
    ("STRING", r"'(?:\\.|[^'\\])*'|\"(?:\\.|[^\"\\])*\""),
    ("OP", r"==|!=|<=|>=|&&|\|\||[()\[\],.+\-*/%<>]"),
    ("IDENT", r"[A-Za-z_][A-Za-z0-9_]*"),
]
_TOKEN_RE = re.compile("|".join(f"(?P<{name}>{pattern})" for name, pattern in _TOKEN_SPEC))


@dataclass(frozen=True)
class Token:
    kind: str
    value: str
    pos: int


def _tokenize(text: str) -> list[Token]:
    tokens: list[Token] = []
    pos = 0
    length = len(text)
    while pos < length:
        match = _TOKEN_RE.match(text, pos)
        if match is None:
            raise ExpressionSyntaxError(f"unexpected character {text[pos]!r} at position {pos}")
        kind = match.lastgroup
        value = match.group()
        if kind != "WS":
            tokens.append(Token(kind or "", value, pos))
        pos = match.end()
    tokens.append(Token("EOF", "", length))
    return tokens


# --------------------------------------------------------------------------------------
# AST
# --------------------------------------------------------------------------------------


class Node:
    """Base class for every AST node. `depth` is set by the parser for the depth-limit check."""


@dataclass(frozen=True)
class Lit(Node):
    value: Any


@dataclass(frozen=True)
class ListLit(Node):
    items: tuple[Node, ...]


@dataclass(frozen=True)
class Path(Node):
    segments: tuple[str | int, ...]  # first segment is always a str (the root identifier)


@dataclass(frozen=True)
class Call(Node):
    name: str
    args: tuple[Node, ...]


@dataclass(frozen=True)
class UnaryOp(Node):
    op: Literal["-", "not"]
    operand: Node


@dataclass(frozen=True)
class BinOp(Node):
    op: str  # "+", "-", "*", "/", "%"
    left: Node
    right: Node


@dataclass(frozen=True)
class Compare(Node):
    op: str  # "==", "!=", "<", "<=", ">", ">=", "in", "not in"
    left: Node
    right: Node


@dataclass(frozen=True)
class BoolOp(Node):
    op: Literal["and", "or"]
    operands: tuple[Node, ...]


Ast = Node


# --------------------------------------------------------------------------------------
# Parser
# --------------------------------------------------------------------------------------


class _Parser:
    """Recursive-descent parser. Grammar-rule recursion (seven levels for every expression, by
    design of the grammar) is not the thing `MAX_AST_DEPTH` limits — `parse()` measures the actual
    AST tree depth afterwards, which is what R5 and the adversarial corpus (deep nesting, huge
    repetition via long chains) care about. `_PAREN_BUDGET` is a coarse parse-time guard against
    pathological input (e.g. 250 nested `(`) so the parser itself cannot blow the Python recursion
    stack before the AST-depth check ever runs."""

    _PAREN_BUDGET = 40

    def __init__(self, tokens: list[Token], text: str) -> None:
        self.tokens = tokens
        self.text = text
        self.i = 0
        self.paren_depth = 0

    def peek(self) -> Token:
        return self.tokens[self.i]

    def advance(self) -> Token:
        tok = self.tokens[self.i]
        self.i += 1
        return tok

    def expect(self, kind: str, value: str | None = None) -> Token:
        tok = self.peek()
        if tok.kind != kind or (value is not None and tok.value != value):
            expected = value or kind
            raise ExpressionSyntaxError(
                f"expected {expected!r} at position {tok.pos}, found {tok.value!r}"
            )
        return self.advance()

    def at(self, kind: str, value: str | None = None) -> bool:
        tok = self.peek()
        if tok.kind != kind:
            return False
        return value is None or tok.value == value

    def at_ident(self, *values: str) -> bool:
        tok = self.peek()
        return tok.kind == "IDENT" and tok.value in values

    def parse_expr(self) -> Node:
        return self.parse_or()

    def parse_or(self) -> Node:
        operands = [self.parse_and()]
        while self.at_ident("or"):
            self.advance()
            operands.append(self.parse_and())
        return operands[0] if len(operands) == 1 else BoolOp("or", tuple(operands))

    def parse_and(self) -> Node:
        operands = [self.parse_not()]
        while self.at_ident("and"):
            self.advance()
            operands.append(self.parse_not())
        return operands[0] if len(operands) == 1 else BoolOp("and", tuple(operands))

    def parse_not(self) -> Node:
        if self.at_ident("not"):
            self.advance()
            return UnaryOp("not", self.parse_not())
        return self.parse_cmp()

    _CMP_OPS = {"==", "!=", "<", "<=", ">", ">="}

    def parse_cmp(self) -> Node:
        left = self.parse_sum()
        if self.at("OP") and self.peek().value in self._CMP_OPS:
            op = self.advance().value
            right = self.parse_sum()
            return Compare(op, left, right)
        if self.at_ident("in"):
            self.advance()
            right = self.parse_sum()
            return Compare("in", left, right)
        if self.at_ident("not"):
            # lookahead for "not in"
            saved = self.i
            self.advance()
            if self.at_ident("in"):
                self.advance()
                right = self.parse_sum()
                return Compare("not in", left, right)
            self.i = saved
        return left

    def parse_sum(self) -> Node:
        node = self.parse_term()
        while self.at("OP") and self.peek().value in ("+", "-"):
            op = self.advance().value
            node = BinOp(op, node, self.parse_term())
        return node

    def parse_term(self) -> Node:
        node = self.parse_unary()
        while self.at("OP") and self.peek().value in ("*", "/", "%"):
            op = self.advance().value
            node = BinOp(op, node, self.parse_unary())
        return node

    def parse_unary(self) -> Node:
        if self.at("OP", "-"):
            self.advance()
            return UnaryOp("-", self.parse_unary())
        return self.parse_primary()

    def parse_primary(self) -> Node:
        tok = self.peek()
        if tok.kind == "NUMBER":
            self.advance()
            value: Any = float(tok.value) if "." in tok.value else int(tok.value)
            return Lit(value)
        if tok.kind == "STRING":
            self.advance()
            return Lit(_unescape_string(tok.value))
        if tok.kind == "IDENT" and tok.value in ("true", "false"):
            self.advance()
            return Lit(tok.value == "true")
        if tok.kind == "IDENT" and tok.value == "null":
            self.advance()
            return Lit(None)
        if tok.kind == "OP" and tok.value == "[":
            return self.parse_list()
        if tok.kind == "OP" and tok.value == "(":
            self.advance()
            self.paren_depth += 1
            if self.paren_depth > self._PAREN_BUDGET:
                raise ExpressionSyntaxError(
                    f"expression nesting exceeds {self._PAREN_BUDGET} parentheses"
                )
            node = self.parse_expr()
            self.paren_depth -= 1
            self.expect("OP", ")")
            return node
        if tok.kind == "IDENT" and tok.value not in _KEYWORDS:
            # could be a call or a path
            if self.tokens[self.i + 1].kind == "OP" and self.tokens[self.i + 1].value == "(":
                return self.parse_call()
            return self.parse_path()
        raise ExpressionSyntaxError(f"unexpected token {tok.value!r} at position {tok.pos}")

    def parse_list(self) -> Node:
        self.expect("OP", "[")
        items: list[Node] = []
        if not self.at("OP", "]"):
            items.append(self.parse_expr())
            while self.at("OP", ","):
                self.advance()
                items.append(self.parse_expr())
        self.expect("OP", "]")
        return ListLit(tuple(items))

    def parse_call(self) -> Node:
        name_tok = self.expect("IDENT")
        self.expect("OP", "(")
        args: list[Node] = []
        if not self.at("OP", ")"):
            args.append(self.parse_expr())
            while self.at("OP", ","):
                self.advance()
                args.append(self.parse_expr())
        self.expect("OP", ")")
        return Call(name_tok.value, tuple(args))

    def parse_path(self) -> Node:
        segments: list[str | int] = [self.expect("IDENT").value]
        while True:
            if self.at("OP", "."):
                self.advance()
                segments.append(self.expect("IDENT").value)
            elif self.at("OP", "["):
                self.advance()
                num = self.expect("NUMBER")
                if "." in num.value:
                    raise ExpressionSyntaxError("index must be an integer")
                self.expect("OP", "]")
                segments.append(int(num.value))
            else:
                break
        return Path(tuple(segments))


def _unescape_string(raw: str) -> str:
    body = raw[1:-1]
    out: list[str] = []
    i = 0
    while i < len(body):
        ch = body[i]
        if ch == "\\" and i + 1 < len(body):
            nxt = body[i + 1]
            out.append({"n": "\n", "t": "\t", "\\": "\\", "'": "'", '"': '"'}.get(nxt, nxt))
            i += 2
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def parse(text: str) -> Ast:
    if len(text) > MAX_EXPR_LENGTH:
        raise ExpressionSyntaxError(f"expression exceeds {MAX_EXPR_LENGTH} characters")
    tokens = _tokenize(text)
    parser = _Parser(tokens, text)
    try:
        ast = parser.parse_expr()
    except RecursionError as exc:
        raise ExpressionSyntaxError(
            "expression nesting exceeds the parser's recursion limit"
        ) from exc
    if not parser.at("EOF"):
        tok = parser.peek()
        raise ExpressionSyntaxError(
            f"unexpected trailing token {tok.value!r} at position {tok.pos}"
        )
    depth = _ast_depth(ast)
    if depth > MAX_AST_DEPTH:
        raise ExpressionSyntaxError(f"expression AST depth {depth} exceeds {MAX_AST_DEPTH}")
    return ast


def _ast_depth(node: Node) -> int:
    children = _children(node)
    if not children:
        return 1
    return 1 + max(_ast_depth(child) for child in children)


def _children(node: Node) -> tuple[Node, ...]:
    if isinstance(node, Lit) or isinstance(node, Path):
        return ()
    if isinstance(node, ListLit):
        return node.items
    if isinstance(node, Call):
        return node.args
    if isinstance(node, UnaryOp):
        return (node.operand,)
    if isinstance(node, BinOp):
        return (node.left, node.right)
    if isinstance(node, Compare):
        return (node.left, node.right)
    if isinstance(node, BoolOp):
        return node.operands
    raise AssertionError(f"unhandled node type {type(node)!r}")  # pragma: no cover


# --------------------------------------------------------------------------------------
# Static check
# --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Issue:
    kind: Literal[
        "unknown_function", "wrong_arity", "unresolved_path", "scope_violation", "type_error"
    ]
    message: str


@dataclass(frozen=True)
class Scope:
    """Maps a path's root identifier to the field names allowed as its second segment. `None` as
    the allowed-fields value means any second segment is allowed (used for loop vars, where the
    only two valid second segments are already fixed by the caller to `{"item", "index"}`, so this
    is not actually used that way in practice, but kept for forward compatibility)."""

    roots: Mapping[str, frozenset[str] | None]


def check(ast: Ast, scope: Scope) -> list[Issue]:
    issues: list[Issue] = []
    _check_node(ast, scope, issues)
    return issues


def check_path(path: Path, scope: Scope) -> list[Issue]:
    """Scope-check a single bare `Path` (used for `Path`-typed config fields and template paths,
    which are not full expressions)."""
    issues: list[Issue] = []
    _check_node(path, scope, issues)
    return issues


def _check_node(node: Node, scope: Scope, issues: list[Issue]) -> None:
    if isinstance(node, Lit):
        return
    if isinstance(node, ListLit):
        for item in node.items:
            _check_node(item, scope, issues)
        return
    if isinstance(node, Path):
        root = node.segments[0]
        assert isinstance(root, str)
        if root not in scope.roots:
            issues.append(Issue("unresolved_path", f"{_path_text(node)}: {root!r} is not in scope"))
            return
        allowed = scope.roots[root]
        if allowed is not None and len(node.segments) >= 2:
            second = node.segments[1]
            if isinstance(second, str) and second not in allowed:
                issues.append(
                    Issue(
                        "scope_violation",
                        f"{_path_text(node)}: {root!r} has no field {second!r}",
                    )
                )
        return
    if isinstance(node, Call):
        if node.name not in _FUNCTIONS:
            issues.append(Issue("unknown_function", f"unknown function {node.name!r}"))
        else:
            min_arity, max_arity = _FUNCTIONS[node.name]
            n = len(node.args)
            if n < min_arity or (max_arity != -1 and n > max_arity):
                arity_text = _arity_text(min_arity, max_arity)
                issues.append(
                    Issue(
                        "wrong_arity",
                        f"{node.name!r} takes {arity_text} argument(s), got {n}",
                    )
                )
        for arg in node.args:
            _check_node(arg, scope, issues)
        return
    if isinstance(node, UnaryOp):
        _check_node(node.operand, scope, issues)
        return
    if isinstance(node, BinOp):
        _check_node(node.left, scope, issues)
        _check_node(node.right, scope, issues)
        return
    if isinstance(node, Compare):
        _check_node(node.left, scope, issues)
        _check_node(node.right, scope, issues)
        return
    if isinstance(node, BoolOp):
        for operand in node.operands:
            _check_node(operand, scope, issues)
        return
    raise AssertionError(f"unhandled node type {type(node)!r}")  # pragma: no cover


def _arity_text(min_arity: int, max_arity: int) -> str:
    if max_arity == -1:
        return f"at least {min_arity}"
    if min_arity == max_arity:
        return str(min_arity)
    return f"{min_arity}-{max_arity}"


def _path_text(path: Path) -> str:
    out = str(path.segments[0])
    for seg in path.segments[1:]:
        out += f"[{seg}]" if isinstance(seg, int) else f".{seg}"
    return out


# --------------------------------------------------------------------------------------
# Evaluation
# --------------------------------------------------------------------------------------

_Number = (int, float)


class _StepBudget:
    __slots__ = ("remaining",)

    def __init__(self, steps: int) -> None:
        self.remaining = steps

    def tick(self) -> None:
        self.remaining -= 1
        if self.remaining < 0:
            raise ExpressionError(f"expression exceeded {MAX_EVAL_STEPS} evaluation steps")


def evaluate(ast: Ast, context: Mapping[str, Any]) -> Any:
    budget = _StepBudget(MAX_EVAL_STEPS)
    return _eval(ast, context, budget)


def _eval(node: Node, context: Mapping[str, Any], budget: _StepBudget) -> Any:
    budget.tick()
    if isinstance(node, Lit):
        return node.value
    if isinstance(node, ListLit):
        return [_eval(item, context, budget) for item in node.items]
    if isinstance(node, Path):
        return _resolve_path(node, context)
    if isinstance(node, Call):
        args = [_eval(arg, context, budget) for arg in node.args]
        return _call(node.name, args)
    if isinstance(node, UnaryOp):
        if node.op == "not":
            return not _truthy(_eval(node.operand, context, budget))
        value = _eval(node.operand, context, budget)
        if not isinstance(value, _Number) or isinstance(value, bool):
            raise ExpressionTypeError("unary '-' requires a number")
        return -value
    if isinstance(node, BinOp):
        left = _eval(node.left, context, budget)
        right = _eval(node.right, context, budget)
        return _binop(node.op, left, right)
    if isinstance(node, Compare):
        left = _eval(node.left, context, budget)
        right = _eval(node.right, context, budget)
        return _compare(node.op, left, right)
    if isinstance(node, BoolOp):
        if node.op == "and":
            result: Any = True
            for operand in node.operands:
                result = _eval(operand, context, budget)
                if not _truthy(result):
                    return result
            return result
        else:
            result = False
            for operand in node.operands:
                result = _eval(operand, context, budget)
                if _truthy(result):
                    return result
            return result
    raise AssertionError(f"unhandled node type {type(node)!r}")  # pragma: no cover


def _truthy(value: Any) -> bool:
    return bool(value)


def _resolve_path(path: Path, context: Mapping[str, Any]) -> Any:
    root = path.segments[0]
    assert isinstance(root, str)  # the first segment is always the root identifier
    if root not in context:
        raise PathNotFound(f"{_path_text(path)}: {root!r} is not defined")
    current: Any = context[root]
    for seg in path.segments[1:]:
        if isinstance(seg, int):
            if not isinstance(current, Sequence) or isinstance(current, (str, bytes)):
                raise PathNotFound(
                    f"{_path_text(path)}: cannot index into {type(current).__name__}"
                )
            if seg < 0 or seg >= len(current):
                raise PathNotFound(f"{_path_text(path)}: index {seg} out of range")
            current = current[seg]
        else:
            if current is None:
                raise PathNotFound(f"{_path_text(path)}: {seg!r} accessed on null")
            if not isinstance(current, Mapping):
                raise PathNotFound(
                    f"{_path_text(path)}: cannot access {seg!r} on {type(current).__name__}"
                )
            if seg not in current:
                raise PathNotFound(f"{_path_text(path)}: no field {seg!r}")
            current = current[seg]
    return current


def _call(name: str, args: list[Any]) -> Any:
    if name == "len":
        (value,) = args
        if not isinstance(value, (str, list)):
            raise ExpressionTypeError("len() requires a string or list")
        return len(value)
    if name == "is_null":
        (value,) = args
        return value is None
    if name == "contains":
        haystack, needle = args
        if isinstance(haystack, str):
            if not isinstance(needle, str):
                raise ExpressionTypeError("contains() on a string requires a string needle")
            return needle in haystack
        if isinstance(haystack, list):
            return needle in haystack
        raise ExpressionTypeError("contains() requires a string or list haystack")
    if name == "lower":
        (value,) = args
        if not isinstance(value, str):
            raise ExpressionTypeError("lower() requires a string")
        return value.lower()
    if name == "upper":
        (value,) = args
        if not isinstance(value, str):
            raise ExpressionTypeError("upper() requires a string")
        return value.upper()
    if name == "coalesce":
        for value in args:
            if value is not None:
                return value
        return None
    if name == "abs":
        (value,) = args
        if not isinstance(value, _Number) or isinstance(value, bool):
            raise ExpressionTypeError("abs() requires a number")
        return abs(value)
    raise ExpressionError(f"unknown function {name!r}")  # pragma: no cover (checked statically)


def _is_num(value: Any) -> bool:
    return isinstance(value, _Number) and not isinstance(value, bool)


def _binop(op: str, left: Any, right: Any) -> Any:
    if op == "+":
        if _is_num(left) and _is_num(right):
            return left + right
        if isinstance(left, str) and isinstance(right, str):
            return left + right
        raise ExpressionTypeError(
            f"'+' requires two numbers or two strings, got {_t(left)} and {_t(right)}"
        )
    if not (_is_num(left) and _is_num(right)):
        raise ExpressionTypeError(f"{op!r} requires two numbers, got {_t(left)} and {_t(right)}")
    if op == "-":
        return left - right
    if op == "*":
        return left * right
    if op == "/":
        if right == 0:
            raise ExpressionError("division by zero")
        return left / right
    if op == "%":
        if right == 0:
            raise ExpressionError("division by zero")
        return left % right
    raise AssertionError(f"unhandled binary operator {op!r}")  # pragma: no cover


def _t(value: Any) -> str:
    if value is None:
        return "null"
    return type(value).__name__


def _compare(op: str, left: Any, right: Any) -> Any:
    if op in ("==", "!="):
        equal = _equal(left, right)
        return equal if op == "==" else not equal
    if op in ("in", "not in"):
        if isinstance(right, (list, str)):
            result = left in right
        else:
            raise ExpressionTypeError(
                f"{op!r} requires a list or string on the right, got {_t(right)}"
            )
        return result if op == "in" else not result
    # ordering comparisons: both operands must be the same comparable type
    if _is_num(left) and _is_num(right):
        pass
    elif isinstance(left, str) and isinstance(right, str):
        pass
    else:
        raise ExpressionTypeError(
            f"{op!r} requires two numbers or two strings, got {_t(left)} and {_t(right)}"
        )
    if op == "<":
        return bool(left < right)
    if op == "<=":
        return bool(left <= right)
    if op == ">":
        return bool(left > right)
    if op == ">=":
        return bool(left >= right)
    raise AssertionError(f"unhandled comparison operator {op!r}")  # pragma: no cover


def _equal(left: Any, right: Any) -> bool:
    if left is None or right is None:
        return left is right
    if _is_num(left) and _is_num(right):
        return bool(left == right)
    if isinstance(left, str) and isinstance(right, str):
        return left == right
    if isinstance(left, bool) or isinstance(right, bool):
        if isinstance(left, bool) and isinstance(right, bool):
            return left == right
        raise ExpressionTypeError(f"'==' requires matching types, got {_t(left)} and {_t(right)}")
    if isinstance(left, list) and isinstance(right, list):
        return left == right
    if type(left) is not type(right):
        raise ExpressionTypeError(f"'==' requires matching types, got {_t(left)} and {_t(right)}")
    return bool(left == right)
