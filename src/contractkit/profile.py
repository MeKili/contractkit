"""Column profiling and contract inference from sample data."""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from contractkit.contract import Contract, FieldSpec, FieldType
from contractkit.io import Row

_ENUM_MAX_DISTINCT = 10
_ENUM_MIN_ROWS = 20


@dataclass(frozen=True)
class ColumnProfile:
    name: str
    type: FieldType
    count: int
    nulls: int
    distinct: int
    minimum: float | None
    maximum: float | None
    mean: float | None
    std: float | None
    top: tuple[tuple[str, int], ...]

    @property
    def null_rate(self) -> float:
        return self.nulls / self.count if self.count else 0.0


def infer_type(values: Sequence[Any]) -> FieldType:
    """Choose the narrowest type that fits every non-null value."""
    present = [v for v in values if v is not None]
    if not present:
        return FieldType.STR
    if all(isinstance(v, bool) for v in present):
        return FieldType.BOOL
    if all(isinstance(v, int) and not isinstance(v, bool) for v in present):
        return FieldType.INT
    if all(isinstance(v, int | float) and not isinstance(v, bool) for v in present):
        return FieldType.FLOAT
    if all(isinstance(v, datetime) for v in present):
        return FieldType.DATETIME
    if all(isinstance(v, date) and not isinstance(v, datetime) for v in present):
        return FieldType.DATE
    return FieldType.STR


def _coerce_text(values: Sequence[Any]) -> list[Any]:
    """Turn CSV-style strings into numbers or dates when every non-empty value agrees."""
    present = [v for v in values if v is not None]
    if not present or not all(isinstance(v, str) for v in present):
        return list(values)
    for converter in (int, float, datetime.fromisoformat, date.fromisoformat):
        try:
            converted = [converter(v) if v is not None else None for v in values]
        except ValueError:
            continue
        return converted
    return list(values)


def profile_column(name: str, values: Sequence[Any]) -> ColumnProfile:
    typed = _coerce_text(values)
    kind = infer_type(typed)
    present = [v for v in typed if v is not None]
    numbers = [float(v) for v in present if kind in (FieldType.INT, FieldType.FLOAT)]
    mean = sum(numbers) / len(numbers) if numbers else None
    std = (
        math.sqrt(sum((x - mean) ** 2 for x in numbers) / len(numbers))
        if numbers and mean is not None
        else None
    )
    counts = Counter(str(v) for v in present)
    return ColumnProfile(
        name=name,
        type=kind,
        count=len(values),
        nulls=len(values) - len(present),
        distinct=len(counts),
        minimum=min(numbers) if numbers else None,
        maximum=max(numbers) if numbers else None,
        mean=mean,
        std=std,
        top=tuple(counts.most_common(5)),
    )


def profile_rows(rows: Sequence[Row]) -> list[ColumnProfile]:
    if not rows:
        raise ValueError("cannot profile an empty dataset")
    columns = list(dict.fromkeys(key for row in rows for key in row))
    return [profile_column(c, [row.get(c) for row in rows]) for c in columns]


def infer_contract(name: str, rows: Sequence[Row]) -> Contract:
    """Draft a contract from sample data. Review it: inferred limits are only what was observed."""
    specs: list[FieldSpec] = []
    for p in profile_rows(rows):
        values = [r.get(p.name) for r in rows]
        typed = _coerce_text(values)
        present = [v for v in typed if v is not None]
        allowed: tuple[str, ...] | None = None
        if (
            p.type is FieldType.STR
            and len(rows) >= _ENUM_MIN_ROWS
            and 0 < p.distinct <= _ENUM_MAX_DISTINCT
        ):
            allowed = tuple(sorted({str(v) for v in present}))
        max_length = (
            max((len(str(v)) for v in present), default=None) if p.type is FieldType.STR else None
        )
        specs.append(
            FieldSpec(
                name=p.name,
                type=p.type,
                nullable=p.nulls > 0,
                min=p.minimum,
                max=p.maximum,
                allowed=allowed,
                max_length=max_length,
                unique=len(rows) > 1 and p.nulls == 0 and p.distinct == len(rows),
            )
        )
    return Contract(name=name, fields=tuple(specs))


def format_profile(profiles: Sequence[ColumnProfile]) -> str:
    header = (
        f"{'column':<20} {'type':<9} {'nulls':>6} {'distinct':>9} "
        f"{'min':>10} {'max':>10} {'mean':>10}"
    )
    lines = [header]
    for p in profiles:

        def num(value: float | None) -> str:
            return "-" if value is None else f"{value:.4g}"

        lines.append(
            f"{p.name:<20} {p.type.value:<9} {p.nulls:>6} {p.distinct:>9} "
            f"{num(p.minimum):>10} {num(p.maximum):>10} {num(p.mean):>10}"
        )
    return "\n".join(lines)
