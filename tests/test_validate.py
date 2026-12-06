from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from contractkit.contract import (
    Contract,
    FieldSpec,
    FieldType,
    contract_from_dict,
    contract_to_toml,
    load_contract,
)
from contractkit.io import cast_text, read_csv, read_jsonl, read_rows
from contractkit.rules import Rule
from contractkit.validate import check_value, format_report, validate_rows

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


def contract() -> Contract:
    return Contract(
        name="t",
        fields=(
            FieldSpec("id", FieldType.STR, unique=True, pattern=r"[A-Z]{2}\d+"),
            FieldSpec("n", FieldType.INT, min=0, max=10),
            FieldSpec("kind", FieldType.STR, allowed=("a", "b"), nullable=True),
        ),
        primary_key=("id",),
        strict_columns=True,
    )


def test_clean_rows_pass() -> None:
    rows = [{"id": "AB1", "n": 3, "kind": "a"}, {"id": "AB2", "n": 0, "kind": None}]
    report = validate_rows(contract(), rows)
    assert report.ok and report.rows_checked == 2


def test_each_rule_is_reported() -> None:
    rows = [
        {"id": "AB1", "n": 3, "kind": "a"},
        {"id": "AB1", "n": 99, "kind": "z"},
        {"id": "bad", "n": "x", "kind": "a", "extra": 1},
        {"n": 1},
        {"id": "CD4", "n": None},
    ]
    report = validate_rows(contract(), rows)
    rules = set(report.by_rule)
    assert {"unique", "primary_key", "max", "allowed", "pattern", "type"} <= rules
    assert {"unexpected_column", "missing_column", "null"} <= rules
    assert not report.ok


def test_counts_are_exact_even_when_examples_are_capped() -> None:
    rows = [{"id": f"AB{i}", "n": 50, "kind": "a"} for i in range(200)]
    report = validate_rows(contract(), rows, max_examples=5)
    assert report.by_rule["max"] == 200
    assert len(report.examples) == 5


def test_bool_is_not_accepted_as_int() -> None:
    spec = FieldSpec("n", FieldType.INT)
    assert check_value(spec, True)[0][0] == "type"
    assert check_value(spec, 5) == []


def test_freshness_rule() -> None:
    fresh = Contract(
        "f",
        (FieldSpec("ts", FieldType.DATETIME),),
        freshness_field="ts",
        max_age_seconds=3600,
    )
    now = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
    ok = validate_rows(fresh, [{"ts": datetime(2026, 1, 1, 11, 30)}], now=now)
    stale = validate_rows(fresh, [{"ts": datetime(2026, 1, 1, 9, 0)}], now=now)
    empty = validate_rows(fresh, [{"ts": None}], now=now)
    assert ok.ok
    assert stale.by_rule["freshness"] == 1
    assert "freshness" in empty.by_rule


def test_contract_definition_errors() -> None:
    with pytest.raises(ValueError, match="at least one field"):
        Contract("x", ())
    with pytest.raises(ValueError, match="unique"):
        Contract("x", (FieldSpec("a", FieldType.INT), FieldSpec("a", FieldType.INT)))
    with pytest.raises(ValueError, match="primary key"):
        Contract("x", (FieldSpec("a", FieldType.INT),), primary_key=("b",))
    with pytest.raises(ValueError, match="max_age_seconds"):
        Contract("x", (FieldSpec("a", FieldType.DATE),), freshness_field="a")


def test_contract_rule_definition_errors() -> None:
    fields = (FieldSpec("a", FieldType.INT), FieldSpec("b", FieldType.INT))
    with pytest.raises(ValueError, match="unknown fields"):
        Contract("x", fields, rules=(Rule("r", "a <= c"),))
    with pytest.raises(ValueError, match="rule names must be unique"):
        Contract("x", fields, rules=(Rule("r", "a <= b"), Rule("r", "a >= b")))
    with pytest.raises(ValueError, match="unsupported syntax"):
        Contract("x", fields, rules=(Rule("r", "a.bit_length()"),))


def test_cross_field_rule_flags_failing_rows() -> None:
    priced = Contract(
        "orders",
        (
            FieldSpec("amount", FieldType.FLOAT),
            FieldSpec("quantity", FieldType.INT),
            FieldSpec("unit_price", FieldType.FLOAT),
        ),
        rules=(Rule("amount_matches_total", "abs(amount - quantity * unit_price) <= 0.01"),),
    )
    ok = validate_rows(priced, [{"amount": 30.0, "quantity": 3, "unit_price": 10.0}])
    bad = validate_rows(priced, [{"amount": 25.0, "quantity": 3, "unit_price": 10.0}])
    assert ok.ok
    assert not bad.ok
    assert bad.by_rule["rule:amount_matches_total"] == 1
    assert "amount_matches_total" in format_report(bad)


def test_cross_field_rule_skips_rows_with_a_null_field() -> None:
    dated = Contract(
        "events",
        (FieldSpec("start", FieldType.DATE, nullable=True), FieldSpec("end", FieldType.DATE)),
        rules=(Rule("ordered", "start <= end"),),
    )
    report = validate_rows(dated, [{"start": None, "end": date(2026, 1, 1)}])
    assert report.ok


def test_cross_field_rule_type_mismatch_is_reported_not_raised() -> None:
    mixed = Contract(
        "t",
        (FieldSpec("a", FieldType.STR), FieldSpec("b", FieldType.INT)),
        rules=(Rule("cmp", "a <= b"),),
    )
    report = validate_rows(mixed, [{"a": "x", "b": 1}])
    assert not report.ok
    assert "rule:cmp" in report.by_rule


def test_toml_round_trip(tmp_path: Path) -> None:
    original = contract()
    path = tmp_path / "c.toml"
    path.write_text(contract_to_toml(original), encoding="utf-8")
    assert load_contract(path) == original


def test_toml_round_trip_with_rules(tmp_path: Path) -> None:
    original = Contract(
        name="t",
        fields=(FieldSpec("a", FieldType.INT), FieldSpec("b", FieldType.INT)),
        rules=(Rule("a_before_b", "a <= b"),),
    )
    path = tmp_path / "c.toml"
    path.write_text(contract_to_toml(original), encoding="utf-8")
    loaded = load_contract(path)
    assert loaded == original
    assert loaded.rules[0].expression == "a <= b"


def test_example_contract_loads_and_separates_good_from_bad_data() -> None:
    loaded = load_contract(EXAMPLES / "orders.toml")
    good = validate_rows(loaded, read_rows(EXAMPLES / "orders_good.csv", loaded))
    bad = validate_rows(loaded, read_rows(EXAMPLES / "orders_bad.csv", loaded))
    assert good.ok
    assert not bad.ok
    assert {"unique", "primary_key", "min", "type", "pattern", "allowed", "null"} <= set(
        bad.by_rule
    )
    assert "FAILED" in format_report(bad)


def test_cast_text() -> None:
    assert cast_text("", FieldType.INT) is None
    assert cast_text("7", FieldType.INT) == 7
    assert cast_text("seven", FieldType.INT) == "seven"
    assert cast_text("Yes", FieldType.BOOL) is True
    assert cast_text("maybe", FieldType.BOOL) == "maybe"
    assert cast_text("2026-02-03", FieldType.DATE).isoformat() == "2026-02-03"  # type: ignore[union-attr]


def test_readers(tmp_path: Path) -> None:
    jsonl = tmp_path / "d.jsonl"
    jsonl.write_text('{"a": 1}\n\n{"a": 2}\n', encoding="utf-8")
    assert [r["a"] for r in read_jsonl(jsonl)] == [1, 2]
    bad = tmp_path / "bad.jsonl"
    bad.write_text("nope\n", encoding="utf-8")
    with pytest.raises(ValueError, match="invalid JSON"):
        list(read_jsonl(bad))
    with pytest.raises(ValueError, match="unsupported"):
        read_rows(tmp_path / "x.parquet")
    csv_path = tmp_path / "d.csv"
    csv_path.write_text("a,b\n1,\n", encoding="utf-8")
    assert list(read_csv(csv_path)) == [{"a": "1", "b": None}]


def test_contract_from_dict_defaults() -> None:
    c = contract_from_dict({"name": "m", "fields": [{"name": "a", "type": "int"}]})
    assert c.fields[0].nullable is False
    assert c.strict_columns is False
