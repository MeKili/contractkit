"""Read tabular data from CSV or JSON Lines, casting CSV text to the contract's types."""

from __future__ import annotations

import csv
import json
from collections.abc import Iterator
from datetime import date, datetime
from pathlib import Path
from typing import Any

from contractkit.contract import Contract, FieldType

Row = dict[str, Any]

_TRUE = {"true", "1", "yes", "y", "t"}
_FALSE = {"false", "0", "no", "n", "f"}


def cast_text(text: str, kind: FieldType) -> Any:
    """Best-effort conversion of CSV text. On failure the original string is returned so that
    validation can report a type violation instead of the loader crashing."""
    if text == "":
        return None
    try:
        if kind is FieldType.INT:
            return int(text)
        if kind is FieldType.FLOAT:
            return float(text)
        if kind is FieldType.BOOL:
            lowered = text.strip().lower()
            if lowered in _TRUE:
                return True
            if lowered in _FALSE:
                return False
            return text
        if kind is FieldType.DATE:
            return date.fromisoformat(text)
        if kind is FieldType.DATETIME:
            return datetime.fromisoformat(text)
    except ValueError:
        return text
    return text


def read_csv(path: Path, contract: Contract | None = None) -> Iterator[Row]:
    """Yield rows. With a contract, values are cast to the declared types."""
    kinds = {f.name: f.type for f in contract.fields} if contract else {}
    with path.open(newline="", encoding="utf-8") as handle:
        for raw in csv.DictReader(handle):
            yield {
                key: cast_text(value, kinds[key]) if key in kinds else (value or None)
                for key, value in raw.items()
            }


def read_jsonl(path: Path) -> Iterator[Row]:
    with path.open(encoding="utf-8") as handle:
        for number, line in enumerate(handle, start=1):
            if not line.strip():
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"{path}:{number}: invalid JSON ({exc.msg})") from exc
            if not isinstance(record, dict):
                raise ValueError(f"{path}:{number}: expected a JSON object")
            yield record


def read_rows(path: Path, contract: Contract | None = None) -> list[Row]:
    """Load a ``.csv`` or ``.jsonl`` file fully into memory."""
    suffix = path.suffix.lower()
    if suffix == ".csv":
        return list(read_csv(path, contract))
    if suffix in (".jsonl", ".ndjson"):
        return list(read_jsonl(path))
    raise ValueError(f"unsupported file type {suffix!r}; use .csv or .jsonl")
