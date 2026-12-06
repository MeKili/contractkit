"""Validate rows against a contract and collect violations."""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any

from contractkit.contract import Contract, FieldSpec, FieldType
from contractkit.rules import RuleError, evaluate_rule


@dataclass(frozen=True)
class Violation:
    row: int | None
    field: str | None
    rule: str
    message: str


@dataclass
class ValidationReport:
    contract: str
    rows_checked: int = 0
    violation_count: int = 0
    by_rule: Counter[str] = field(default_factory=Counter)
    examples: list[Violation] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.violation_count == 0


def _type_ok(value: Any, kind: FieldType) -> bool:
    if kind is FieldType.BOOL:
        return isinstance(value, bool)
    if kind is FieldType.INT:
        return isinstance(value, int) and not isinstance(value, bool)
    if kind is FieldType.FLOAT:
        return isinstance(value, int | float) and not isinstance(value, bool)
    if kind is FieldType.STR:
        return isinstance(value, str)
    if kind is FieldType.DATETIME:
        return isinstance(value, datetime)
    return isinstance(value, date) and not isinstance(value, datetime)


def _as_aware(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def check_value(spec: FieldSpec, value: Any) -> list[tuple[str, str]]:
    """Return (rule, message) pairs for one non-null value."""
    if not _type_ok(value, spec.type):
        return [("type", f"expected {spec.type.value}, got {type(value).__name__}: {value!r}")]
    problems: list[tuple[str, str]] = []
    if spec.type in (FieldType.INT, FieldType.FLOAT):
        if spec.min is not None and value < spec.min:
            problems.append(("min", f"{value} is below the minimum {spec.min}"))
        if spec.max is not None and value > spec.max:
            problems.append(("max", f"{value} is above the maximum {spec.max}"))
    if spec.allowed is not None and str(value) not in spec.allowed:
        problems.append(("allowed", f"{value!r} is not one of {list(spec.allowed)}"))
    if spec.type is FieldType.STR:
        if spec.max_length is not None and len(value) > spec.max_length:
            problems.append(("max_length", f"length {len(value)} exceeds {spec.max_length}"))
        if spec.pattern is not None and re.fullmatch(spec.pattern, value) is None:
            problems.append(("pattern", f"{value!r} does not match {spec.pattern!r}"))
    return problems


def validate_rows(
    contract: Contract,
    rows: Iterable[dict[str, Any]],
    now: datetime | None = None,
    max_examples: int = 50,
) -> ValidationReport:
    """Check every row. Counts are exact; only the first ``max_examples`` violations are kept."""
    report = ValidationReport(contract.name)
    known = {f.name for f in contract.fields}
    unique_seen: dict[str, set[Any]] = {f.name: set() for f in contract.fields if f.unique}
    key_seen: set[tuple[Any, ...]] = set()
    newest: datetime | None = None

    def add(row: int | None, name: str | None, rule: str, message: str) -> None:
        report.violation_count += 1
        report.by_rule[rule] += 1
        if len(report.examples) < max_examples:
            report.examples.append(Violation(row, name, rule, message))

    for index, row in enumerate(rows):
        report.rows_checked += 1
        if contract.strict_columns:
            for extra in sorted(set(row) - known):
                add(index, extra, "unexpected_column", f"column {extra!r} is not in the contract")
        for spec in contract.fields:
            if spec.name not in row:
                add(index, spec.name, "missing_column", f"column {spec.name!r} is absent")
                continue
            value = row[spec.name]
            if value is None:
                if not spec.nullable:
                    add(index, spec.name, "null", "null in a non-nullable field")
                continue
            for rule, message in check_value(spec, value):
                add(index, spec.name, rule, message)
            if spec.unique and spec.name in unique_seen:
                try:
                    if value in unique_seen[spec.name]:
                        add(index, spec.name, "unique", f"duplicate value {value!r}")
                    unique_seen[spec.name].add(value)
                except TypeError:
                    pass
        if contract.primary_key:
            key = tuple(row.get(k) for k in contract.primary_key)
            if key in key_seen:
                add(index, None, "primary_key", f"duplicate key {key!r}")
            key_seen.add(key)
        for contract_rule in contract.rules:
            try:
                satisfied = evaluate_rule(contract_rule, row)
            except RuleError as exc:
                add(index, None, f"rule:{contract_rule.name}", str(exc))
                continue
            if satisfied is False:
                add(
                    index,
                    None,
                    f"rule:{contract_rule.name}",
                    f"rule {contract_rule.name!r} failed: {contract_rule.expression}",
                )
        if contract.freshness_field is not None:
            stamp = row.get(contract.freshness_field)
            if isinstance(stamp, datetime):
                aware = _as_aware(stamp)
                newest = aware if newest is None or aware > newest else newest

    if contract.freshness_field is not None and contract.max_age_seconds is not None:
        clock = _as_aware(now) if now is not None else datetime.now(UTC)
        if newest is None:
            add(None, contract.freshness_field, "freshness", "no timestamps found")
        else:
            age = (clock - newest).total_seconds()
            if age > contract.max_age_seconds:
                add(
                    None,
                    contract.freshness_field,
                    "freshness",
                    f"newest record is {age:.0f}s old, limit is {contract.max_age_seconds:.0f}s",
                )
    return report


def format_report(report: ValidationReport) -> str:
    status = "PASSED" if report.ok else "FAILED"
    lines = [
        f"contract {report.contract}: {status} "
        f"({report.rows_checked} rows, {report.violation_count} violations)"
    ]
    for rule, count in report.by_rule.most_common():
        lines.append(f"  {rule}: {count}")
    shown: Sequence[Violation] = report.examples
    if shown:
        lines.append("examples:")
        for v in shown:
            where = f"row {v.row}" if v.row is not None else "dataset"
            lines.append(f"  [{v.rule}] {where} {v.field or ''}: {v.message}")
    return "\n".join(lines)
