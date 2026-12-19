"""Independent reference values for the conditional daily projection."""

from collections.abc import Iterator
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from typing import cast

import pytest

from core.bayes.daily_adherence import Closing, estimate_daily, resolve_day

TODAY = date(2026, 2, 1)
YESTERDAY = TODAY - timedelta(days=1)


def _closing(age: int, score: object = 1.0) -> Closing:
    day = TODAY - timedelta(days=age)
    return Closing(
        1,
        day,
        "day_close",
        "day_closed",
        {"applied": True, "adherence_score": score},
        datetime(day.year, day.month, day.day, 23, tzinfo=timezone.utc),
    )


def test_only_one_subject_and_one_completed_week_contribute() -> None:
    close = _closing(1)
    ignored = [
        _closing(8),
        _closing(0),
        replace(close, subject_id=2),
        replace(close, source="meal_log"),
        replace(close, event_type="meal_logged"),
    ]
    empty = estimate_daily(ignored, subject_id=1, today=TODAY)
    assert empty.status == "prior_only"
    assert empty.observed_days == empty.coverage == 0
    assert empty.last_observation_days_ago is empty.incomplete_probability is None
    assert empty.exclusions == (("missing", 7),)
    first = estimate_daily([*ignored, _closing(7)], subject_id=1, today=TODAY)
    assert first.observed_days == 1 and first.last_observation_days_ago == 7
    assert first.coverage == pytest.approx(1 / 7)
    assert first.incomplete_probability == pytest.approx(1 / 3)

    rows = [_closing(age) for age in range(1, 8)]
    full = estimate_daily([*rows, close], subject_id=1, today=TODAY)
    assert full.status == "observed"
    assert full.last_observation_days_ago == full.coverage == 1
    assert full.observed_days == full.window_days == 7
    assert (full.incomplete_shape, full.complete_shape) == (1, 8)
    assert full.incomplete_probability == pytest.approx(1 / 9)
    mixed = estimate_daily(
        [*rows[2:], _closing(1, 0.99), _closing(2, 0)], subject_id=1, today=TODAY
    )
    assert (mixed.incomplete_shape, mixed.complete_shape) == (3, 6)
    assert mixed.incomplete_probability == pytest.approx(1 / 3)


@pytest.mark.parametrize("score", [True, False, float("nan"), float("inf"), -1, 2, "1", None])
def test_invalid_score_is_not_an_incomplete_day(score: object) -> None:
    assert resolve_day([_closing(1, score)], subject_id=1, day=YESTERDAY) == (None, "invalid")


def test_conflicts_and_exclusions_count_days_independent_of_row_order() -> None:
    rows = [
        _closing(1),
        _closing(1, 0.8),
        replace(_closing(2), timestamp=None),
        replace(_closing(3), timestamp=datetime(2026, 1, 29)),
        replace(_closing(4), timestamp=_closing(3).timestamp),
        replace(_closing(5), timestamp=_closing(6).timestamp),
        replace(_closing(6), payload=None),
        replace(_closing(7), payload={"applied": 1, "adherence_score": 0.3}),
    ]
    result = estimate_daily(rows, subject_id=1, today=TODAY)
    assert result == estimate_daily(rows[::-1], subject_id=1, today=TODAY)
    assert result.observed_days == 0
    assert dict(result.exclusions) == {
        "conflict": 1,
        "ambiguous_time": 3,
        "late": 1,
        "invalid": 1,
        "unapplied": 1,
    }


def test_empty_history_has_no_gap_and_counts_every_missing_day() -> None:
    empty = estimate_daily([], subject_id=1, today=TODAY)
    assert empty == estimate_daily([_closing(0)], subject_id=1, today=TODAY)
    assert empty.exclusions == (("missing", 7),)
    assert empty.mean_gap is empty.mean_incomplete_gap is None


def test_gap_denominators_exclude_invalid_missing_and_duplicate_reports() -> None:
    rows = [
        _closing(1, 1.0),
        _closing(2, 0.8),
        _closing(2, 0.8),
        _closing(3, 0.4),
        _closing(4, 0.3),
        _closing(4, 0.9),
        _closing(5, False),
        replace(_closing(6, 0.1), subject_id=2),
        replace(_closing(7, 0.1), timestamp=_closing(6).timestamp),
    ]
    result = estimate_daily(rows, subject_id=1, today=TODAY)
    assert result == estimate_daily(rows[::-1], subject_id=1, today=TODAY)
    assert result.observed_days == 3
    assert result.incomplete_probability == pytest.approx(3 / 5)
    assert result.mean_gap == pytest.approx(0.8 / 3)
    assert result.mean_incomplete_gap == pytest.approx(0.4)
    assert dict(result.exclusions) == {"invalid": 1, "missing": 1, "conflict": 1, "late": 1}


def test_one_scan_groups_only_completed_dates_and_rejects_ambiguous_identity() -> None:
    class CountedRows(list[Closing]):
        scans = 0

        def __iter__(self) -> Iterator[Closing]:
            self.scans += 1
            return super().__iter__()

    rows = CountedRows(
        [
            _closing(1, 0.8),
            _closing(7),
            _closing(8, 0.1),
            _closing(0, 0.1),
            replace(_closing(1), day=cast(date, [])),
            replace(_closing(2), subject_id=True),
            replace(_closing(3), subject_id=cast(int, [])),
        ]
    )
    result = estimate_daily(rows, subject_id=1, today=TODAY)
    assert rows.scans == 1
    assert result.observed_days == 2 and result.last_observation_days_ago == 1
    assert result.exclusions == (("missing", 5),)
    assert (result.incomplete_shape, result.complete_shape) == (2, 2)
    assert result.mean_gap == pytest.approx(0.1)
