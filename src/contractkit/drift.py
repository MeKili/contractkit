"""Distribution drift between a reference dataset and a current one."""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass

from contractkit.contract import Contract, FieldType
from contractkit.io import Row

_EPS = 1e-4
PSI_WARN = 0.1
PSI_ALERT = 0.25


def _quantile(sorted_values: Sequence[float], q: float) -> float:
    position = q * (len(sorted_values) - 1)
    lower = int(position)
    upper = min(lower + 1, len(sorted_values) - 1)
    return sorted_values[lower] * (1 - (position - lower)) + sorted_values[upper] * (
        position - lower
    )


def _shares(counts: Sequence[int]) -> list[float]:
    total = sum(counts)
    return [max(c / total, _EPS) if total else _EPS for c in counts]


def psi_from_shares(expected: Sequence[float], actual: Sequence[float]) -> float:
    """Population Stability Index: sum((a - e) * ln(a / e)) over bins."""
    if len(expected) != len(actual):
        raise ValueError("share vectors must have the same length")
    return sum((a - e) * math.log(a / e) for e, a in zip(expected, actual, strict=True))


def psi_numeric(reference: Sequence[float], current: Sequence[float], bins: int = 10) -> float:
    """PSI with bin edges taken from the reference quantiles, so each bin starts equally full."""
    if len(reference) < 2 or not current:
        raise ValueError("need at least two reference values and one current value")
    ordered = sorted(reference)
    edges = sorted({_quantile(ordered, i / bins) for i in range(1, bins)})

    def count(values: Sequence[float]) -> list[int]:
        out = [0] * (len(edges) + 1)
        for v in values:
            slot = sum(1 for e in edges if v > e)
            out[slot] += 1
        return out

    return psi_from_shares(_shares(count(reference)), _shares(count(current)))


def psi_categorical(reference: Sequence[str], current: Sequence[str]) -> float:
    """PSI over category frequencies. Unseen categories get a small floor share."""
    categories = sorted(set(reference) | set(current))
    ref_counts, cur_counts = Counter(reference), Counter(current)
    return psi_from_shares(
        _shares([ref_counts[c] for c in categories]), _shares([cur_counts[c] for c in categories])
    )


def ks_statistic(a: Sequence[float], b: Sequence[float]) -> float:
    """Two-sample Kolmogorov-Smirnov statistic: the largest gap between the empirical CDFs."""
    if not a or not b:
        raise ValueError("both samples must be non-empty")
    xs, ys = sorted(a), sorted(b)
    i = j = 0
    worst = 0.0
    while i < len(xs) and j < len(ys):
        value = min(xs[i], ys[j])
        while i < len(xs) and xs[i] == value:
            i += 1
        while j < len(ys) and ys[j] == value:
            j += 1
        worst = max(worst, abs(i / len(xs) - j / len(ys)))
    return worst


def status_for(psi: float) -> str:
    if psi >= PSI_ALERT:
        return "alert"
    if psi >= PSI_WARN:
        return "warn"
    return "ok"


@dataclass(frozen=True)
class DriftResult:
    field: str
    kind: str
    psi: float
    ks: float | None
    status: str


def detect_drift(
    contract: Contract, reference: Sequence[Row], current: Sequence[Row], bins: int = 10
) -> list[DriftResult]:
    """Compare every numeric and string field of the contract. Null values are ignored."""
    results: list[DriftResult] = []
    for spec in contract.fields:
        ref = [r[spec.name] for r in reference if r.get(spec.name) is not None]
        cur = [r[spec.name] for r in current if r.get(spec.name) is not None]
        if not ref or not cur:
            continue
        if spec.type in (FieldType.INT, FieldType.FLOAT):
            ref_num, cur_num = [float(v) for v in ref], [float(v) for v in cur]
            psi = psi_numeric(ref_num, cur_num, bins)
            results.append(
                DriftResult(
                    spec.name, "numeric", psi, ks_statistic(ref_num, cur_num), status_for(psi)
                )
            )
        elif spec.type in (FieldType.STR, FieldType.BOOL):
            psi = psi_categorical([str(v) for v in ref], [str(v) for v in cur])
            results.append(DriftResult(spec.name, "categorical", psi, None, status_for(psi)))
    return results


def format_drift(results: Sequence[DriftResult]) -> str:
    lines = [f"{'field':<20} {'kind':<12} {'psi':>8} {'ks':>8}  status"]
    for r in results:
        ks = "-" if r.ks is None else f"{r.ks:.3f}"
        lines.append(f"{r.field:<20} {r.kind:<12} {r.psi:>8.4f} {ks:>8}  {r.status}")
    return "\n".join(lines)
