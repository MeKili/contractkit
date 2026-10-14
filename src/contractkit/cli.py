"""Command line: ``infer``, ``validate``, ``profile`` and ``drift``.

Exit code 1 means a check failed, so the commands can gate a pipeline.
"""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from pathlib import Path

from contractkit.contract import contract_to_toml, load_contract
from contractkit.drift import detect_drift, format_drift
from contractkit.io import read_rows
from contractkit.profile import format_profile, infer_contract, profile_rows
from contractkit.validate import format_report, validate_rows


def dataset_name(path: Path) -> str:
    """Default contract name: the file name without its extension."""
    return path.stem.replace("-", "_").replace(" ", "_")


def _cmd_infer(args: argparse.Namespace) -> int:
    rows = read_rows(args.data)
    print(contract_to_toml(infer_contract(args.name or dataset_name(args.data), rows)), end="")
    return 0


def _cmd_validate(args: argparse.Namespace) -> int:
    contract = load_contract(args.contract)
    report = validate_rows(contract, read_rows(args.data, contract))
    print(format_report(report))
    return 0 if report.ok else 1


def _cmd_profile(args: argparse.Namespace) -> int:
    print(format_profile(profile_rows(read_rows(args.data))))
    return 0


def _cmd_drift(args: argparse.Namespace) -> int:
    contract = load_contract(args.contract)
    results = detect_drift(
        contract, read_rows(args.reference, contract), read_rows(args.current, contract)
    )
    print(format_drift(results))
    return 1 if any(r.status == "alert" for r in results) else 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="contractkit", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    infer = sub.add_parser("infer", help="draft a contract from sample data (prints TOML)")
    infer.add_argument("data", type=Path)
    infer.add_argument("--name")
    infer.set_defaults(func=_cmd_infer)

    validate = sub.add_parser("validate", help="check a dataset against a contract")
    validate.add_argument("contract", type=Path)
    validate.add_argument("data", type=Path)
    validate.set_defaults(func=_cmd_validate)

    profile = sub.add_parser("profile", help="summarise every column")
    profile.add_argument("data", type=Path)
    profile.set_defaults(func=_cmd_profile)

    drift = sub.add_parser("drift", help="compare a current dataset with a reference")
    drift.add_argument("contract", type=Path)
    drift.add_argument("reference", type=Path)
    drift.add_argument("current", type=Path)
    drift.set_defaults(func=_cmd_drift)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    code: int = args.func(args)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
