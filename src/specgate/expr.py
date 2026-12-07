"""Safe expression parser with dual backends: Z3 SMT compiler and Python evaluator."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import z3

# ---------------------------------------------------------------------------
# AST nodes
# ---------------------------------------------------------------------------


class Expr:
    pass


@dataclass(frozen=True)
class Literal(Expr):
    value: int | bool | str


@dataclass(frozen=True)
class Var(Expr):
    name: str  # e.g. "order_status", "actor", "input.refund_amount"


@dataclass(frozen=True)
class UnaryOp(Expr):
    op: str  # "!", "-"
    operand: Expr


@dataclass(frozen=True)
class BinaryOp(Expr):
    op: str  # "=>", "||", "&&", "==", "!=", "<", "<=", ">", ">=", "+", "-", "*"
    left: Expr
    right: Expr


@dataclass(frozen=True)
class InOp(Expr):
    target: Expr
    items: tuple[Expr, ...]
    negated: bool = False


@dataclass(frozen=True)
class IfExpr(Expr):
    cond: Expr
    then_expr: Expr
    else_expr: Expr


# ---------------------------------------------------------------------------
# Tokenizer & Recursive-Descent Parser
# ---------------------------------------------------------------------------

_MULTI_OPS = {"=>", "||", "&&", "==", "!=", "<=", ">="}
_SINGLE_OPS = set("+-*<>!()[],")


@dataclass(frozen=True)
class Token:
    kind: str  # INT, IDENT, STRING, OP, EOF
    value: str


def tokenize(text: str) -> list[Token]:
    tokens: list[Token] = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch.isspace():
            i += 1
            continue
        if i + 1 < n and text[i : i + 2] in _MULTI_OPS:
            tokens.append(Token("OP", text[i : i + 2]))
            i += 2
            continue
        if ch in _SINGLE_OPS:
            tokens.append(Token("OP", ch))
            i += 1
            continue
        if ch in ("'", '"'):
            quote = ch
            j = i + 1
            while j < n and text[j] != quote:
                j += 1
            if j >= n:
                raise SyntaxError(f"Unterminated string literal in expression: {text!r}")
            tokens.append(Token("STRING", text[i + 1 : j]))
            i = j + 1
            continue
        if ch.isdigit():
            j = i
            while j < n and text[j].isdigit():
                j += 1
            tokens.append(Token("INT", text[i:j]))
            i = j
            continue
        if ch.isalpha() or ch == "_":
            j = i
            while j < n and (text[j].isalnum() or text[j] in ("_", ".")):
                j += 1
            tokens.append(Token("IDENT", text[i:j]))
            i = j
            continue
        raise SyntaxError(f"Unexpected character {ch!r} at pos {i} in expression: {text!r}")
    tokens.append(Token("EOF", ""))
    return tokens


class Parser:
    def __init__(self, tokens: list[Token], enum_constants: set[str] | None = None):
        self.tokens = tokens
        self.pos = 0
        self.enum_constants = enum_constants or set()

    def peek(self) -> Token:
        return self.tokens[self.pos]

    def eat(self, kind: str | None = None, value: str | None = None) -> Token:
        tok = self.peek()
        if kind is not None and tok.kind != kind:
            raise SyntaxError(f"Expected {kind}, got {tok}")
        if value is not None and tok.value != value:
            raise SyntaxError(f"Expected {value!r}, got {tok}")
        self.pos += 1
        return tok

    def parse(self) -> Expr:
        expr = self.parse_implication()
        if self.peek().kind != "EOF":
            raise SyntaxError(f"Unexpected trailing token: {self.peek()}")
        return expr

    def parse_implication(self) -> Expr:
        if self.peek() == Token("IDENT", "if"):
            self.eat("IDENT", "if")
            cond = self.parse_implication()
            self.eat("IDENT", "then")
            then_expr = self.parse_implication()
            self.eat("IDENT", "else")
            else_expr = self.parse_implication()
            return IfExpr(cond, then_expr, else_expr)
        left = self.parse_or()
        if self.peek() == Token("OP", "=>"):
            self.eat("OP", "=>")
            right = self.parse_implication()
            return BinaryOp("=>", left, right)
        return left

    def parse_or(self) -> Expr:
        left = self.parse_and()
        while self.peek() == Token("OP", "||") or self.peek() == Token("IDENT", "or"):
            self.pos += 1
            right = self.parse_and()
            left = BinaryOp("||", left, right)
        return left

    def parse_and(self) -> Expr:
        left = self.parse_not()
        while self.peek() == Token("OP", "&&") or self.peek() == Token("IDENT", "and"):
            self.pos += 1
            right = self.parse_not()
            left = BinaryOp("&&", left, right)
        return left

    def parse_not(self) -> Expr:
        if self.peek() == Token("OP", "!") or self.peek() == Token("IDENT", "not"):
            self.pos += 1
            return UnaryOp("!", self.parse_not())
        return self.parse_comparison()

    def parse_comparison(self) -> Expr:
        left = self.parse_add()
        tok = self.peek()
        if tok.kind == "OP" and tok.value in ("==", "!=", "<", "<=", ">", ">="):
            self.pos += 1
            right = self.parse_add()
            return BinaryOp(tok.value, left, right)
        if tok == Token("IDENT", "in"):
            self.pos += 1
            return InOp(left, self.parse_list(), negated=False)
        if tok == Token("IDENT", "not") and self.tokens[self.pos + 1] == Token("IDENT", "in"):
            self.pos += 2
            return InOp(left, self.parse_list(), negated=True)
        return left

    def parse_list(self) -> tuple[Expr, ...]:
        self.eat("OP", "[")
        items: list[Expr] = []
        if self.peek() != Token("OP", "]"):
            items.append(self.parse_implication())
            while self.peek() == Token("OP", ","):
                self.eat("OP", ",")
                items.append(self.parse_implication())
        self.eat("OP", "]")
        return tuple(items)

    def parse_add(self) -> Expr:
        left = self.parse_mul()
        while self.peek().kind == "OP" and self.peek().value in ("+", "-"):
            op = self.eat("OP").value
            right = self.parse_mul()
            left = BinaryOp(op, left, right)
        return left

    def parse_mul(self) -> Expr:
        left = self.parse_unary()
        while self.peek() == Token("OP", "*"):
            op = self.eat("OP").value
            right = self.parse_unary()
            left = BinaryOp(op, left, right)
        return left

    def parse_unary(self) -> Expr:
        if self.peek() == Token("OP", "-"):
            self.eat("OP", "-")
            return UnaryOp("-", self.parse_unary())
        return self.parse_primary()

    def parse_primary(self) -> Expr:
        tok = self.peek()
        if tok == Token("OP", "("):
            self.eat("OP", "(")
            expr = self.parse_implication()
            self.eat("OP", ")")
            return expr
        if tok.kind == "INT":
            self.pos += 1
            return Literal(int(tok.value))
        if tok.kind == "STRING":
            self.pos += 1
            return Literal(tok.value)
        if tok.kind == "IDENT":
            self.pos += 1
            if tok.value == "true":
                return Literal(True)
            if tok.value == "false":
                return Literal(False)
            if tok.value in self.enum_constants:
                return Literal(tok.value)
            return Var(tok.value)
        raise SyntaxError(f"Unexpected token in primary expression: {tok}")


def parse_expr(text: str, enum_constants: set[str] | None = None) -> Expr:
    return Parser(tokenize(text), enum_constants=enum_constants).parse()


# ---------------------------------------------------------------------------
# Backend 1: Z3 SMT Compiler
# ---------------------------------------------------------------------------


def to_z3(expr: Expr, env: dict[str, z3.ExprRef], enum_map: dict[str, int]) -> Any:
    if isinstance(expr, Literal):
        if isinstance(expr.value, bool):
            return z3.BoolVal(expr.value)
        if isinstance(expr.value, int):
            return z3.IntVal(expr.value)
        if isinstance(expr.value, str):
            if expr.value not in enum_map:
                raise KeyError(f"Unknown enum literal {expr.value!r}")
            return z3.IntVal(enum_map[expr.value])
    if isinstance(expr, Var):
        if expr.name not in env:
            raise KeyError(f"Unknown variable {expr.name!r} in expression")
        return env[expr.name]
    if isinstance(expr, UnaryOp):
        val = to_z3(expr.operand, env, enum_map)
        if expr.op == "!":
            return z3.Not(val)
        if expr.op == "-":
            return -val
        raise ValueError(f"Unknown unary op: {expr.op}")
    if isinstance(expr, BinaryOp):
        lhs = to_z3(expr.left, env, enum_map)
        rhs = to_z3(expr.right, env, enum_map)
        match expr.op:
            case "=>":
                return z3.Implies(lhs, rhs)
            case "||":
                return z3.Or(lhs, rhs)
            case "&&":
                return z3.And(lhs, rhs)
            case "==":
                return lhs == rhs
            case "!=":
                return lhs != rhs
            case "<":
                return lhs < rhs
            case "<=":
                return lhs <= rhs
            case ">":
                return lhs > rhs
            case ">=":
                return lhs >= rhs
            case "+":
                return lhs + rhs
            case "-":
                return lhs - rhs
            case "*":
                return lhs * rhs
            case _:
                raise ValueError(f"Unknown binary op: {expr.op}")
    if isinstance(expr, InOp):
        target = to_z3(expr.target, env, enum_map)
        clauses = [target == to_z3(item, env, enum_map) for item in expr.items]
        membership = z3.Or(*clauses) if clauses else z3.BoolVal(False)
        return z3.Not(membership) if expr.negated else membership
    if isinstance(expr, IfExpr):
        return z3.If(
            to_z3(expr.cond, env, enum_map),
            to_z3(expr.then_expr, env, enum_map),
            to_z3(expr.else_expr, env, enum_map),
        )
    raise TypeError(f"Unsupported AST node: {expr!r}")


# ---------------------------------------------------------------------------
# Backend 2: Native Python Evaluator (Reference Oracle / Mock Server)
# ---------------------------------------------------------------------------


def eval_py(expr: Expr, env: dict[str, Any]) -> Any:
    if isinstance(expr, Literal):
        return expr.value
    if isinstance(expr, Var):
        if expr.name not in env:
            raise KeyError(f"Unknown variable {expr.name!r}")
        return env[expr.name]
    if isinstance(expr, UnaryOp):
        val = eval_py(expr.operand, env)
        if expr.op == "!":
            return not bool(val)
        if expr.op == "-":
            return -val
        raise ValueError(f"Unknown unary op: {expr.op}")
    if isinstance(expr, BinaryOp):
        if expr.op == "=>":
            return (not bool(eval_py(expr.left, env))) or bool(eval_py(expr.right, env))
        if expr.op == "||":
            return bool(eval_py(expr.left, env)) or bool(eval_py(expr.right, env))
        if expr.op == "&&":
            return bool(eval_py(expr.left, env)) and bool(eval_py(expr.right, env))
        lhs = eval_py(expr.left, env)
        rhs = eval_py(expr.right, env)
        match expr.op:
            case "==":
                return lhs == rhs
            case "!=":
                return lhs != rhs
            case "<":
                return lhs < rhs
            case "<=":
                return lhs <= rhs
            case ">":
                return lhs > rhs
            case ">=":
                return lhs >= rhs
            case "+":
                return lhs + rhs
            case "-":
                return lhs - rhs
            case "*":
                return lhs * rhs
            case _:
                raise ValueError(f"Unknown binary op: {expr.op}")
    if isinstance(expr, InOp):
        target = eval_py(expr.target, env)
        members = [eval_py(item, env) for item in expr.items]
        found = target in members
        return (not found) if expr.negated else found
    if isinstance(expr, IfExpr):
        return eval_py(expr.then_expr, env) if eval_py(expr.cond, env) else eval_py(expr.else_expr, env)
    raise TypeError(f"Unsupported AST node: {expr!r}")
