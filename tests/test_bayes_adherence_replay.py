"""Frozen benchmarks and temporal negative controls for BAYES-01."""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
import json
import math
from pathlib import Path
import subprocess
import sys

import pytest

from scripts.evals.run_bayes_adherence_replay import SyntheticDay, _day, forecast, main, summarize


def test_four_day_reference_and_future_independence() -> None:
    days = [_day(0, 1), SyntheticDay((), ()), _day(2, 0.8), _day(3, 1)]
    rows = forecast(days)
    assert [r.daily for r in rows] == pytest.approx([0.5, 1 / 3, 1 / 3, 0.5])
    assert [r.outcome for r in rows] == [0, None, 1, 0]
    assert rows[3].v1 == pytest.approx(3 / 8)
    revised = forecast([*days[:2], _day(2, 1), _day(3, 0)])
    assert revised[:2] == rows[:2]
    assert (revised[2].daily, revised[2].v1) == (rows[2].daily, rows[2].v1)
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
