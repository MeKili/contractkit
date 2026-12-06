"""Contract model, TOML loading and TOML writing."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any

from contractkit.rules import Rule, RuleError, referenced_fields


class FieldType(StrEnum):
    INT = "int"
    FLOAT = "float"
    STR = "str"
    BOOL = "bool"
    DATE = "date"
    DATETIME = "datetime"


@dataclass(frozen=True)
class FieldSpec:
    name: str
    type: FieldType
    nullable: bool = False
    min: float | None = None
    max: float | None = None
    allowed: tuple[str, ...] | None = None
    pattern: str | None = None
    max_length: int | None = None
    unique: bool = False


@dataclass(frozen=True)
class Contract:
    name: str
    fields: tuple[FieldSpec, ...]
    primary_key: tuple[str, ...] = ()
    strict_columns: bool = False
    freshness_field: str | None = None
    max_age_seconds: float | None = None
    rules: tuple[Rule, ...] = ()

    def field(self, name: str) -> FieldSpec:
        for spec in self.fields:
            if spec.name == name:
                return spec
        raise KeyError(name)

    def __post_init__(self) -> None:
        names = [f.name for f in self.fields]
        if not names:
            raise ValueError("a contract needs at least one field")
        if len(set(names)) != len(names):
            raise ValueError("field names must be unique")
        unknown = [k for k in self.primary_key if k not in names]
        if unknown:
            raise ValueError(f"primary key references unknown fields: {unknown}")
        if self.freshness_field is not None:
            if self.freshness_field not in names:
                raise ValueError("freshness_field must be one of the contract fields")
            if self.max_age_seconds is None:
                raise ValueError("freshness_field requires max_age_seconds")
        rule_names = [r.name for r in self.rules]
        if len(set(rule_names)) != len(rule_names):
            raise ValueError("rule names must be unique")
        known = set(names)
        for rule in self.rules:
            try:
                unknown_fields = referenced_fields(rule.expression) - known
            except RuleError as exc:
                raise ValueError(str(exc)) from exc
            if unknown_fields:
                raise ValueError(
                    f"rule {rule.name!r} references unknown fields: {sorted(unknown_fields)}"
                )


def contract_from_dict(data: dict[str, Any]) -> Contract:
    fields: list[FieldSpec] = []
    for raw in data.get("fields", []):
        allowed = raw.get("allowed")
        fields.append(
            FieldSpec(
                name=raw["name"],
                type=FieldType(raw["type"]),
                nullable=bool(raw.get("nullable", False)),
                min=raw.get("min"),
                max=raw.get("max"),
                allowed=tuple(str(a) for a in allowed) if allowed is not None else None,
                pattern=raw.get("pattern"),
                max_length=raw.get("max_length"),
                unique=bool(raw.get("unique", False)),
            )
        )
    rules = tuple(Rule(name=r["name"], expression=r["expression"]) for r in data.get("rules", []))
    return Contract(
        name=data["name"],
        fields=tuple(fields),
        primary_key=tuple(data.get("primary_key", ())),
        strict_columns=bool(data.get("strict_columns", False)),
        freshness_field=data.get("freshness_field"),
        max_age_seconds=data.get("max_age_seconds"),
        rules=rules,
    )


def load_contract(path: Path) -> Contract:
    with path.open("rb") as handle:
        return contract_from_dict(tomllib.load(handle))


def _quote(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _scalar(value: object) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, str):
        return _quote(value)
    return repr(value)


def contract_to_toml(contract: Contract) -> str:
    """Serialise a contract so it can be reviewed and committed like any other config."""
    lines = [f"name = {_quote(contract.name)}"]
    if contract.primary_key:
        lines.append("primary_key = [" + ", ".join(_quote(k) for k in contract.primary_key) + "]")
    if contract.strict_columns:
        lines.append("strict_columns = true")
    if contract.freshness_field is not None:
        lines.append(f"freshness_field = {_quote(contract.freshness_field)}")
        lines.append(f"max_age_seconds = {contract.max_age_seconds!r}")
    for spec in contract.fields:
        lines += ["", "[[fields]]", f"name = {_quote(spec.name)}", f'type = "{spec.type.value}"']
        if spec.nullable:
            lines.append("nullable = true")
        if spec.unique:
            lines.append("unique = true")
        for key in ("min", "max", "max_length"):
            value = getattr(spec, key)
            if value is not None:
                lines.append(f"{key} = {_scalar(value)}")
        if spec.pattern is not None:
            lines.append(f"pattern = {_quote(spec.pattern)}")
        if spec.allowed is not None:
            lines.append("allowed = [" + ", ".join(_quote(a) for a in spec.allowed) + "]")
    for rule in contract.rules:
        lines += [
            "",
            "[[rules]]",
            f"name = {_quote(rule.name)}",
            f"expression = {_quote(rule.expression)}",
        ]
    return "\n".join(lines) + "\n"
