"""Score a fixed synthetic journal against v1 and a constant on paired days."""

from __future__ import annotations

import argparse
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
import json
from itertools import product
from math import fsum, log, log1p
from statistics import fmean

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.routers.nutrition_log import _event_from_day_close, _event_from_meal_log
from app.schemas.nutrition_log import DayCloseRequest, MealLogRequest
from core.analyzer.store_sqlalchemy import SQLAlchemyAnalyzerStore
from core.bayes.adherence_adapter import DomainEvent
from core.bayes.adherence_service import AdherenceService
from core.bayes.daily_adherence import WINDOW_DAYS, Closing, estimate_daily, resolve_day
from core.db import load_canonical_orm_metadata
from core.models import User

_START = date(2026, 1, 1)
_SUBJECT = 1
_LENGTHS = (7, 14, 28, 56)
_SWITCH = 3


@dataclass(frozen=True)
class SyntheticDay:
    """v1_events is the exact accepted stream available by the end of this day."""

    closes: tuple[Closing, ...]
    v1_events: tuple[DomainEvent, ...] | None


@dataclass(frozen=True)
class Forecast:
    daily: float
    beta_2: float
    beta_3: float
    previous: float
    cumulative: float
    v1: float | None
    v1_bin_probability: float | None
    outcome: int | None
    exclusion: str | None
    gap: float | None

    def probabilities(self) -> dict[str, float | None]:
        return {
            "daily": self.daily,
            "beta_2": self.beta_2,
            "beta_3": self.beta_3,
            "previous": self.previous,
            "cumulative": self.cumulative,
            "constant": 0.5,
            "v1": self.v1,
        }


def _day(offset: int, score: float) -> SyntheticDay:
    day = _START + timedelta(days=offset)
    closed = Closing(
        _SUBJECT,
        day,
        "day_close",
        "day_closed",
        {"applied": True, "adherence_score": score},
        datetime.combine(day, datetime.min.time(), timezone.utc) + timedelta(hours=20),
    )
    event = _event_from_day_close(DayCloseRequest(day=day, adherence_score=score))
    return SyntheticDay((closed,), (event,))


def forecast(days: Sequence[SyntheticDay]) -> list[Forecast]:
    """Only the synthetic fixture supplies as-of availability and complete v1 history."""
    metadata = load_canonical_orm_metadata()
    engine = create_engine("sqlite:///:memory:")
    history: list[Closing] = []
    observed = incomplete = 0
    previous = 0.5
    predictions: list[Forecast] = []
    try:
        metadata.create_all(engine)
        with Session(engine) as session:
            session.add(User(id=_SUBJECT, name="Synthetic", email="fixture@example.invalid"))
            session.commit()
            service = AdherenceService(SQLAlchemyAnalyzerStore(session))
            complete = True
            for offset, entry in enumerate(days):
                day = _START + timedelta(days=offset)
                oldest = day - timedelta(days=WINDOW_DAYS)
                history = [row for row in history if row.day >= oldest]
                estimate = estimate_daily(history, subject_id=_SUBJECT, today=day)
                p = estimate.incomplete_probability
                # The synthetic window is complete, including dates with no report.
                k = (estimate.incomplete_shape or 1.0) - 1
                beta_2 = (2 + k) / (4 + estimate.observed_days)
                beta_3 = (3 + k) / (6 + estimate.observed_days)
                expanding = (1 + incomplete) / (2 + observed)
                baseline = service.get(_SUBJECT) if complete else None

                # Open this day's outcome only after freezing both probabilities.
                score, reason = resolve_day(entry.closes, subject_id=_SUBJECT, day=day)
                outcome = None if score is None else int(score < 1)
                predictions.append(
                    Forecast(
                        daily=0.5 if p is None else p,
                        beta_2=beta_2,
                        beta_3=beta_3,
                        previous=previous,
                        cumulative=expanding,
                        gap=None if score is None else 1 - score,
                        v1=baseline.risk_slip if baseline else None,
                        # Subtracting the complementary mean can move exact bin edges down.
                        v1_bin_probability=(
                            baseline.beta / (baseline.alpha + baseline.beta) if baseline else None
                        ),
                        outcome=outcome,
                        exclusion=reason,
                    )
                )
                if outcome is not None:
                    observed += 1
                    incomplete += outcome
                    previous = (1 + outcome) / 3
                history.extend(row for row in entry.closes if row.day == day)
                if entry.v1_events is None:
                    complete = False
                elif complete:
                    for event in entry.v1_events:
                        service.record_domain_event(_SUBJECT, event)
    finally:
        engine.dispose()
    return predictions


def _metrics(
    pairs: list[tuple[float, int]], *, bin_probabilities: list[float] | None = None
) -> dict[str, object]:
    bins: list[list[tuple[float, int]]] = [[] for _ in range(5)]
    for index, (probability, outcome) in enumerate(pairs):
        if bin_probabilities is not None:
            probability = bin_probabilities[index]
        bins[min(int(probability * 5), 4)].append((probability, outcome))
    calibration = fsum(abs(fsum(p - y for p, y in group)) for group in bins)
    return {
        "n": len(pairs),
        "brier": fmean((p - y) ** 2 for p, y in pairs) if pairs else None,
        "log_loss": fmean(-log(p) if y else -log1p(-p) for p, y in pairs) if pairs else None,
        "calibration_error": calibration / len(pairs) if pairs else None,
        "bins": [
            {
                "n": len(group),
                "mean_forecast": fmean(p for p, _ in group) if group else None,
                "observed_rate": fmean(y for _, y in group) if group else None,
            }
            for group in bins
        ],
    }


def summarize(days: Sequence[SyntheticDay]) -> dict[str, object]:
    return _summarize(forecast(days))


def _summarize(predictions: Sequence[Forecast]) -> dict[str, object]:
    daily = [(r.daily, r.outcome) for r in predictions if r.outcome is not None]
    v1 = [(r.v1, r.outcome) for r in predictions if r.outcome is not None and r.v1 is not None]
    v1_bins = [
        r.v1_bin_probability
        for r in predictions
        if r.outcome is not None and r.v1_bin_probability is not None
    ]
    complete = len(v1) == len(daily)
    losses = [(p - y) ** 2 for p, y in daily]
    gaps = [r.gap for r in predictions if r.gap is not None]
    incomplete = sum(y for _, y in daily)
    return {
        "days": len(predictions),
        "coverage": len(daily) / len(predictions) if predictions else None,
        "observed_rate": incomplete / len(daily) if daily else None,
        "mean_gap": fmean(gaps) if gaps else None,
        "mean_incomplete_gap": fsum(gaps) / incomplete if incomplete else None,
        "excluded_days": dict(Counter(r.exclusion for r in predictions if r.exclusion)),
        "daily": _metrics(daily),
        "beta_2": _metrics([(r.beta_2, r.outcome) for r in predictions if r.outcome is not None]),
        "beta_3": _metrics([(r.beta_3, r.outcome) for r in predictions if r.outcome is not None]),
        "previous": _metrics(
            [(r.previous, r.outcome) for r in predictions if r.outcome is not None]
        ),
        "cumulative": _metrics(
            [(r.cumulative, r.outcome) for r in predictions if r.outcome is not None]
        ),
        "constant": _metrics([(0.5, y) for _, y in daily]),
        "v1": _metrics(v1, bin_probabilities=v1_bins) if complete else None,
        "daily_minus_constant_brier": fmean(losses) - 0.25 if losses else None,
        "daily_minus_v1_brier": (
            fmean(losses) - fmean((p - y) ** 2 for p, y in v1) if losses and complete else None
        ),
    }


def _schedule() -> dict[str, list[SyntheticDay]]:
    """Build fixed streams once. Omitted days expose neither a close nor a v1 event."""
    streams: dict[str, list[SyntheticDay]] = {}
    for i in range(max(_LENGTHS)):
        alternating = 1.0 if i % 2 == 0 else 0.4
        progress = min(i / 27, 1.0)
        scores: dict[str, float | None] = {
            "B01": 1.0,
            "B02": (0.95, 0.97, 0.99)[i % 3],
            "B03": 0.8,
            "B04": (0.3, 0.4, 0.5)[i % 3],
            "B05": 0.4 + 0.6 * progress,
            "B06": 1.0 - 0.6 * progress,
            "B07": alternating,
            "B08": 0.4 if (_START + timedelta(days=i)).weekday() >= 5 else 1.0,
            "B09": None if i % 7 in (1, 4, 6) else alternating,
            "B10": None if i % 2 else 1.0,
            "B11": 1.0 if i < _SWITCH else 0.4,
            "B12": (1.0, None, 0.8, 1.0)[i % 4],
        }
        for name, score in scores.items():
            entry = SyntheticDay((), ()) if score is None else _day(i, score)
            streams.setdefault(name, []).append(entry)
    return streams


def _matrix() -> dict[str, dict[str, dict[str, object]]]:
    results: dict[str, dict[str, dict[str, object]]] = {}
    for name, days in _schedule().items():
        rows = forecast(days)
        results[name] = {}
        for length in _LENGTHS:
            prefix = rows[:length]
            summary = _summarize(prefix)
            if name == "B10":
                # B07 has the same synthetic population before selective omission.
                # This diagnostic is computed after forecasting and never imputed.
                summary["full_schedule_rate"] = results["B07"][str(length)]["observed_rate"]
            if name == "B11":
                # Elapsed days before a forecast first favors the new binary outcome.
                delays: dict[str, int | None] = dict.fromkeys(rows[0].probabilities())
                for elapsed, row in enumerate(prefix[_SWITCH:]):
                    for model, value in row.probabilities().items():
                        if value is not None and value > 0.5 and delays[model] is None:
                            delays[model] = elapsed
                summary["adaptation_days"] = delays
            results[name][str(length)] = summary
    return results


def _weighted_brier() -> dict[str, dict[str, float]]:
    """Score all 256 length-eight histories using eight distinct count states."""
    # Fixed weights within each class make the count sufficient for these models.
    models = ("constant", "v1", "daily", "beta_2", "beta_3")
    by_count = []
    for k in range(8):
        history = [_day(i, 0.8 if i < k else 1.0) for i in range(7)]
        by_count.append(forecast([*history, SyntheticDay((), ())])[-1].probabilities())
    results = {}
    for rate in (0.2, 0.5, 0.8):
        losses: dict[str, list[float]] = {model: [] for model in models}
        for bits in product((0, 1), repeat=8):
            weight = rate ** sum(bits) * (1 - rate) ** (8 - sum(bits))
            predictions = by_count[sum(bits[:7])]
            for model in models:
                probability = predictions[model]
                if probability is None:
                    raise ValueError("Incomplete synthetic baseline")
                losses[model].append(weight * (probability - bits[-1]) ** 2)
        results[str(rate)] = {model: fsum(values) for model, values in losses.items()}
    return results


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--synthetic", action="store_true", required=True)
    parser.parse_args(argv)
    partial = _event_from_meal_log(MealLogRequest(log_type="partial", adherence_score=0.99))
    report = {
        "matrix": _matrix(),
        "weighted_brier": _weighted_brier(),
        "four_days": summarize([_day(0, 1), SyntheticDay((), ()), _day(2, 0.8), _day(3, 1)]),
        "meal_only": summarize([SyntheticDay((), (partial,) * 7)]),
        "mixed": summarize([SyntheticDay((), (partial,) * 7), _day(1, 1)]),
    }
    print(json.dumps(report, allow_nan=False, sort_keys=True))


if __name__ == "__main__":
    main()
