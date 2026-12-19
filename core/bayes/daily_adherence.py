"""Conditional probability of an incomplete self-report on a day with a valid close."""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Literal

from core.bayes.adherence_model import AdherenceState, compute_metrics, update_state

WINDOW_DAYS = 7


@dataclass(frozen=True)
class Closing:
    """Synthetic availability for replay or recording time for a current snapshot."""

    subject_id: int
    day: date
    source: str
    event_type: str
    payload: object
    timestamp: datetime | None


@dataclass(frozen=True)
class DailyEstimate:
    """Beta parameters describe the latent rate, never a prediction accuracy."""

    status: Literal["observed", "prior_only", "truncated"]
    observed_days: int
    coverage: float | None
    last_observation_days_ago: int | None
    incomplete_probability: float | None
    incomplete_shape: float | None
    complete_shape: float | None
    exclusions: tuple[tuple[str, int], ...]
    window_days: int = WINDOW_DAYS


def _rejection(row: Closing) -> str | None:
    if not isinstance(row.payload, dict):
        return "invalid"
    if row.payload.get("applied") is not True:
        return "unapplied"
    score = row.payload.get("adherence_score")
    if isinstance(score, bool) or not isinstance(score, (float, int)) or not 0 <= score <= 1:
        return "invalid"
    if row.timestamp is None or row.timestamp.utcoffset() is None:
        return "ambiguous_time"
    recorded = row.timestamp.astimezone(timezone.utc).date()
    if recorded != row.day:
        return "late" if recorded > row.day else "ambiguous_time"
    return None


def resolve_day(
    rows: Sequence[Closing], *, subject_id: int, day: date
) -> tuple[float | None, str | None]:
    """Collapse duplicates and account for an excluded day exactly once."""
    scores: set[float] = set()
    reasons: set[str] = set()
    for row in rows:
        if (
            row.subject_id != subject_id
            or row.day != day
            or row.source != "day_close"
            or row.event_type != "day_closed"
        ):
            continue
        reason = _rejection(row)
        if reason is not None:
            reasons.add(reason)
        elif isinstance(row.payload, dict):
            scores.add(row.payload["adherence_score"])
    if len(scores) > 1:
        return None, "conflict"
    if scores:
        return scores.pop(), None
    for reason in ("invalid", "ambiguous_time", "unapplied", "late"):
        if reason in reasons:
            return None, reason
    return None, "missing"


def estimate_daily(
    rows: Sequence[Closing], *, subject_id: int, today: date, truncated: bool = False
) -> DailyEstimate:
    """Project the seven completed UTC dates without reading or persisting v1 state."""
    if truncated:
        return DailyEstimate("truncated", 0, None, None, None, None, None, ())
    state = AdherenceState.default()
    excluded: Counter[str] = Counter()
    age = None
    for days_ago in range(WINDOW_DAYS, 0, -1):
        score, reason = resolve_day(
            rows, subject_id=subject_id, day=today - timedelta(days=days_ago)
        )
        if reason is not None:
            excluded[reason] += 1
            continue
        age = days_ago
        state = update_state(state, "meal_logged" if score == 1 else "slip")
    return DailyEstimate(
        status="observed" if state.n else "prior_only",
        observed_days=state.n,
        coverage=state.n / WINDOW_DAYS,
        last_observation_days_ago=age,
        incomplete_probability=compute_metrics(state)[0] if state.n else None,
        incomplete_shape=state.beta,
        complete_shape=state.alpha,
        exclusions=tuple(sorted(excluded.items())),
    )
