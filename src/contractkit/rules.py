"""Cross-field rules: small boolean expressions evaluated against a whole row.

A rule expression can reference any contract field by name and combine them with
comparisons, ``and``/``or``, arithmetic, and ``abs()``. Expressions are parsed with
``ast`` and walked by a small whitelisted evaluator; there is no ``eval`` and no path
to a function call other than ``abs``, an attribute access, a subscript, or a loop.
"""

from __future__ import annotations

import ast
import operator
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

_COMPARE_OPS: dict[type[ast.cmpop], Callable[[Any, Any], bool]] = {
    ast.Eq: operator.eq,
    ast.NotEq: operator.ne,
    ast.Lt: operator.lt,
    ast.LtE: operator.le,
    ast.Gt: operator.gt,
    ast.GtE: operator.ge,
}
_BIN_OPS: dict[type[ast.operator], Callable[[Any, Any], Any]] = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
}


class RuleError(ValueError):
    """A rule expression is malformed, or could not be evaluated for a row."""


@dataclass(frozen=True)
class Rule:
    name: str
    expression: str


class _Null(Exception):
    """Internal: a referenced field was null, so the rule does not apply to this row."""


@lru_cache(maxsize=256)
def parse_expression(expression: str) -> ast.expr:
    """Parse and validate a rule expression, raising :class:`RuleError` if it is unsafe."""
    try:
        tree = ast.parse(expression, mode="eval")
    except SyntaxError as exc:
        raise RuleError(f"invalid rule expression {expression!r}: {exc.msg}") from exc
    _check(tree.body, expression)
    return tree.body


def _check(node: ast.expr, expression: str) -> None:
    if isinstance(node, ast.Name):
        return
    if isinstance(node, ast.Constant):
        if node.value is None or isinstance(node.value, int | float | str | bool):
            return
        raise RuleError(f"unsupported constant in {expression!r}: {node.value!r}")
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
        _check(node.operand, expression)
        return
    if isinstance(node, ast.BinOp) and type(node.op) in _BIN_OPS:
        _check(node.left, expression)
        _check(node.right, expression)
        return
    if isinstance(node, ast.Compare) and all(type(op) in _COMPARE_OPS for op in node.ops):
        _check(node.left, expression)
        for comparator in node.comparators:
            _check(comparator, expression)
        return
    if isinstance(node, ast.BoolOp) and isinstance(node.op, ast.And | ast.Or):
        for value in node.values:
            _check(value, expression)
        return
    if (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "abs"
        and len(node.args) == 1
        and not node.keywords
    ):
        _check(node.args[0], expression)
        return
    raise RuleError(f"unsupported syntax in rule expression {expression!r}: {ast.dump(node)}")


def referenced_fields(expression: str) -> frozenset[str]:
    """Every field name the expression reads, for validating it against contract fields."""
    names: set[str] = set()
    _collect_names(parse_expression(expression), names)
    return frozenset(names)


def _collect_names(node: ast.expr, names: set[str]) -> None:
    if isinstance(node, ast.Name):
        names.add(node.id)
    elif isinstance(node, ast.UnaryOp):
        _collect_names(node.operand, names)
    elif isinstance(node, ast.BinOp):
        _collect_names(node.left, names)
        _collect_names(node.right, names)
    elif isinstance(node, ast.Compare):
        _collect_names(node.left, names)
        for comparator in node.comparators:
            _collect_names(comparator, names)
    elif isinstance(node, ast.BoolOp):
        for value in node.values:
            _collect_names(value, names)
    elif isinstance(node, ast.Call):
        _collect_names(node.args[0], names)


def _eval(node: ast.expr, row: dict[str, Any]) -> Any:
    if isinstance(node, ast.Name):
        if row.get(node.id) is None:
            raise _Null
        return row[node.id]
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.UnaryOp):
        return -_eval(node.operand, row)
    if isinstance(node, ast.BinOp):
        return _BIN_OPS[type(node.op)](_eval(node.left, row), _eval(node.right, row))
    if isinstance(node, ast.Compare):
        left = _eval(node.left, row)
        for op, comparator in zip(node.ops, node.comparators, strict=True):
            right = _eval(comparator, row)
            if not _COMPARE_OPS[type(op)](left, right):
                return False
            left = right
        return True
    if isinstance(node, ast.BoolOp):
        values = [_eval(value, row) for value in node.values]
        return all(values) if isinstance(node.op, ast.And) else any(values)
    if isinstance(node, ast.Call):
        return abs(_eval(node.args[0], row))
    raise RuleError(f"unsupported syntax: {ast.dump(node)}")


def evaluate_rule(rule: Rule, row: dict[str, Any]) -> bool | None:
    """Evaluate ``rule`` for one row.

    Returns ``None`` (the rule does not apply) when a field it references is null,
    ``True`` or ``False`` otherwise. Raises :class:`RuleError` if the expression mixes
    incompatible types (for example comparing a string with a number).
    """
    node = parse_expression(rule.expression)
    try:
        result = _eval(node, row)
    except _Null:
        return None
    except (TypeError, ZeroDivisionError) as exc:
        raise RuleError(f"rule {rule.name!r} could not be evaluated: {exc}") from exc
    return bool(result)
