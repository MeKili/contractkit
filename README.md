# contractkit

Data contracts as code. You describe what a dataset is supposed to look like in a small TOML file,
and `contractkit` checks real data against it, profiles it, drafts a contract from sample data,
and tells you when a new batch has drifted away from a reference batch.

It uses only the Python standard library.

## Why

Most data incidents are boring: a column arrives as text instead of a number, a key is duplicated,
a status value nobody planned for shows up, or the data quietly stops being fresh. Others are
quieter still, where every row is valid but the distribution has moved and a model trained on last
year's data no longer fits. A contract makes the first kind loud and a drift report makes the
second kind visible, before a dashboard or a model has to discover it.

## Architecture

```mermaid
flowchart LR
    D[CSV / JSONL] --> R[io: read and cast]
    C[contract.toml] --> V[validate]
    R --> V
    V --> P[report: rule counts and examples]
    R --> F[profile + infer]
    F --> C
    R --> X[drift: PSI and KS vs reference]
    C --> X
```

## What a contract can express

Per field: `type` (`int`, `float`, `str`, `bool`, `date`, `datetime`), `nullable`, `min`, `max`,
`allowed` values, a regex `pattern`, `max_length` and `unique`. Per dataset: a composite
`primary_key`, `strict_columns` to reject unexpected columns, a freshness rule
(`freshness_field` and `max_age_seconds`), and any number of named `[[rules]]` that compare
fields against each other.

```toml
name = "orders"
primary_key = ["order_id"]
strict_columns = true

[[fields]]
name = "order_id"
type = "str"
unique = true
pattern = "ORD-[0-9]{4}"

[[fields]]
name = "amount"
type = "float"
min = 0.0
max = 10000.0

[[fields]]
name = "quantity"
type = "int"

[[fields]]
name = "unit_price"
type = "float"

[[rules]]
name = "amount_matches_total"
expression = "abs(amount - quantity * unit_price) <= 0.01"
```

A rule's `expression` is a small, safe formula over the contract's own fields: comparisons
(`<`, `<=`, `>`, `>=`, `==`, `!=`, chainable as in `low <= value <= high`), `and` / `or`,
arithmetic (`+ - * /`), and `abs()`. It is parsed with `ast` and evaluated by a whitelist, not
`eval`, so there is no way to call another function, read an attribute, or import anything. A
rule is skipped for a row where one of its fields is null, since there is nothing to compare;
fields loaded from a contract are already cast to the right type, so a rule that genuinely
compares a string with a number is reported as a violation instead of raising.

## Setup

```bash
uv sync
uv run pytest
```

## Usage

Validate (the exit code is 1 when any rule is violated, so it works as a CI or pipeline gate):

```bash
uv run contractkit validate examples/orders.toml examples/orders_good.csv
uv run contractkit validate examples/orders.toml examples/orders_bad.csv
```

Draft a contract from sample data, then edit it by hand:

```bash
uv run contractkit infer examples/orders_good.csv --name orders > orders.toml
```

Profile a dataset, or compare a new batch with a reference (exit code 1 on a PSI alert):

```bash
uv run contractkit profile examples/orders_good.csv
uv run contractkit drift contract.toml reference.csv current.csv
```

From Python:

```python
from pathlib import Path

from contractkit.contract import load_contract
from contractkit.io import read_rows
from contractkit.validate import format_report, validate_rows

contract = load_contract(Path("examples/orders.toml"))
report = validate_rows(contract, read_rows(Path("examples/orders_bad.csv"), contract))
print(format_report(report))
```

## Drift metrics

- **PSI** (population stability index) compares binned distributions. For numeric fields the bin
  edges come from the reference quantiles, so every bin starts with about the same share of the
  reference. The usual rule of thumb, which this tool uses, is below 0.1 stable, 0.1 to 0.25 worth a
  look, above 0.25 a real shift.
- **KS** is the largest gap between the two empirical cumulative distributions, reported for numeric
  fields as a second opinion that does not depend on binning.

## Design notes

- **Counts are exact, examples are capped.** A million bad rows will not flood the terminal, but the
  per-rule totals are always correct.
- **CSV casting never crashes.** If a value cannot be cast to the declared type it is kept as text and
  reported as a type violation, so one dirty cell cannot hide every other problem.
- **Booleans are not integers.** Python treats `True` as `1`, which would let flags slip into numeric
  columns, so the type check excludes it.
- **Inferred contracts are drafts.** Limits come from what was observed, so a small sample gives
  narrow ranges. Review them before relying on them.
- **Cross-field rules run per row.** They see one row at a time, so they can check that two fields
  of the same record agree, but they cannot aggregate across rows or compare one row with another.
- **Limitations.** Everything is loaded into memory, which suits files up to a few million rows. There
  is no cross-table referential checks.

## Tests

```bash
uv run ruff format --check . && uv run ruff check . && uv run mypy src && uv run pytest
```
