"""Frozen benchmarks and temporal negative controls for BAYES-01."""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
import json
import math
from pathlib import Path
import subprocess
import sys
from typing import NotRequired, TypedDict

import pytest

from scripts.evals.run_bayes_adherence_replay import (
    SyntheticDay,
    _day,
    _schedule,
    forecast,
    main,
    summarize,
)


def test_four_day_reference_and_future_independence() -> None:
    days = [_day(0, 1), SyntheticDay((), ()), _day(2, 0.8), _day(3, 1)]
    rows = forecast(days)
    assert [r.daily for r in rows] == pytest.approx([0.5, 1 / 3, 1 / 3, 0.5])
    assert [r.outcome for r in rows] == [0, None, 1, 0]
    assert rows[3].v1 == pytest.approx(3 / 8)
    revised = forecast([*days[:2], _day(2, 1), _day(3, 0)])
    assert revised[:2] == rows[:2]
    assert revised[2].probabilities() == rows[2].probabilities()
    assert rows[1].beta_2 == pytest.approx(2 / 5)
    assert rows[1].beta_3 == pytest.approx(3 / 7)
    assert rows[2].probabilities() == rows[1].probabilities()
    assert revised[3].daily != rows[3].daily
    assert revised[3].v1 != rows[3].v1


def test_cli_preserves_worse_result_and_outputs_only_aggregates(
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    main(["--synthetic"])
    first = capsys.readouterr().out
    isolated = subprocess.run(
        [sys.executable, "-m", "scripts.evals.run_bayes_adherence_replay", "--synthetic"],
        cwd=Path(__file__).resolve().parents[1],
        env={
            "HOME": str(tmp_path),
            "TESTING": "true",
            "APP_ENV": "test",
            "SERVER_SALT": "synthetic-replay",
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONNOUSERSITE": "1",
            "DATABASE_URL": "unreachable://must-never-be-used",
        },
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert isolated.returncode == 0, isolated.stderr
    assert first == isolated.stdout
    assert all(s not in first for s in ("subject", "2026-", "example.invalid", "payload"))
    report = json.loads(first)
    four = report["four_days"]
    assert four["coverage"] == 0.75 and four["excluded_days"] == {"missing": 1}
    assert four["constant"]["brier"] == 0.25
    assert four["beta_2"]["brier"] == pytest.approx(43 / 150, abs=1e-12)
    assert four["beta_3"]["brier"] == pytest.approx((0.5 + 16 / 49) / 3, abs=1e-12)
    assert four["mean_gap"] == pytest.approx(0.2 / 3)
    assert four["mean_incomplete_gap"] == pytest.approx(0.2)
    assert four["daily"]["calibration_error"] == pytest.approx(5 / 9)
    assert four["daily"]["brier"] == pytest.approx(17 / 54, abs=1e-12)
    assert four["daily"]["log_loss"] == pytest.approx(math.log(12) / 3, abs=1e-12)
    assert four["v1"]["brier"] == pytest.approx(481 / 1728, abs=1e-12)
    assert four["daily_minus_constant_brier"] > four["daily_minus_v1_brier"] > 0
    assert [b["n"] for b in four["daily"]["bins"]] == [0, 1, 2, 0, 0]
    assert four["daily"]["bins"][1]["observed_rate"] == 1
    assert four["daily"]["bins"][0]["observed_rate"] is None
    assert report["meal_only"]["daily"]["n"] == 0
    assert report["meal_only"]["daily"]["brier"] is None
    assert report["meal_only"]["daily"]["log_loss"] is None
    assert report["mixed"]["v1"]["brier"] == pytest.approx((1.07 / 2.07) ** 2)
    assert report["mixed"]["daily"]["brier"] == 0.25
    _assert_matrix(report["matrix"])
    _assert_weighted_controls(report["weighted_brier"])


def test_no_implicit_run_or_incomplete_baseline() -> None:
    with pytest.raises(SystemExit):
        main([])
    assert summarize([])["coverage"] is None
    result = summarize([SyntheticDay((), None), _day(1, 1)])
    assert result["v1"] is None
    assert result["daily_minus_v1_brier"] is None


def test_late_report_cannot_change_forecast_or_supply_an_outcome() -> None:
    original = _day(0, 0)
    row = original.closes[0]
    assert row.timestamp is not None
    late = replace(row, timestamp=row.timestamp + timedelta(days=1))
    rows = forecast([SyntheticDay((late,), ()), _day(1, 1)])
    assert rows[0].outcome is None and rows[0].exclusion == "late"
    assert rows[1].daily == 0.5


def test_exact_one_fifth_edge_preserves_v1_loss_and_places_both_in_second_bin() -> None:
    days = [_day(i, 1.0) for i in range(4)]
    rows = forecast(days)
    assert rows[-1].v1 == 1.0 - 4 / 5
    assert rows[-1].daily == rows[-1].v1_bin_probability == 0.2
    report = json.loads(json.dumps(summarize(days)))
    for key in ("daily", "v1"):
        assert [group["n"] for group in report[key]["bins"]] == [0, 3, 1, 0, 0]
    losses = [p.v1**2 for p in rows if p.v1 is not None]
    assert report["v1"]["brier"] == math.fsum(losses) / 4


class _Bin(TypedDict):
    n: int


class _Metrics(TypedDict):
    n: int
    bins: list[_Bin]
    brier: float
    log_loss: float
    calibration_error: float


class _MatrixReport(TypedDict):
    """Only the fixed matrix has observed days and complete v1 history in every prefix."""

    excluded_days: dict[str, int]
    coverage: float
    observed_rate: float
    mean_gap: float
    mean_incomplete_gap: float | None
    full_schedule_rate: NotRequired[float]
    adaptation_days: NotRequired[dict[str, int | None]]
    constant: _Metrics
    daily: _Metrics
    v1: _Metrics
    beta_2: _Metrics
    beta_3: _Metrics
    previous: _Metrics
    cumulative: _Metrics


def _assert_matrix(matrix: dict[str, dict[str, _MatrixReport]]) -> None:
    assert set(matrix) == {f"B{i:02d}" for i in range(1, 13)}
    for series in matrix.values():
        assert set(series) == {"7", "14", "28", "56"}
        for length, report in series.items():
            n = int(length) - sum(report["excluded_days"].values())
            assert report["coverage"] == n / int(length)
            for metrics in (
                report["constant"],
                report["daily"],
                report["v1"],
                report["beta_2"],
                report["beta_3"],
                report["previous"],
                report["cumulative"],
            ):
                assert metrics["n"] == n == sum(group["n"] for group in metrics["bins"])
                assert 0 <= metrics["brier"] <= 1
                assert metrics["log_loss"] > 0
                assert 0 <= metrics["calibration_error"] <= 1
    assert matrix["B01"]["56"]["observed_rate"] == 0
    assert matrix["B01"]["56"]["mean_incomplete_gap"] is None
    assert matrix["B02"]["7"]["daily"] == matrix["B04"]["7"]["daily"]
    assert matrix["B02"]["7"]["mean_gap"] < 0.05
    assert matrix["B03"]["7"]["mean_gap"] == pytest.approx(0.2)
    assert matrix["B04"]["7"]["mean_gap"] > 0.5
    assert matrix["B05"]["7"]["mean_gap"] > matrix["B05"]["56"]["mean_gap"]
    assert matrix["B06"]["7"]["mean_gap"] < matrix["B06"]["56"]["mean_gap"]
    assert matrix["B08"]["14"]["observed_rate"] == pytest.approx(2 / 7)
    assert matrix["B09"]["28"]["coverage"] == pytest.approx(4 / 7)
    assert matrix["B10"]["56"]["coverage"] == 0.5
    assert matrix["B10"]["56"]["observed_rate"] == 0
    assert matrix["B10"]["56"]["full_schedule_rate"] == matrix["B07"]["56"]["observed_rate"] == 0.5
    assert matrix["B11"]["7"]["adaptation_days"]["daily"] is None
    assert matrix["B11"]["14"]["adaptation_days"]["daily"] == 4
    assert matrix["B11"]["14"]["adaptation_days"]["previous"] == 1
    assert matrix["B11"]["56"]["adaptation_days"]["constant"] is None
    assert matrix["B12"]["28"]["coverage"] == 0.75


def _assert_weighted_controls(table: dict[str, dict[str, float]]) -> None:
    # Frozen independently enumerated IID population losses rounded to six decimals.
    for rate, v1, daily, beta_2 in (
        ("0.2", 0.163514, 0.178272, 0.181157),
        ("0.5", 0.303850, 0.271605, 0.264463),
        ("0.8", 0.272069, 0.178272, 0.181157),
    ):
        values = table[rate]
        assert values["constant"] == pytest.approx(0.25)
        assert values["v1"] == pytest.approx(v1, abs=5e-7)
        assert values["daily"] == pytest.approx(daily, abs=5e-7)
        assert values["beta_2"] == pytest.approx(beta_2, abs=5e-7)
        p = float(rate)
        # E[(Y-p_hat)^2] = Var(Y) + Var(p_hat) + bias^2.
        expected = p * (1 - p) * (1 + 7 / 169) + ((3 - 6 * p) / 13) ** 2
        assert values["beta_3"] == pytest.approx(expected, abs=1e-12)


def test_omitted_days_have_no_visible_value_and_replay_prefixes_are_stable() -> None:
    days = _schedule()["B10"]
    assert all(day == SyntheticDay((), ()) for day in days[1::2])
    rows = forecast(days[:14])
    assert forecast(days[:7]) == rows[:7]
    assert rows[2].probabilities() == rows[1].probabilities()
    assert rows[8].daily == pytest.approx(1 / 5)
