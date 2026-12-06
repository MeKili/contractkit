import pytest

from contractkit.rules import Rule, RuleError, evaluate_rule, parse_expression, referenced_fields


def test_simple_comparison() -> None:
    rule = Rule("order", "start <= end")
    assert evaluate_rule(rule, {"start": 1, "end": 2}) is True
    assert evaluate_rule(rule, {"start": 2, "end": 1}) is False


def test_chained_comparison() -> None:
    rule = Rule("range", "low <= value <= high")
    assert evaluate_rule(rule, {"low": 0, "value": 5, "high": 10}) is True
    assert evaluate_rule(rule, {"low": 0, "value": 15, "high": 10}) is False


def test_arithmetic_and_abs() -> None:
    rule = Rule("totals", "abs(amount - quantity * unit_price) <= 0.01")
    row = {"amount": 30.0, "quantity": 3, "unit_price": 10.0}
    assert evaluate_rule(rule, row) is True
    assert evaluate_rule(rule, {"amount": 31.0, "quantity": 3, "unit_price": 10.0}) is False


def test_boolean_combinators() -> None:
    rule = Rule("either", "a > 0 or b > 0")
    assert evaluate_rule(rule, {"a": -1, "b": 1}) is True
    assert evaluate_rule(rule, {"a": -1, "b": -1}) is False
    both = Rule("both", "a > 0 and b > 0")
    assert evaluate_rule(both, {"a": 1, "b": -1}) is False


def test_null_field_skips_the_rule() -> None:
    rule = Rule("order", "start <= end")
    assert evaluate_rule(rule, {"start": None, "end": 2}) is None
    assert evaluate_rule(rule, {"start": 1, "end": None}) is None


def test_type_mismatch_raises_rule_error() -> None:
    rule = Rule("bad", "a <= b")
    with pytest.raises(RuleError, match="bad"):
        evaluate_rule(rule, {"a": "x", "b": 1})


def test_referenced_fields() -> None:
    assert referenced_fields("abs(a - b) <= c") == {"a", "b", "c"}
    assert referenced_fields("x > 0") == {"x"}


def test_parse_expression_rejects_unsafe_syntax() -> None:
    with pytest.raises(RuleError):
        parse_expression("__import__('os')")
    with pytest.raises(RuleError):
        parse_expression("a.b")
    with pytest.raises(RuleError):
        parse_expression("[1, 2][0]")
    with pytest.raises(RuleError):
        parse_expression("len(a)")
    with pytest.raises(RuleError):
        parse_expression("a if b else c")
    with pytest.raises(RuleError):
        parse_expression("a <")


def test_parse_expression_is_cached_by_string() -> None:
    assert parse_expression("a <= b") is parse_expression("a <= b")
