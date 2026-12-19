"""Conditional probability of an incomplete self-report on a day with a valid close."""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from math import fsum
from typing import Literal

from core.bayes.adherence_model import AdherenceState

WINDOW_DAYS = 7
_PRIOR = AdherenceState.default()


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
    mean_gap: float | None = None
    mean_incomplete_gap: float | None = None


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
            type(row.subject_id) is not int
            or type(subject_id) is not int
            or row.subject_id != subject_id
            or type(row.day) is not date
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
    if not rows:
        return DailyEstimate(
            "prior_only", 0, 0.0, None, None, _PRIOR.beta, _PRIOR.alpha, (("missing", WINDOW_DAYS),)
        )

    oldest = today - timedelta(days=WINDOW_DAYS)
    by_day: dict[date, list[Closing]] = defaultdict(list)
    for row in rows:
        if type(row.day) is date and oldest <= row.day < today:
            by_day[row.day].append(row)

    excluded: Counter[str] = Counter()
    if len(by_day) < WINDOW_DAYS:
        excluded["missing"] = WINDOW_DAYS - len(by_day)
    gaps: list[float] = []
    observed = 0
    age = None
    for day in sorted(by_day):
        score, reason = resolve_day(by_day[day], subject_id=subject_id, day=day)
        if score is None:
            excluded[reason or "missing"] += 1
            continue
        observed += 1
        age = (today - day).days
        if score < 1:
            gaps.append(1 - score)

    # Unit weights make the two counts sufficient. No event timestamps are needed.
    incomplete = len(gaps)
    beta = _PRIOR.beta + incomplete
    alpha = _PRIOR.alpha + (observed - incomplete)
    total_gap = fsum(gaps)
    return DailyEstimate(
        status="observed" if observed else "prior_only",
        observed_days=observed,
        coverage=observed / WINDOW_DAYS,
        last_observation_days_ago=age,
        incomplete_probability=beta / (alpha + beta) if observed else None,
        incomplete_shape=beta,
        complete_shape=alpha,
        exclusions=tuple(sorted(excluded.items())),
        mean_gap=total_gap / observed if observed else None,
        mean_incomplete_gap=total_gap / incomplete if incomplete else None,
    )
