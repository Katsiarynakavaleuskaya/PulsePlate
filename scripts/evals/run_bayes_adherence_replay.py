"""Score a fixed synthetic journal against v1 and a constant on paired days."""

from __future__ import annotations

import argparse
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
import json
from math import log, log1p
from statistics import fmean

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.routers.nutrition_log import _event_from_day_close, _event_from_meal_log
from app.schemas.nutrition_log import DayCloseRequest, MealLogRequest
from core.analyzer.store_sqlalchemy import SQLAlchemyAnalyzerStore
from core.bayes.adherence_adapter import DomainEvent
from core.bayes.adherence_service import AdherenceService
from core.bayes.daily_adherence import Closing, estimate_daily, resolve_day
from core.db import load_canonical_orm_metadata
from core.models import User

_START = date(2026, 1, 1)
_SUBJECT = 1


@dataclass(frozen=True)
class SyntheticDay:
    """v1_events is the exact accepted stream available by the end of this day."""

    closes: tuple[Closing, ...]
    v1_events: tuple[DomainEvent, ...] | None


@dataclass(frozen=True)
class Forecast:
    daily: float
    v1: float | None
    v1_bin_probability: float | None
    outcome: int | None
    exclusion: str | None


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
                estimate = estimate_daily(history, subject_id=_SUBJECT, today=day)
                p = estimate.incomplete_probability
                baseline = service.get(_SUBJECT) if complete else None

                # Open this day's outcome only after freezing both probabilities.
                score, reason = resolve_day(entry.closes, subject_id=_SUBJECT, day=day)
                outcome = None if score is None else int(score < 1)
                predictions.append(
                    Forecast(
                        daily=0.5 if p is None else p,
                        v1=baseline.risk_slip if baseline else None,
                        # Subtracting the complementary mean can move exact bin edges down.
                        v1_bin_probability=(
                            baseline.beta / (baseline.alpha + baseline.beta) if baseline else None
                        ),
                        outcome=outcome,
                        exclusion=reason,
                    )
                )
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
    bins: list[list[int]] = [[] for _ in range(5)]
    for index, (probability, outcome) in enumerate(pairs):
        if bin_probabilities is not None:
            probability = bin_probabilities[index]
        bins[min(int(probability * 5), 4)].append(outcome)
    return {
        "n": len(pairs),
        "brier": fmean((p - y) ** 2 for p, y in pairs) if pairs else None,
        "log_loss": fmean(-log(p) if y else -log1p(-p) for p, y in pairs) if pairs else None,
        "bins": [
            {"n": len(group), "observed_rate": fmean(group) if group else None} for group in bins
        ],
    }


def summarize(days: Sequence[SyntheticDay]) -> dict[str, object]:
    predictions = forecast(days)
    daily = [(r.daily, r.outcome) for r in predictions if r.outcome is not None]
    v1 = [(r.v1, r.outcome) for r in predictions if r.outcome is not None and r.v1 is not None]
    v1_bins = [
        r.v1_bin_probability
        for r in predictions
        if r.outcome is not None and r.v1_bin_probability is not None
    ]
    complete = len(v1) == len(daily)
    losses = [(p - y) ** 2 for p, y in daily]
    return {
        "days": len(days),
        "coverage": len(daily) / len(days) if days else None,
        "excluded_days": dict(Counter(r.exclusion for r in predictions if r.exclusion)),
        "daily": _metrics(daily),
        "constant": _metrics([(0.5, y) for _, y in daily]),
        "v1": _metrics(v1, bin_probabilities=v1_bins) if complete else None,
        "daily_minus_constant_brier": fmean(losses) - 0.25 if losses else None,
        "daily_minus_v1_brier": (
            fmean(losses) - fmean((p - y) ** 2 for p, y in v1) if losses and complete else None
        ),
    }


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--synthetic", action="store_true", required=True)
    parser.parse_args(argv)
    partial = _event_from_meal_log(MealLogRequest(log_type="partial", adherence_score=0.99))
    report = {
        "four_days": summarize([_day(0, 1), SyntheticDay((), ()), _day(2, 0.8), _day(3, 1)]),
        "meal_only": summarize([SyntheticDay((), (partial,) * 7)]),
        "mixed": summarize([SyntheticDay((), (partial,) * 7), _day(1, 1)]),
    }
    print(json.dumps(report, allow_nan=False, sort_keys=True))


if __name__ == "__main__":
    main()
