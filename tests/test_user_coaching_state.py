"""Tests for internal User Coaching State v1 schemas and builder."""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
from pathlib import Path
from typing import Any, ContextManager, Protocol
from uuid import uuid4

import pytest
from pydantic import ValidationError
from sqlalchemy import delete, event, func, insert, select
from sqlalchemy.orm import Session

from app.models import NutritionEvent
from app.schemas.account_profile import ConfirmRequest, PreviewRequest, RestrictRequest
from app.schemas.user_coaching_state import (
    AccountPlanningGoal,
    AdherenceSnapshot,
    CoachingGoalAuthoritySnapshotV1,
    NoInterventionReason,
    PlanningUnavailable,
    PromptSafeGoalAuthorityContext,
    RecentBehaviorSnapshot,
    UserCoachingStateV1,
)
from app.security import account_session as auth
from app.services import account_profile as profiles
from app.services import coaching_state_builder as builder_module
from app.services.apple_sign_in import AppleClient, InvalidLogin
from app.services.coaching_state_builder import (
    RECENT_EVENT_SCAN_LIMIT,
    build_account_planning_context,
    build_user_coaching_state,
    to_prompt_safe_context,
)
from core import db
from core.bayes.adherence_model import AdherenceState
from core.bayes.adherence_service import DEFAULT_ANALYZER_KEY
from core.models import AccountProfileGoal, AnalyzerStateModel, User

REPO_ROOT = Path(__file__).resolve().parents[1]


class _Database(Protocol):
    def session_scope(self) -> ContextManager[Session]: ...


class _OpaqueRefStringSubclass(str):
    pass


def _active_goal() -> CoachingGoalAuthoritySnapshotV1:
    return CoachingGoalAuthoritySnapshotV1(
        status="active",
        source="user_confirmed",
        data_status="confirmed",
        goal_ref="goal:91000",
        goal_version_ref="goal-version:1",
    )


def _sqlite_datetime(value: datetime) -> datetime:
    return value.replace(tzinfo=None)


def _reset_subjects(session: Session, *user_ids: int) -> None:
    session.execute(delete(NutritionEvent).where(NutritionEvent.subject_id.in_(user_ids)))
    session.execute(delete(AnalyzerStateModel).where(AnalyzerStateModel.user_id.in_(user_ids)))
    session.execute(delete(User).where(User.id.in_(user_ids)))
    for user_id in user_ids:
        session.add(
            User(
                id=user_id,
                email=f"coaching-state-{user_id}@example.test",
                name=f"Coaching State {user_id}",
            )
        )


def _seed_adherence_state(
    session: Session,
    *,
    user_id: int,
    alpha: float,
    beta: float,
    n: int,
    state_version: int = 1,
) -> dict[str, object]:
    payload = AdherenceState(
        alpha=alpha,
        beta=beta,
        n=n,
        last_event_at="2026-06-01T12:00:00+00:00",
    ).to_payload()
    session.add(
        AnalyzerStateModel(
            user_id=user_id,
            analyzer_key=DEFAULT_ANALYZER_KEY,
            state_schema_version=1,
            state_version=state_version,
            payload=payload,
        )
    )
    return payload


def _event(
    *,
    user_id: int,
    day: date,
    event_type: str,
    created_at: datetime,
    client_event_id: str,
    payload: dict[str, object] | None = None,
) -> NutritionEvent:
    source = "day_close" if event_type == "day_closed" else "meal_log"
    return NutritionEvent(
        subject_id=user_id,
        day=day,
        source=source,
        event_type=event_type,
        client_event_id=client_event_id,
        payload=payload or {},
        created_at=created_at,
    )


def _analyzer_count(session: Session, user_id: int) -> int:
    return int(
        session.scalar(
            select(func.count())
            .select_from(AnalyzerStateModel)
            .where(AnalyzerStateModel.user_id == user_id)
        )
        or 0
    )


def test_builder_metric_helpers_fail_closed_on_malformed_values() -> None:
    with pytest.raises(ValueError, match="finite number"):
        builder_module._finite_float_metric(True, field_name="alpha")
    with pytest.raises(TypeError, match="numeric"):
        builder_module._finite_float_metric(object(), field_name="alpha")
    with pytest.raises(ValueError, match="finite"):
        builder_module._finite_float_metric("nan", field_name="alpha")
    with pytest.raises(ValueError, match=">= 0.0"):
        builder_module._finite_float_metric("-0.01", field_name="alpha", min_value=0.0)
    with pytest.raises(ValueError, match="<= 1.0"):
        builder_module._finite_float_metric("1.01", field_name="confidence", max_value=1.0)

    with pytest.raises(ValueError, match="non-negative integer"):
        builder_module._non_negative_int_metric(True, field_name="n")
    with pytest.raises(TypeError, match="integer"):
        builder_module._non_negative_int_metric(object(), field_name="n")
    with pytest.raises(ValueError, match="non-negative"):
        builder_module._non_negative_int_metric("-1", field_name="n")
    with pytest.raises(ValueError, match="non-negative"):
        builder_module._strict_raw_non_negative_int(-1, field_name="n")
    with pytest.raises(TypeError, match="object"):
        builder_module._validate_raw_adherence_payload(["not", "a", "mapping"])

    assert builder_module._payload_score(("not", "a", "dict")) is None
    assert builder_module._event_created_at("2026-06-05T12:00:00Z") is None


def test_builder_returns_default_state_without_creating_analyzer_row(
    configure_sqlite_database: _Database,
) -> None:
    user_id = 91_001
    with configure_sqlite_database.session_scope() as session:
        _reset_subjects(session, user_id)

    with configure_sqlite_database.session_scope() as session:
        before_count = _analyzer_count(session, user_id)
        state = build_user_coaching_state(user_id=user_id, session=session)
        after_count = _analyzer_count(session, user_id)

    assert before_count == 0
    assert after_count == 0
    assert state.user_id == user_id
    assert state.adherence.alpha == 1.0
    assert state.adherence.beta == 1.0
    assert state.adherence.n == 0
    assert state.adherence.risk_slip == 0.5
    assert state.adherence.confidence == 0.35
    assert state.adherence.needs_more_data is True
    assert state.profile.bmi_value is None
    assert state.profile.goal_profile is None
    assert state.profile.nutrition_profile is None
    assert state.recent_behavior.scanned_event_count == 0
    assert state.goal == CoachingGoalAuthoritySnapshotV1()
    assert state.goal.has_active_authority is False
    assert state.goal.no_intervention_reason == "goal_unavailable"
    assert state.next_recommended_scenario is None
    assert "recent_behavior_unavailable" in state.degrade_reasons

    context = to_prompt_safe_context(state)
    context_json = json.dumps(context.model_dump(mode="json"), sort_keys=True)
    assert "user_id" not in context_json
    assert "analyzer_key" not in context_json
    assert "alpha" not in context_json
    assert "beta" not in context_json
    assert "last_" not in context_json
    assert context.goal.model_dump() == {
        "status": "unavailable",
        "source": "unavailable",
        "data_status": "unavailable",
        "has_active_authority": False,
    }


def test_builder_reads_existing_adherence_state_without_mutating_it(
    configure_sqlite_database: _Database,
) -> None:
    user_id = 91_002
    with configure_sqlite_database.session_scope() as session:
        _reset_subjects(session, user_id)
        expected_payload = _seed_adherence_state(
            session,
            user_id=user_id,
            alpha=8.0,
            beta=2.0,
            n=8,
            state_version=17,
        )

    with configure_sqlite_database.session_scope() as session:
        state = build_user_coaching_state(user_id=user_id, session=session)
        row = session.scalar(
            select(AnalyzerStateModel).where(
                AnalyzerStateModel.user_id == user_id,
                AnalyzerStateModel.analyzer_key == DEFAULT_ANALYZER_KEY,
            )
        )
        assert row is not None
        row_state_version = row.state_version
        row_payload = dict(row.payload)

    assert row_state_version == 17
    assert row_payload == expected_payload
    assert state.adherence.source_status == "loaded"
    assert state.adherence.alpha == 8.0
    assert state.adherence.beta == 2.0
    assert state.adherence.n == 8
    assert state.adherence.risk_slip == pytest.approx(0.2)
    assert state.adherence.confidence == 0.85
    assert state.adherence.needs_more_data is False


def test_builder_rejects_unsupported_analyzer_key_and_degrades_invalid_state(
    configure_sqlite_database: _Database,
) -> None:
    unsupported_user_id = 91_003
    invalid_user_id = 91_004
    with configure_sqlite_database.session_scope() as session:
        _reset_subjects(session, unsupported_user_id, invalid_user_id)
        session.add(
            AnalyzerStateModel(
                user_id=invalid_user_id,
                analyzer_key=DEFAULT_ANALYZER_KEY,
                state_schema_version=1,
                state_version=3,
                payload={"alpha": -1.0, "beta": 2.0, "n": 4},
            )
        )

    with configure_sqlite_database.session_scope() as session:
        with pytest.raises(ValueError, match="unsupported analyzer_key"):
            build_user_coaching_state(
                user_id=unsupported_user_id,
                session=session,
                analyzer_key="v1:client-declared",
            )

        state = build_user_coaching_state(user_id=invalid_user_id, session=session)

    assert state.adherence.source_status == "invalid_degraded"
    assert state.adherence.alpha == 1.0
    assert state.adherence.beta == 1.0
    assert state.adherence.n == 0
    assert "adherence_state_invalid_degraded" in state.degrade_reasons


@pytest.mark.parametrize(
    "payload",
    [
        {"alpha": None, "beta": 2.0, "n": 4},
        {"alpha": 2.0, "beta": None, "n": 4},
        {"alpha": 2.0, "beta": 2.0, "n": None},
        {"alpha": "nan", "beta": 2.0, "n": 4},
        {"alpha": 2.0, "beta": "inf", "n": 4},
        {"alpha": True, "beta": 2.0, "n": 4},
        {"alpha": 2.0, "beta": False, "n": 4},
        {"alpha": 2.0, "beta": 2.0, "n": True},
        {"alpha": 2.0, "beta": 2.0, "n": 1.9},
        {"alpha": True, "beta": 2.0, "n": 1.9},
        pytest.param([("alpha", 2.0), ("beta", 2.0), ("n", 4)], id="list-of-pairs"),
    ],
)
def test_builder_degrades_malformed_analyzer_payloads(
    configure_sqlite_database: _Database,
    payload: dict[str, object] | list[tuple[str, object]],
) -> None:
    user_id = 91_012
    with configure_sqlite_database.session_scope() as session:
        _reset_subjects(session, user_id)
        # Core INSERT bypasses MutableDict coercion to exercise a malformed stored JSON value.
        session.execute(
            insert(AnalyzerStateModel).values(
                user_id=user_id,
                analyzer_key=DEFAULT_ANALYZER_KEY,
                state_schema_version=1,
                state_version=4,
                payload=payload,
            )
        )

    with configure_sqlite_database.session_scope() as session:
        state = build_user_coaching_state(user_id=user_id, session=session)

    assert state.adherence.source_status == "invalid_degraded"
    assert state.adherence.alpha == 1.0
    assert state.adherence.beta == 1.0
    assert state.adherence.n == 0
    assert "adherence_state_invalid_degraded" in state.degrade_reasons


def test_builder_aggregates_bounded_events_without_raw_text_or_cross_user_leakage(
    configure_sqlite_database: _Database,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user_id = 91_005
    other_user_id = 91_006
    fixed_now = datetime(2026, 6, 5, 15, 0, tzinfo=timezone.utc)
    today = fixed_now.date()
    yesterday = today - timedelta(days=1)
    old_day = today - timedelta(days=8)
    monkeypatch.setattr(builder_module, "_now_utc", lambda: fixed_now)

    raw_payload: dict[str, object] = {
        "free_text": "Ada Lovelace needs therapy and diagnosis now",
        "email": "ada@example.com",
        "credential": "synthetic-credential-leak-sentinel",
        "client_event_id": "client-secret-1",
        "medical_claim": "treat diabetes",
    }
    with configure_sqlite_database.session_scope() as session:
        _reset_subjects(session, user_id, other_user_id)
        session.add_all(
            [
                _event(
                    user_id=user_id,
                    day=today,
                    event_type="meal_logged",
                    created_at=fixed_now.replace(hour=10),
                    client_event_id="meal-1",
                    payload=raw_payload,
                ),
                _event(
                    user_id=user_id,
                    day=today,
                    event_type="slip",
                    created_at=fixed_now.replace(hour=11),
                    client_event_id="slip-1",
                    payload={"free_text": "raw slip event text"},
                ),
                _event(
                    user_id=user_id,
                    day=yesterday,
                    event_type="partial",
                    created_at=fixed_now.replace(hour=12),
                    client_event_id="partial-1",
                    payload={"adherence_score": 0.7},
                ),
                _event(
                    user_id=user_id,
                    day=today,
                    event_type="day_closed",
                    created_at=fixed_now.replace(hour=13),
                    client_event_id="day-close-slip",
                    payload={"adherence_score": 0.6},
                ),
                _event(
                    user_id=user_id,
                    day=yesterday,
                    event_type="day_closed",
                    created_at=fixed_now.replace(hour=14),
                    client_event_id="day-close-adherent",
                    payload={"adherence_score": 1.0},
                ),
                _event(
                    user_id=user_id,
                    day=old_day,
                    event_type="slip",
                    created_at=fixed_now - timedelta(days=8),
                    client_event_id="old-slip",
                    payload={"free_text": "old event outside window"},
                ),
                _event(
                    user_id=other_user_id,
                    day=today,
                    event_type="slip",
                    created_at=fixed_now.replace(hour=15),
                    client_event_id="other-user-slip",
                    payload={"free_text": "other user event"},
                ),
            ]
        )

    with configure_sqlite_database.session_scope() as session:
        state = build_user_coaching_state(user_id=user_id, session=session)

    behavior = state.recent_behavior
    assert behavior.scanned_event_count == 5
    assert behavior.meal_logged_count_7d == 1
    assert behavior.slip_count_7d == 1
    assert behavior.partial_count_7d == 1
    assert behavior.day_closed_count_7d == 2
    assert behavior.day_close_slip_count_7d == 1
    assert behavior.slip_like_count_7d == 3
    assert behavior.last_meal_logged_at == _sqlite_datetime(fixed_now.replace(hour=10))
    assert behavior.last_slip_at == _sqlite_datetime(fixed_now.replace(hour=11))
    assert behavior.last_partial_at == _sqlite_datetime(fixed_now.replace(hour=12))
    assert behavior.last_slip_like_at == _sqlite_datetime(fixed_now.replace(hour=13))
    assert behavior.last_day_closed_at == _sqlite_datetime(fixed_now.replace(hour=14))
    assert behavior.last_day_closed_day == yesterday

    context = to_prompt_safe_context(state)
    state_json = json.dumps(state.model_dump(mode="json"), sort_keys=True)
    context_json = json.dumps(context.model_dump(mode="json"), sort_keys=True)
    for forbidden in (
        "Ada Lovelace",
        "ada@example.com",
        "synthetic-credential-leak-sentinel",
        "client-secret-1",
        "raw slip event text",
        "other user event",
        "therapy",
        "diagnosis",
        "treat diabetes",
        "medical_claim",
    ):
        assert forbidden not in state_json
        assert forbidden not in context_json
    assert context.recent_behavior.has_recent_activity is True
    assert context.recent_behavior.has_recent_slip_like is True
    assert context.recent_behavior.slip_like_count_7d == 3


def test_event_scan_is_capped_and_stable(
    configure_sqlite_database: _Database,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user_id = 91_007
    fixed_now = datetime(2026, 6, 5, 15, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(builder_module, "_now_utc", lambda: fixed_now)

    with configure_sqlite_database.session_scope() as session:
        _reset_subjects(session, user_id)
        for index in range(RECENT_EVENT_SCAN_LIMIT + 1):
            session.add(
                _event(
                    user_id=user_id,
                    day=fixed_now.date(),
                    event_type="meal_logged",
                    created_at=fixed_now - timedelta(seconds=index),
                    client_event_id=f"capped-meal-{index}",
                    payload={"free_text": f"raw capped event {index}"},
                )
            )

    with configure_sqlite_database.session_scope() as session:
        state = build_user_coaching_state(user_id=user_id, session=session)

    assert state.recent_behavior.scanned_event_count == RECENT_EVENT_SCAN_LIMIT
    assert state.recent_behavior.meal_logged_count_7d == RECENT_EVENT_SCAN_LIMIT
    assert state.recent_behavior.events_capped is True
    assert state.recent_behavior.last_meal_logged_at == _sqlite_datetime(fixed_now)
    context = to_prompt_safe_context(state)
    assert context.recent_behavior.events_capped is True
    assert "raw capped event" not in json.dumps(context.model_dump(mode="json"))


def test_event_scan_uses_id_desc_tiebreak_for_same_created_at(
    configure_sqlite_database: _Database,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user_id = 91_008
    fixed_now = datetime(2026, 6, 5, 15, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(builder_module, "_now_utc", lambda: fixed_now)

    with configure_sqlite_database.session_scope() as session:
        _reset_subjects(session, user_id)
        old_first_event = _event(
            user_id=user_id,
            day=fixed_now.date(),
            event_type="slip",
            created_at=fixed_now,
            client_event_id="same-time-low-id",
            payload={"free_text": "same timestamp lower id"},
        )
        session.add(old_first_event)
        session.flush()
        excluded_low_id = old_first_event.id
        for index in range(RECENT_EVENT_SCAN_LIMIT):
            session.add(
                _event(
                    user_id=user_id,
                    day=fixed_now.date(),
                    event_type="meal_logged",
                    created_at=fixed_now,
                    client_event_id=f"same-time-high-id-{index}",
                    payload={"free_text": f"same timestamp higher id {index}"},
                )
            )

    with configure_sqlite_database.session_scope() as session:
        state = build_user_coaching_state(user_id=user_id, session=session)
        excluded_event = session.get(NutritionEvent, excluded_low_id)

    assert excluded_event is not None
    assert state.recent_behavior.events_capped is True
    assert state.recent_behavior.scanned_event_count == RECENT_EVENT_SCAN_LIMIT
    assert state.recent_behavior.meal_logged_count_7d == RECENT_EVENT_SCAN_LIMIT
    assert state.recent_behavior.slip_count_7d == 0
    assert state.recent_behavior.slip_like_count_7d == 0


@pytest.mark.parametrize(
    ("risk_slip", "confidence", "expected_risk_bucket", "expected_confidence_bucket"),
    [
        (0.32, 0.79, "low", "low"),
        (0.33, 0.80, "moderate", "high"),
        (0.66, 0.79, "moderate", "low"),
        (0.67, 0.80, "high", "high"),
    ],
)
def test_prompt_safe_context_bucket_boundaries(
    risk_slip: float,
    confidence: float,
    expected_risk_bucket: str,
    expected_confidence_bucket: str,
) -> None:
    state = UserCoachingStateV1(
        user_id=91_009,
        assembled_at=datetime(2026, 6, 5, 15, 0, tzinfo=timezone.utc),
        adherence=AdherenceSnapshot(
            alpha=1.0,
            beta=1.0,
            n=7,
            risk_slip=risk_slip,
            confidence=confidence,
            needs_more_data=False,
        ),
    )

    context = to_prompt_safe_context(state)

    assert context.adherence.risk_bucket == expected_risk_bucket
    assert context.adherence.confidence_bucket == expected_confidence_bucket


def test_builder_rejects_invalid_user_id(configure_sqlite_database: _Database) -> None:
    with configure_sqlite_database.session_scope() as session:
        with pytest.raises(ValueError, match="positive backend-derived subject id"):
            build_user_coaching_state(user_id=0, session=session)


def test_day_closed_missing_or_nonnumeric_score_is_not_slip_like(
    configure_sqlite_database: _Database,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user_id = 91_010
    fixed_now = datetime(2026, 6, 5, 15, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(builder_module, "_now_utc", lambda: fixed_now)

    with configure_sqlite_database.session_scope() as session:
        _reset_subjects(session, user_id)
        session.add_all(
            [
                _event(
                    user_id=user_id,
                    day=fixed_now.date(),
                    event_type="day_closed",
                    created_at=fixed_now.replace(hour=10),
                    client_event_id="day-close-missing-score",
                    payload={},
                ),
                _event(
                    user_id=user_id,
                    day=fixed_now.date(),
                    event_type="day_closed",
                    created_at=fixed_now.replace(hour=11),
                    client_event_id="day-close-nonnumeric-score",
                    payload={"adherence_score": "0.2"},
                ),
            ]
        )

    with configure_sqlite_database.session_scope() as session:
        state = build_user_coaching_state(user_id=user_id, session=session)

    assert state.recent_behavior.day_closed_count_7d == 2
    assert state.recent_behavior.day_close_slip_count_7d == 0
    assert state.recent_behavior.slip_like_count_7d == 0


def test_schema_models_are_frozen_strict_and_recompute_derived_fields() -> None:
    fixed_now = datetime(2026, 6, 5, 15, 0, tzinfo=timezone.utc)
    state = UserCoachingStateV1.model_validate(
        {
            "user_id": 91_011,
            "assembled_at": fixed_now,
            "adherence": AdherenceSnapshot(
                alpha=2.0,
                beta=8.0,
                n=10,
                risk_slip=0.8,
                confidence=0.85,
                needs_more_data=False,
            ),
            "recent_behavior": RecentBehaviorSnapshot(
                slip_like_count_7d=2,
                scanned_event_count=2,
            ),
            "goal": _active_goal(),
            "available_scenarios": ("slip_support", "mascot_insight", "slip_support"),
            "coaching_urgency": 99.0,
            "next_recommended_scenario": "client_injected",
            "degrade_reasons": ("caller_injected",),
        }
    )

    assert state.available_scenarios == ("slip_support", "mascot_insight")
    assert state.coaching_urgency == pytest.approx(0.5)
    assert state.next_recommended_scenario == "slip_support"
    assert "caller_injected" not in state.degrade_reasons

    with pytest.raises(ValidationError):
        AdherenceSnapshot(alpha=0.0)
    with pytest.raises(ValidationError):
        RecentBehaviorSnapshot.model_validate({"extra_field": True})
    with pytest.raises(ValidationError):
        setattr(state, "coaching_urgency", 0.1)


def test_prompt_safe_context_recomputes_model_copy_derived_injection() -> None:
    state = UserCoachingStateV1(
        user_id=91_013,
        assembled_at=datetime(2026, 6, 5, 15, 0, tzinfo=timezone.utc),
        adherence=AdherenceSnapshot(
            alpha=1.0,
            beta=1.0,
            n=0,
            risk_slip=0.5,
            confidence=0.35,
            needs_more_data=True,
        ),
        goal=_active_goal(),
        available_scenarios=("mascot_insight",),
    )
    copied_state = state.model_copy(
        update={
            "coaching_urgency": 0.99,
            "next_recommended_scenario": "identity_loop_mapper",
        }
    )

    context = to_prompt_safe_context(copied_state)

    assert context.coaching_urgency == state.coaching_urgency
    assert context.next_recommended_scenario == "mascot_insight"


@pytest.mark.parametrize(
    ("goal", "expected_active", "expected_reason"),
    [
        (CoachingGoalAuthoritySnapshotV1(), False, "goal_unavailable"),
        (
            CoachingGoalAuthoritySnapshotV1(data_status="invalid_degraded"),
            False,
            "goal_invalid_degraded",
        ),
        (_active_goal(), True, None),
        (
            CoachingGoalAuthoritySnapshotV1(
                status="paused",
                source="user_confirmed",
                data_status="confirmed",
                goal_ref="goal:91000",
                goal_version_ref="goal-version:1",
            ),
            False,
            "goal_paused",
        ),
        (
            CoachingGoalAuthoritySnapshotV1(
                status="withdrawn",
                source="user_confirmed",
                data_status="confirmed",
                goal_ref="goal:91000",
                goal_version_ref="goal-version:1",
            ),
            False,
            "goal_withdrawn",
        ),
        (
            CoachingGoalAuthoritySnapshotV1(
                status="superseded",
                source="user_confirmed",
                data_status="confirmed",
                goal_ref="goal:91000",
                goal_version_ref="goal-version:1",
                supersedes_ref="goal-version:0",
                superseded_by_ref="goal-version:2",
                correction_ref="correction:1",
            ),
            False,
            "goal_superseded",
        ),
    ],
)
def test_goal_authority_lifecycle_is_explicit_and_derived(
    goal: CoachingGoalAuthoritySnapshotV1,
    expected_active: bool,
    expected_reason: NoInterventionReason | None,
) -> None:
    assert goal.snapshot_version == "coaching_goal_authority_v1"
    assert goal.has_active_authority is expected_active
    assert goal.no_intervention_reason == expected_reason


@pytest.mark.parametrize(
    "payload",
    [
        {"status": "unavailable", "source": "user_confirmed"},
        {"status": "unavailable", "data_status": "confirmed"},
        {"status": "unavailable", "goal_ref": "goal:1"},
        {
            "status": "active",
            "source": "user_confirmed",
            "data_status": "confirmed",
        },
        {
            "status": "active",
            "source": "user_confirmed",
            "data_status": "confirmed",
            "goal_ref": "goal:1",
        },
        {
            "status": "active",
            "source": "user_confirmed",
            "data_status": "confirmed",
            "goal_version_ref": "version:1",
        },
        {
            "status": "active",
            "source": "unavailable",
            "data_status": "confirmed",
            "goal_ref": "goal:1",
            "goal_version_ref": "version:1",
        },
        {
            "status": "active",
            "source": "user_confirmed",
            "data_status": "unavailable",
            "goal_ref": "goal:1",
            "goal_version_ref": "version:1",
        },
        {
            "status": "active",
            "source": "user_confirmed",
            "data_status": "confirmed",
            "goal_ref": "goal:1",
            "goal_version_ref": "version:1",
            "superseded_by_ref": "version:2",
        },
        {
            "status": "paused",
            "source": "user_confirmed",
            "data_status": "confirmed",
            "goal_ref": "goal:1",
            "goal_version_ref": "version:1",
            "superseded_by_ref": "version:2",
        },
        {
            "status": "withdrawn",
            "source": "user_confirmed",
            "data_status": "confirmed",
            "goal_ref": "goal:1",
            "goal_version_ref": "version:1",
            "superseded_by_ref": "version:2",
        },
        {
            "status": "superseded",
            "source": "user_confirmed",
            "data_status": "confirmed",
            "goal_ref": "goal:1",
            "goal_version_ref": "version:1",
        },
        {
            "status": "superseded",
            "source": "user_confirmed",
            "data_status": "confirmed",
            "goal_ref": "goal:1",
            "goal_version_ref": "version:1",
            "supersedes_ref": "version:1",
            "superseded_by_ref": "version:2",
        },
        {
            "status": "superseded",
            "source": "user_confirmed",
            "data_status": "confirmed",
            "goal_ref": "goal:1",
            "goal_version_ref": "version:1",
            "superseded_by_ref": "version:1",
        },
        {
            "status": "superseded",
            "source": "user_confirmed",
            "data_status": "confirmed",
            "goal_ref": "goal:1",
            "goal_version_ref": "version:1",
            "supersedes_ref": "version:2",
            "superseded_by_ref": "version:2",
        },
    ],
)
def test_goal_authority_rejects_invalid_lifecycle_combinations(
    payload: dict[str, object],
) -> None:
    with pytest.raises(ValidationError):
        CoachingGoalAuthoritySnapshotV1.model_validate(payload)


@pytest.mark.parametrize(
    "ref_name",
    [
        "goal_ref",
        "goal_version_ref",
        "supersedes_ref",
        "superseded_by_ref",
        "correction_ref",
    ],
)
def test_unavailable_goal_rejects_every_ref_slot(ref_name: str) -> None:
    with pytest.raises(ValidationError, match="must not include refs"):
        CoachingGoalAuthoritySnapshotV1.model_validate({ref_name: "opaque:ref"})


@pytest.mark.parametrize("ref", ["a", "A" + "x" * 127, "goal.v1:part-2_ref"])
def test_goal_authority_accepts_opaque_ref_shape_boundaries(ref: str) -> None:
    goal = CoachingGoalAuthoritySnapshotV1(
        status="active",
        source="user_confirmed",
        data_status="confirmed",
        goal_ref=ref,
        goal_version_ref="version:1",
        correction_ref="version:1",
    )

    assert goal.goal_ref == ref
    assert goal.correction_ref == goal.goal_version_ref


@pytest.mark.parametrize(
    "ref",
    [
        "",
        "x" * 129,
        " leading",
        "trailing ",
        "internal prose",
        "goal/1",
        "göal",
        "goal\n1",
        "goal\n",
        "goal\t1",
        "goal\x00",
        b"goal:1",
        bytearray(b"goal:1"),
        _OpaqueRefStringSubclass("goal:1"),
        123,
        True,
    ],
)
def test_goal_authority_rejects_nonopaque_refs(ref: object) -> None:
    with pytest.raises(ValidationError):
        CoachingGoalAuthoritySnapshotV1.model_validate(
            {
                "status": "active",
                "source": "user_confirmed",
                "data_status": "confirmed",
                "goal_ref": ref,
                "goal_version_ref": "version:1",
            }
        )


def test_goal_authority_is_frozen_extra_forbid_and_derived_only() -> None:
    goal = _active_goal()

    assert set(CoachingGoalAuthoritySnapshotV1.model_fields) == {
        "snapshot_version",
        "status",
        "source",
        "data_status",
        "goal_ref",
        "goal_version_ref",
        "supersedes_ref",
        "superseded_by_ref",
        "correction_ref",
    }
    with pytest.raises(ValidationError):
        CoachingGoalAuthoritySnapshotV1.model_validate(
            {**goal.model_dump(), "has_active_authority": False}
        )
    with pytest.raises(ValidationError):
        CoachingGoalAuthoritySnapshotV1.model_validate({**goal.model_dump(), "extra": True})
    with pytest.raises(ValidationError):
        setattr(goal, "status", "paused")


def test_goal_authority_unknown_status_reason_fails_closed() -> None:
    forged = CoachingGoalAuthoritySnapshotV1().model_copy(update={"status": "archived"})

    with pytest.raises(ValueError, match="no valid no_intervention mapping"):
        _ = forged.no_intervention_reason


@pytest.mark.parametrize(
    "invalid_ref",
    [
        "raw goal prose",
        [],
        123,
        "göal",
        "x" * 129,
        _OpaqueRefStringSubclass("goal:1"),
    ],
)
def test_goal_authority_model_copy_invalid_refs_cannot_activate_authority(
    invalid_ref: object,
) -> None:
    forged = _active_goal().model_copy(
        update={
            "goal_ref": invalid_ref,
            "goal_version_ref": invalid_ref,
        }
    )

    assert forged.has_active_authority is False
    with pytest.raises(ValueError, match="no valid no_intervention mapping"):
        _ = forged.no_intervention_reason


@pytest.mark.parametrize(
    "invalid_update",
    [
        {"superseded_by_ref": "goal-version:2"},
        {"supersedes_ref": "goal-version:1"},
        {"correction_ref": "raw goal prose"},
        {"snapshot_version": "coaching_goal_authority_v2"},
    ],
)
def test_goal_authority_model_copy_invalid_lifecycle_cannot_activate_authority(
    invalid_update: dict[str, object],
) -> None:
    forged = _active_goal().model_copy(update=invalid_update)

    assert forged.has_active_authority is False
    with pytest.raises(ValueError, match="no valid no_intervention mapping"):
        _ = forged.no_intervention_reason


def test_goal_authority_controls_scenario_without_changing_observed_urgency() -> None:
    base = {
        "user_id": 91_014,
        "assembled_at": datetime(2026, 6, 5, 15, 0, tzinfo=timezone.utc),
        "adherence": AdherenceSnapshot(
            alpha=2.0,
            beta=8.0,
            n=10,
            risk_slip=0.8,
            confidence=0.85,
            needs_more_data=False,
        ),
        "recent_behavior": RecentBehaviorSnapshot(
            slip_like_count_7d=2,
            scanned_event_count=2,
        ),
        "available_scenarios": ("slip_support", "mascot_insight"),
    }
    goals = (
        _active_goal(),
        CoachingGoalAuthoritySnapshotV1(
            status="paused",
            source="user_confirmed",
            data_status="confirmed",
            goal_ref="goal:91000",
            goal_version_ref="goal-version:1",
        ),
        CoachingGoalAuthoritySnapshotV1(
            status="withdrawn",
            source="user_confirmed",
            data_status="confirmed",
            goal_ref="goal:91000",
            goal_version_ref="goal-version:1",
        ),
        CoachingGoalAuthoritySnapshotV1(
            status="superseded",
            source="user_confirmed",
            data_status="confirmed",
            goal_ref="goal:91000",
            goal_version_ref="goal-version:1",
            superseded_by_ref="goal-version:2",
        ),
        CoachingGoalAuthoritySnapshotV1(),
    )
    states = tuple(UserCoachingStateV1.model_validate({**base, "goal": goal}) for goal in goals)

    assert states[0].next_recommended_scenario == "slip_support"
    assert all(state.next_recommended_scenario is None for state in states[1:])
    assert {state.coaching_urgency for state in states} == {states[0].coaching_urgency}
    assert all(state.degrade_reasons == states[0].degrade_reasons for state in states)


def test_prompt_safe_goal_projection_is_exact_private_and_recomputed() -> None:
    state = UserCoachingStateV1(
        user_id=91_015,
        assembled_at=datetime(2026, 6, 5, 15, 0, tzinfo=timezone.utc),
        goal=CoachingGoalAuthoritySnapshotV1(
            status="active",
            source="user_confirmed",
            data_status="confirmed",
            goal_ref="private-goal-ref",
            goal_version_ref="private-version-ref",
            supersedes_ref="private-predecessor-ref",
            correction_ref="private-correction-ref",
        ),
    )

    context = to_prompt_safe_context(state)
    assert context.goal.model_dump() == {
        "status": "active",
        "source": "user_confirmed",
        "data_status": "confirmed",
        "has_active_authority": True,
    }
    context_json = json.dumps(context.model_dump(mode="json"), sort_keys=True)
    for forbidden in (
        "private-goal-ref",
        "private-version-ref",
        "private-predecessor-ref",
        "private-correction-ref",
        "goal_ref",
        "goal_version_ref",
        "supersedes_ref",
        "superseded_by_ref",
        "correction_ref",
        "user_id",
        "assembled_at",
        "last_",
    ):
        assert forbidden not in context_json

    forged = PromptSafeGoalAuthorityContext(
        status="active",
        source="user_confirmed",
        data_status="confirmed",
        has_active_authority=False,
    )
    assert forged.has_active_authority is True
    with pytest.raises(ValidationError):
        PromptSafeGoalAuthorityContext.model_validate(
            {
                "status": "active",
                "source": "user_confirmed",
                "data_status": "confirmed",
                "extra": True,
            }
        )
    with pytest.raises(ValidationError):
        setattr(forged, "status", "paused")


def test_service_only_files_do_not_wire_public_runtime_or_write_paths() -> None:
    target_text = "\n".join(
        [
            (REPO_ROOT / "app/schemas/user_coaching_state.py").read_text(encoding="utf-8"),
            (REPO_ROOT / "app/services/coaching_state_builder.py").read_text(encoding="utf-8"),
            (REPO_ROOT / "app/services/coaching_transition_planner.py").read_text(encoding="utf-8"),
            (REPO_ROOT / "app/services/coaching_markov_orchestration_adapter.py").read_text(
                encoding="utf-8"
            ),
        ]
    )

    for forbidden in (
        "APIRouter",
        "FastAPI",
        "legacy_app",
        "fitchef_runtime",
        "WeeklyPlan",
        "safe_goal",
        "backend_policy",
        "goal_kind",
        "semantic_cache",
        "Redis",
        "record_event(",
        "upsert_state(",
        "update_if_version_matches(",
        "session.add(",
        "session.commit(",
        "session.flush(",
    ):
        assert forbidden not in target_text


_PLANNING_GOAL = {"code": "meal_planning", "starts_on": "2020-01-01", "ends_before": "2099-01-01"}
_PLANNING_PROFILE = {
    "sex": "female",
    "age": 39,
    "age_observed_on": "2020-01-01",
    "height_cm": 166.5,
    "weight_kg": 81.9,
    "units": "metric",
    "activity": "moderate",
    "goal": "maintain",
}


def _session_for(subject: str) -> str:
    client = AppleClient("test-team", "native.test", uuid4().hex)
    attempt = auth.consume(client, auth.start(client).state)
    return auth.issue(sha256(subject.encode()).hexdigest(), attempt).access_token


@pytest.fixture
def planning_owner(monkeypatch: pytest.MonkeyPatch, isolated_sqlite_database: Path) -> str:
    monkeypatch.setenv("FEATURE_ACCOUNT_APPLE_SIGN_IN", "true")
    monkeypatch.setenv("ACCOUNT_LEGACY_WORKERS_DRAINED", "true")
    monkeypatch.setenv("FEATURE_ACCOUNT_PROFILE", "true")
    return _session_for("planning-owner")


def _review(token: str, revision: int, **changes: object) -> ConfirmRequest:
    request = PreviewRequest.model_validate({"base_revision": revision, **changes})
    proposal = profiles.preview(token, request)
    return ConfirmRequest(preview_ref=proposal.preview_ref, operation_id=uuid4().hex)


def _grant_goal(token: str) -> ConfirmRequest:
    request = _review(
        token, 0, profile=_PLANNING_PROFILE, new_goal=_PLANNING_GOAL, grant="planning_prompts"
    )
    profiles.confirm(token, request)
    return request


def test_account_planning_reads_only_current_owner_and_never_joins_history(
    planning_owner: str,
) -> None:
    token = planning_owner
    other_session = _session_for("planning-owner")
    other_account = _session_for("another-owner")
    principal = auth.authenticated(token)
    proposal = _review(token, 0, profile=_PLANNING_PROFILE)
    assert build_account_planning_context(token=other_session) == PlanningUnavailable(
        reason="no_goal"
    )
    profiles.confirm(token, proposal)
    assert build_account_planning_context(token=token) == PlanningUnavailable(reason="no_goal")
    profiles.confirm(token, _review(token, 1, new_goal=_PLANNING_GOAL))
    denied = build_account_planning_context(token=other_session)
    assert denied.model_dump() == {"reason": "no_permission"}
    accepted = profiles.confirm(token, _review(token, 2, grant="planning_prompts"))
    assert accepted.current.coaching and accepted.current.coaching.permission
    statements: list[str] = []

    def observe(
        conn: Any, cursor: Any, statement: str, parameters: Any, context: Any, executemany: bool
    ) -> None:
        statements.append(statement.lower())

    with db.get_session_factory()() as session:
        bind = session.get_bind()
        event.listen(bind, "before_cursor_execute", observe)
        try:
            context = build_account_planning_context(token=other_session)
        finally:
            event.remove(bind, "before_cursor_execute", observe)
        legacy = build_user_coaching_state(user_id=principal.user_id, session=session)
        assert not legacy.goal.has_active_authority
    sql = " ".join(statements)
    assert "account_profile_goals" in sql
    for table in (NutritionEvent.__tablename__, AnalyzerStateModel.__tablename__):
        assert table not in sql
    assert isinstance(context, AccountPlanningGoal)
    assert context.revision == 3
    assert context.goal.has_active_authority
    assert context.goal.goal_version_ref == accepted.current.coaching.version_ref
    assert context.permission_ref == accepted.current.coaching.permission.permission_ref
    assert context.notice_version == profiles.NOTICE_VERSION
    assert context.purpose == "planning_prompts"
    assert context.code == "meal_planning"
    assert context.starts_on == date(2020, 1, 1) and context.ends_before == date(2099, 1, 1)
    payload = context.model_dump_json()
    for private in (principal.account_ref, token, other_session, "height_cm", "weight_kg", "age"):
        assert private not in payload
    assert build_account_planning_context(token=other_account) == PlanningUnavailable(
        reason="no_goal"
    )
    _grant_goal(other_account)
    other = build_account_planning_context(token=other_account)
    assert isinstance(other, AccountPlanningGoal)
    assert other.goal.goal_ref != context.goal.goal_ref
    assert other.permission_ref != context.permission_ref
    auth.logout(token)
    with pytest.raises(InvalidLogin):
        build_account_planning_context(token=token)
    assert build_account_planning_context(token=other_session) == context


def test_account_planning_rechecks_permission_revision_and_replacement(
    planning_owner: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    token = planning_owner
    receipt = _grant_goal(token)
    initial = build_account_planning_context(token=token)
    assert isinstance(initial, AccountPlanningGoal)
    with monkeypatch.context() as changed:
        changed.setattr(profiles, "NOTICE_VERSION", "planning-v2")
        assert build_account_planning_context(token=token).model_dump() == {
            "reason": "no_permission"
        }
    with monkeypatch.context() as disabled:
        disabled.setenv("FEATURE_ACCOUNT_PROFILE", "false")
        assert build_account_planning_context(token=token).model_dump() == {"reason": "disabled"}
    assert initial.goal.goal_version_ref
    profiles.restrict(
        token,
        RestrictRequest(
            base_revision=1,
            action="revoke_permission",
            goal_version_ref=initial.goal.goal_version_ref,
            permission_ref=initial.permission_ref,
        ),
    )
    assert profiles.confirm(token, receipt).current.revision == 2
    assert build_account_planning_context(token=token).model_dump() == {"reason": "no_permission"}
    profiles.confirm(token, _review(token, 2, grant="planning_prompts"))
    profiles.confirm(token, _review(token, 3, new_goal=_PLANNING_GOAL))
    assert build_account_planning_context(token=token).model_dump() == {"reason": "no_permission"}
    profiles.confirm(token, _review(token, 4, grant="planning_prompts"))
    current = build_account_planning_context(token=token)
    assert isinstance(current, AccountPlanningGoal)
    assert current.goal.goal_ref == initial.goal.goal_ref
    assert current.goal.goal_version_ref != initial.goal.goal_version_ref
    assert current.permission_ref != initial.permission_ref
    profiles.confirm(token, _review(token, 5, profile={"goal": "loss"}))
    assert build_account_planning_context(token=token).model_dump() == {"reason": "paused"}
    profiles.confirm(token, _review(token, 6, resume=True))
    resumed = build_account_planning_context(token=token)
    assert isinstance(resumed, AccountPlanningGoal)
    assert resumed.revision == 7
    assert resumed.goal.goal_version_ref
    profiles.restrict(
        token,
        RestrictRequest(
            base_revision=7, action="withdraw", goal_version_ref=resumed.goal.goal_version_ref
        ),
    )
    assert build_account_planning_context(token=token).model_dump() == {"reason": "withdrawn"}


def test_account_planning_uses_utc_days_and_denies_inconsistent_storage(
    planning_owner: str,
) -> None:
    token = planning_owner
    _grant_goal(token)
    today = datetime.now(timezone.utc).date()
    factory = db.get_session_factory()
    with factory.begin() as session:
        row = session.scalars(select(AccountProfileGoal)).one()
        row.starts_on = today
    active = build_account_planning_context(token=token)
    assert isinstance(active, AccountPlanningGoal)
    with pytest.raises(ValidationError):
        AccountPlanningGoal.model_validate(
            {**active.model_dump(), "goal": CoachingGoalAuthoritySnapshotV1()}
        )
    with factory.begin() as session:
        row = session.scalars(select(AccountProfileGoal)).one()
        row.starts_on = today - timedelta(days=1)
        row.ends_before = today
    assert build_account_planning_context(token=token).model_dump() == {"reason": "outside_period"}
    with factory.begin() as session:
        row = session.scalars(select(AccountProfileGoal)).one()
        row.ends_before = today + timedelta(days=10)
        row.granted_at = None
    with pytest.raises(auth.AccountUnavailable):
        build_account_planning_context(token=token)
    with factory.begin() as session:
        row = session.scalars(select(AccountProfileGoal)).one()
        row.granted_at = row.confirmed_at
        row.goal_ref = "malformed goal"
    with pytest.raises(auth.AccountUnavailable):
        build_account_planning_context(token=token)


def test_daily_projection_reads_completed_dates_and_recomputes_without_prompt_changes(
    configure_sqlite_database: _Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = datetime(2026, 3, 15, 8, tzinfo=timezone.utc)
    monkeypatch.setattr(builder_module, "_now_utc", lambda: now)
    uid = 92_041

    def closing(owner: int, age: int, label: str) -> NutritionEvent:
        at = now - timedelta(days=age)
        return _event(
            user_id=owner,
            day=at.date(),
            event_type="day_closed",
            created_at=at,
            client_event_id=label,
            payload={"applied": True, "adherence_score": 1.0},
        )

    with configure_sqlite_database.session_scope() as session:
        _reset_subjects(session, uid, uid + 1)
        session.add_all(
            [closing(uid + 1, 2, "other"), closing(uid, 0, "today"), closing(uid, 8, "old")]
        )
        for index in range(RECENT_EVENT_SCAN_LIMIT + 1):
            session.add(
                _event(
                    user_id=uid,
                    day=now.date(),
                    event_type="meal_logged",
                    created_at=now,
                    client_event_id=f"meal-{index}",
                )
            )

    with configure_sqlite_database.session_scope() as session:
        original = build_user_coaching_state(uid, session)
        assert original.daily_adherence is not None
        assert original.daily_adherence.observed_days == 0
        prior = closing(uid, 7, "prior")
        session.add(prior)
        session.flush()
        state = build_user_coaching_state(uid, session)
        assert state.daily_adherence is not None
        assert state.daily_adherence.incomplete_probability == pytest.approx(1 / 3)
        assert state.daily_adherence.mean_gap == 0.0
        assert state.daily_adherence.mean_incomplete_gap is None
        assert state.recent_behavior.events_capped
        assert state.next_recommended_scenario is None
        assert to_prompt_safe_context(state) == to_prompt_safe_context(original)
        prior.payload = {"applied": True, "adherence_score": 0.7}
        session.flush()
        corrected = build_user_coaching_state(uid, session)
        assert corrected.daily_adherence is not None
        assert corrected.daily_adherence.incomplete_probability == pytest.approx(2 / 3)
        assert corrected.daily_adherence.mean_gap == pytest.approx(0.3)
        assert corrected.daily_adherence.mean_incomplete_gap == pytest.approx(0.3)
        session.delete(prior)
        session.flush()
        assert build_user_coaching_state(uid, session).daily_adherence == original.daily_adherence
        assert _analyzer_count(session, uid) == 0

        monkeypatch.setattr(builder_module, "RECENT_EVENT_SCAN_LIMIT", 1)
        session.add_all([closing(uid, 1, "one"), closing(uid, 2, "two")])
        session.flush()
        capped = build_user_coaching_state(uid, session).daily_adherence
        assert capped is not None and capped.status == "truncated"
        assert capped.coverage is capped.incomplete_probability is None
        assert capped.mean_gap is capped.mean_incomplete_gap is None


@pytest.mark.parametrize("populated", [False, True], ids=["empty", "loaded"])
def test_coaching_state_reads_one_validated_snapshot_in_two_queries(
    configure_sqlite_database: _Database, populated: bool
) -> None:
    uid = 92_044
    with configure_sqlite_database.session_scope() as session:
        _reset_subjects(session, uid)
        if populated:
            _seed_adherence_state(session, user_id=uid, alpha=8.0, beta=2.0, n=8)
            at = datetime.now(timezone.utc) - timedelta(days=1)
            session.add(
                _event(
                    user_id=uid,
                    day=at.date(),
                    event_type="day_closed",
                    created_at=at,
                    client_event_id="report",
                    payload={"applied": True, "adherence_score": 1.0},
                )
            )

    statements: list[str] = []

    def capture(connection: object, cursor: object, statement: str, *args: object) -> None:
        statements.append(statement)

    with configure_sqlite_database.session_scope() as session:
        connection = session.connection()
        event.listen(connection, "before_cursor_execute", capture)
        try:
            state = build_user_coaching_state(uid, session)
        finally:
            event.remove(connection, "before_cursor_execute", capture)

    assert len(statements) == 2
    assert "FROM analyzer_state" in statements[0] and "FROM nutrition_events" in statements[0]
    assert state.daily_adherence is not None
    assert state.daily_adherence.observed_days == int(populated)
    assert sum("FROM analyzer_state" in sql for sql in statements) == 1
    assert sum("FROM nutrition_events" in sql for sql in statements) == 2
    assert state.adherence.risk_slip == pytest.approx(0.2 if populated else 0.5)
    assert state.adherence.confidence == (0.85 if populated else 0.35)


def test_same_daily_frequency_retains_distinct_gap_sizes_without_changing_actions(
    configure_sqlite_database: _Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = datetime(2026, 4, 1, 8, tzinfo=timezone.utc)
    monkeypatch.setattr(builder_module, "_now_utc", lambda: now)
    with configure_sqlite_database.session_scope() as session:
        _reset_subjects(session, 92_051, 92_052)
        for uid, score in [(92_051, 0.99), (92_052, 0.2)]:
            for age in range(1, 8):
                at = now - timedelta(days=age)
                session.add(
                    _event(
                        user_id=uid,
                        day=at.date(),
                        event_type="day_closed",
                        created_at=at,
                        client_event_id=f"close-{age}",
                        payload={"applied": True, "adherence_score": score},
                    )
                )
    with configure_sqlite_database.session_scope() as session:
        small = build_user_coaching_state(92_051, session)
        large = build_user_coaching_state(92_052, session)
    for state, gap in [(small, 0.01), (large, 0.8)]:
        estimate = state.daily_adherence
        assert estimate is not None and estimate.observed_days == 7
        assert estimate.incomplete_probability == pytest.approx(8 / 9)
        assert estimate.mean_gap == pytest.approx(gap)
        assert estimate.mean_incomplete_gap == pytest.approx(gap)
        assert state.next_recommended_scenario is None
    assert small.coaching_urgency == large.coaching_urgency
    assert to_prompt_safe_context(small) == to_prompt_safe_context(large)
