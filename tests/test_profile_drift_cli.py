import random
from pathlib import Path

import pytest

from contractkit.cli import main
from contractkit.contract import Contract, FieldSpec, FieldType
from contractkit.drift import (
    detect_drift,
    format_drift,
    ks_statistic,
    psi_categorical,
    psi_from_shares,
    psi_numeric,
    status_for,
)
from contractkit.profile import format_profile, infer_contract, infer_type, profile_rows
from contractkit.validate import validate_rows

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


def normal(n: int, mean: float, seed: int) -> list[float]:
    rng = random.Random(seed)
    return [rng.gauss(mean, 1.0) for _ in range(n)]


def test_psi_is_near_zero_for_the_same_distribution_and_large_after_a_shift() -> None:
    reference = normal(2000, 0.0, 1)
    same = normal(2000, 0.0, 2)
    shifted = normal(2000, 1.5, 3)
    assert psi_numeric(reference, same) < 0.1
    assert psi_numeric(reference, shifted) > 0.25
    assert psi_numeric(reference, reference) == pytest.approx(0.0, abs=1e-9)


def test_psi_categorical() -> None:
    ref = ["a"] * 50 + ["b"] * 50
    assert psi_categorical(ref, list(ref)) == pytest.approx(0.0, abs=1e-9)
    assert psi_categorical(ref, ["a"] * 95 + ["b"] * 5) > 0.25
    assert psi_categorical(ref, ["c"] * 100) > 0.25


def test_psi_validation() -> None:
    with pytest.raises(ValueError):
        psi_from_shares([0.5], [0.5, 0.5])
    with pytest.raises(ValueError):
        psi_numeric([1.0], [1.0])


def test_ks_statistic() -> None:
    assert ks_statistic([1, 2, 3], [1, 2, 3]) == 0.0
    assert ks_statistic([1, 2, 3], [10, 11, 12]) == 1.0
    assert ks_statistic([1, 1, 2], [1, 2, 2]) == pytest.approx(1 / 3)
    with pytest.raises(ValueError):
        ks_statistic([], [1.0])


def test_status_thresholds() -> None:
    assert [status_for(x) for x in (0.0, 0.1, 0.3)] == ["ok", "warn", "alert"]


def test_detect_drift_flags_only_the_shifted_field() -> None:
    contract = Contract(
        "t",
        (
            FieldSpec("x", FieldType.FLOAT),
            FieldSpec("y", FieldType.FLOAT),
            FieldSpec("c", FieldType.STR),
        ),
    )
    ref = [
        {"x": a, "y": b, "c": "p"}
        for a, b in zip(normal(1500, 0, 1), normal(1500, 5, 2), strict=True)
    ]
    cur = [
        {"x": a, "y": b, "c": "p"}
        for a, b in zip(normal(1500, 2.0, 3), normal(1500, 5, 4), strict=True)
    ]
    results = {r.field: r for r in detect_drift(contract, ref, cur)}
    assert results["x"].status == "alert"
    assert results["y"].status == "ok"
    assert results["c"].status == "ok"
    assert "alert" in format_drift(list(results.values()))


def test_infer_type_prefers_the_narrowest_fit() -> None:
    assert infer_type([1, 2, None]).value == "int"
    assert infer_type([1, 2.5]).value == "float"
    assert infer_type([True, False]).value == "bool"
    assert infer_type(["a", 1]).value == "str"
    assert infer_type([None]).value == "str"


def test_infer_contract_from_text_rows_accepts_its_own_data() -> None:
    rows = [
        {
            "id": str(i),
            "amount": f"{i * 1.5}",
            "tier": "gold" if i % 2 else "basic",
            "note": None if i % 3 else "x",
        }
        for i in range(1, 41)
    ]
    inferred = infer_contract("sample", rows)
    by_name = {f.name: f for f in inferred.fields}
    assert by_name["id"].type is FieldType.INT and by_name["id"].unique
    assert by_name["amount"].type is FieldType.FLOAT
    assert by_name["tier"].allowed == ("basic", "gold")
    assert by_name["note"].nullable
    typed = [
        {"id": int(r["id"]), "amount": float(r["amount"]), "tier": r["tier"], "note": r["note"]}
        for r in rows
    ]
    assert validate_rows(inferred, typed).ok


def test_profile_rows() -> None:
    profiles = {p.name: p for p in profile_rows([{"a": 1, "b": "x"}, {"a": 3, "b": None}])}
    assert profiles["a"].mean == 2.0 and profiles["a"].std == 1.0
    assert profiles["b"].nulls == 1 and profiles["b"].null_rate == 0.5
    assert "column" in format_profile(list(profiles.values()))
    with pytest.raises(ValueError):
        profile_rows([])


def test_cli_validate_exit_codes(capsys: pytest.CaptureFixture[str]) -> None:
    contract = str(EXAMPLES / "orders.toml")
    assert main(["validate", contract, str(EXAMPLES / "orders_good.csv")]) == 0
    assert "PASSED" in capsys.readouterr().out
    assert main(["validate", contract, str(EXAMPLES / "orders_bad.csv")]) == 1
    assert "FAILED" in capsys.readouterr().out


def test_cli_infer_then_validate_round_trip(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["infer", str(EXAMPLES / "orders_good.csv"), "--name", "orders_inferred"]) == 0
    toml_text = capsys.readouterr().out
    path = tmp_path / "inferred.toml"
    path.write_text(toml_text, encoding="utf-8")
    assert main(["validate", str(path), str(EXAMPLES / "orders_good.csv")]) == 0


def test_cli_profile_and_drift(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["profile", str(EXAMPLES / "orders_good.csv")]) == 0
    assert "amount" in capsys.readouterr().out

    contract = tmp_path / "c.toml"
    contract.write_text('name = "m"\n[[fields]]\nname = "v"\ntype = "float"\n', encoding="utf-8")
    ref, cur = tmp_path / "ref.csv", tmp_path / "cur.csv"
    ref.write_text(
        "v\n" + "\n".join(f"{x:.4f}" for x in normal(800, 0, 1)) + "\n", encoding="utf-8"
    )
    cur.write_text(
        "v\n" + "\n".join(f"{x:.4f}" for x in normal(800, 3, 2)) + "\n", encoding="utf-8"
    )
    assert main(["drift", str(contract), str(ref), str(cur)]) == 1
    assert main(["drift", str(contract), str(ref), str(ref)]) == 0
