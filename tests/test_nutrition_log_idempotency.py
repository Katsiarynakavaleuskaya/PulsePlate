"""Integration tests for nutrition log idempotency and applied tracking."""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
from pathlib import Path
from threading import Barrier
from typing import Generator, cast
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, event, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.middleware.api_tiers import CurrentUser, derive_subject_id_from_api_key
from app.models import JSONEncodedDict, NutritionEvent
from app.routers import nutrition_log
from app.schemas.nutrition_log import DayCloseRequest, MealLogRequest
from core.bayes.adherence_service import AdherenceResult
from core.db import get_session, load_canonical_orm_metadata, session_scope
from core.models import AnalyzerStateModel, User


@pytest.fixture(autouse=True)
def _allow_anonymous_api_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    """Enable anonymous API keys for all tests in this module.

    This fixture runs before test_client is created, ensuring ALLOW_ANONYMOUS_API_KEYS
    is set during app initialization and middleware configuration.
    """
    monkeypatch.setenv("ALLOW_ANONYMOUS_API_KEYS", "true")


def _headers(api_key: str) -> dict[str, str]:
    return {"X-API-Key": api_key}


class _BrokenSession:
    def add(self, _obj: object) -> None:
        return None

    def commit(self) -> None:
        raise IntegrityError("boom", params=None, orig=Exception("boom"))

    def rollback(self) -> None:
        return None

    def close(self) -> None:
        return None


def _broken_session_dependency() -> Generator[_BrokenSession, None, None]:
    session = _BrokenSession()
    try:
        yield session
    finally:
        session.close()


class _Diag:
    constraint_name = nutrition_log.IDEMP_CONSTRAINT


class _IdempotentOrig(Exception):
    diag = _Diag()


class _IdempotentSession:
    def add(self, _obj: object) -> None:
        return None

    def commit(self) -> None:
        raise IntegrityError("boom", params=None, orig=_IdempotentOrig())

    def rollback(self) -> None:
        return None

    def close(self) -> None:
        return None


def _idempotent_session_dependency() -> Generator[_IdempotentSession, None, None]:
    session = _IdempotentSession()
    try:
        yield session
    finally:
        session.close()


class _ServiceStub:
    def get(self, user_id: int) -> AdherenceResult:
        return AdherenceResult(
            user_id=user_id,
            analyzer_key="v1:adherence",
            alpha=1.0,
            beta=1.0,
            n=0,
            risk_slip=0.5,
            confidence=0.35,
            needs_more_data=True,
        )


def test_meal_log_idempotent_retry(test_client: TestClient) -> None:
    api_key = "test_key_meal_idem_retry"
    client_event_id = "meal-idem-retry-1"
    payload = {"log_type": "meal_logged", "client_event_id": client_event_id}

    resp_first = test_client.post(
        "/api/v1/pro/nutrition/meal-log", json=payload, headers=_headers(api_key)
    )
    assert resp_first.status_code == 200

    resp_second = test_client.post(
        "/api/v1/pro/nutrition/meal-log", json=payload, headers=_headers(api_key)
    )
    assert resp_second.status_code == 200
    assert resp_second.json()["n"] == resp_first.json()["n"]

    subject_id = derive_subject_id_from_api_key(api_key)
    with session_scope() as session:
        events = session.scalars(
            select(NutritionEvent).where(
                NutritionEvent.subject_id == subject_id,
                NutritionEvent.source == "meal_log",
                NutritionEvent.client_event_id == client_event_id,
            )
        ).all()
        payload_data = events[0].payload if events else {}

    assert len(events) == 1
    assert payload_data is not None
    assert payload_data.get("applied") is True
    assert payload_data.get("log_type") == "meal_logged"


def test_meal_log_replay_applies_pending_event(test_client: TestClient) -> None:
    api_key = "test_key_meal_pending"
    subject_id = derive_subject_id_from_api_key(api_key)
    day = datetime.now(timezone.utc).date()
    client_event_id = "meal-idem-pending-1"

    with session_scope() as session:
        session.add(
            NutritionEvent(
                subject_id=subject_id,
                day=day,
                source="meal_log",
                event_type="meal_logged",
                client_event_id=client_event_id,
                payload={
                    "log_type": "meal_logged",
                    "adherence_score": None,
                    "applied": False,
                },
            )
        )
    # session_scope() commits on exit

    payload = {"log_type": "meal_logged", "client_event_id": client_event_id}
    resp = test_client.post(
        "/api/v1/pro/nutrition/meal-log", json=payload, headers=_headers(api_key)
    )
    assert resp.status_code == 200
    assert resp.json()["n"] >= 1

    with session_scope() as session:
        event = session.scalar(
            select(NutritionEvent).where(
                NutritionEvent.subject_id == subject_id,
                NutritionEvent.source == "meal_log",
                NutritionEvent.client_event_id == client_event_id,
            )
        )
        payload_data = event.payload if event is not None else {}

    assert event is not None
    assert payload_data is not None
    assert payload_data.get("applied") is True
    assert payload_data.get("log_type") == "meal_logged"


def test_meal_log_integrity_error_propagates(test_client: TestClient) -> None:
    api_key = "test_key_meal_integrity"

    app_instance = cast(FastAPI, test_client.app)
    app_instance.dependency_overrides[get_session] = _broken_session_dependency
    app_instance.dependency_overrides[nutrition_log.get_adherence_service] = lambda: object()
    try:
        with pytest.raises(IntegrityError):
            test_client.post(
                "/api/v1/pro/nutrition/meal-log",
                json={"log_type": "meal_logged"},
                headers=_headers(api_key),
            )
    finally:
        app_instance.dependency_overrides.pop(get_session, None)
        app_instance.dependency_overrides.pop(nutrition_log.get_adherence_service, None)


def test_meal_log_idempotent_missing_event_returns_state(
    test_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    api_key = "test_key_meal_missing"
    client_event_id = "meal-idem-missing-1"

    app_instance = cast(FastAPI, test_client.app)
    app_instance.dependency_overrides[get_session] = _idempotent_session_dependency
    app_instance.dependency_overrides[nutrition_log.get_adherence_service] = _ServiceStub
    monkeypatch.setattr(nutrition_log, "_fetch_existing_event", lambda *args, **kwargs: None)
    try:
        resp = test_client.post(
            "/api/v1/pro/nutrition/meal-log",
            json={"log_type": "meal_logged", "client_event_id": client_event_id},
            headers=_headers(api_key),
        )
        assert resp.status_code == 200
        assert resp.json()["user_id"] == derive_subject_id_from_api_key(api_key)
    finally:
        app_instance.dependency_overrides.pop(get_session, None)
        app_instance.dependency_overrides.pop(nutrition_log.get_adherence_service, None)


def test_day_close_idempotent(test_client: TestClient) -> None:
    api_key = "test_key_day_close"
    day = date(2025, 12, 20)
    payload = {"day": day.isoformat(), "adherence_score": 1.0}

    resp_first = test_client.post(
        "/api/v1/pro/nutrition/day-close", json=payload, headers=_headers(api_key)
    )
    assert resp_first.status_code == 200

    resp_second = test_client.post(
        "/api/v1/pro/nutrition/day-close", json=payload, headers=_headers(api_key)
    )
    assert resp_second.status_code == 200
    assert resp_second.json()["n"] == resp_first.json()["n"]

    subject_id = derive_subject_id_from_api_key(api_key)
    with session_scope() as session:
        events = session.scalars(
            select(NutritionEvent).where(
                NutritionEvent.subject_id == subject_id,
                NutritionEvent.day == day,
                NutritionEvent.source == "day_close",
            )
        ).all()
        payload_data = events[0].payload if events else {}

    assert len(events) == 1
    assert payload_data is not None
    assert payload_data.get("applied") is True


def test_day_close_integrity_error_propagates(test_client: TestClient) -> None:
    api_key = "test_key_day_close_integrity"
    day = date(2025, 12, 21)

    app_instance = cast(FastAPI, test_client.app)
    app_instance.dependency_overrides[get_session] = _broken_session_dependency
    app_instance.dependency_overrides[nutrition_log.get_adherence_service] = _ServiceStub
    try:
        with pytest.raises(IntegrityError):
            test_client.post(
                "/api/v1/pro/nutrition/day-close",
                json={"day": day.isoformat(), "adherence_score": 0.9},
                headers=_headers(api_key),
            )
    finally:
        app_instance.dependency_overrides.pop(get_session, None)
        app_instance.dependency_overrides.pop(nutrition_log.get_adherence_service, None)


def test_day_close_idempotent_missing_event_returns_state(
    test_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    api_key = "test_key_day_close_missing"
    day = date(2025, 12, 22)

    app_instance = cast(FastAPI, test_client.app)
    app_instance.dependency_overrides[get_session] = _idempotent_session_dependency
    app_instance.dependency_overrides[nutrition_log.get_adherence_service] = _ServiceStub
    monkeypatch.setattr(nutrition_log, "_fetch_existing_event", lambda *args, **kwargs: None)
    try:
        resp = test_client.post(
            "/api/v1/pro/nutrition/day-close",
            json={"day": day.isoformat(), "adherence_score": 1.0},
            headers=_headers(api_key),
        )
        assert resp.status_code == 200
        assert resp.json()["user_id"] == derive_subject_id_from_api_key(api_key)
    finally:
        app_instance.dependency_overrides.pop(get_session, None)
        app_instance.dependency_overrides.pop(nutrition_log.get_adherence_service, None)


def test_idempotency_violation_checks() -> None:
    diag_error = IntegrityError("boom", params=None, orig=_IdempotentOrig())
    assert nutrition_log._is_idempotency_violation(diag_error) is True

    msg_error = IntegrityError("boom", params=None, orig=Exception(nutrition_log.IDEMP_CONSTRAINT))
    assert nutrition_log._is_idempotency_violation(msg_error) is True


def test_mark_event_applied_is_noop_when_already_applied() -> None:
    event = NutritionEvent(
        subject_id=1,
        day=date(2025, 12, 23),
        source="meal_log",
        event_type="meal_logged",
        client_event_id="already-applied",
        payload={"applied": True},
    )
    session = Mock(spec=Session)
    nutrition_log._mark_event_applied(session, event)
    session.flush.assert_not_called()
    session.commit.assert_not_called()


def test_json_encoded_dict_handles_none() -> None:
    codec = JSONEncodedDict()
    assert codec.process_bind_param(None, None) is None
    assert codec.process_result_value(None, None) is None


def test_meal_log_slip_type(test_client: TestClient) -> None:
    """Cover slip log_type branch (lines 104-105)."""
    api_key = "test_key_meal_slip"
    payload = {"log_type": "slip"}
    resp = test_client.post(
        "/api/v1/pro/nutrition/meal-log", json=payload, headers=_headers(api_key)
    )
    assert resp.status_code == 200
    assert resp.json()["n"] >= 1


def test_meal_log_partial_type(test_client: TestClient) -> None:
    """Cover partial log_type branch with adherence_score (lines 107-113)."""
    api_key = "test_key_meal_partial"
    payload = {"log_type": "partial", "adherence_score": 0.7}
    resp = test_client.post(
        "/api/v1/pro/nutrition/meal-log", json=payload, headers=_headers(api_key)
    )
    assert resp.status_code == 200
    assert resp.json()["n"] >= 1


def test_meal_log_partial_missing_score_raises_runtime_error() -> None:
    payload = MealLogRequest.model_construct(log_type="partial", adherence_score=None)
    with pytest.raises(RuntimeError):
        nutrition_log._event_from_meal_log(payload)


def test_day_close_slip_weight(test_client: TestClient) -> None:
    """Cover day-close with score < 1.0 branch (lines 127-128)."""
    api_key = "test_key_day_close_slip"
    day = date(2025, 12, 24)
    payload = {"day": day.isoformat(), "adherence_score": 0.6}
    resp = test_client.post(
        "/api/v1/pro/nutrition/day-close", json=payload, headers=_headers(api_key)
    )
    assert resp.status_code == 200
    assert resp.json()["n"] >= 1


@pytest.fixture
def journal_engine(tmp_path: Path) -> Generator[Engine, None, None]:
    engine = create_engine(f"sqlite:///{tmp_path / 'journal.sqlite'}")
    try:
        load_canonical_orm_metadata().create_all(engine)
        with Session(engine) as session:
            session.add(User(id=1, name="Example", email="journal@example.invalid"))
            session.commit()
        yield engine
    finally:
        engine.dispose()


def _close(session: Session, score: float) -> int:
    return asyncio.run(
        nutrition_log.close_day(
            DayCloseRequest(day=date(2026, 1, 1), adherence_score=score),
            CurrentUser(user_id=1, api_key="synthetic"),
            nutrition_log.get_adherence_service(session),
            session,
        )
    ).n


def test_interrupted_close_commits_marker_with_original_outcome(journal_engine: Engine) -> None:
    def interrupt(session: Session, context: object, instances: object) -> None:
        if any(
            isinstance(row, NutritionEvent) and row.payload and row.payload["applied"]
            for row in session.dirty
        ):
            raise RuntimeError("interrupted marker")

    with Session(journal_engine, autoflush=False) as session:
        event.listen(session, "before_flush", interrupt)
        with pytest.raises(RuntimeError, match="interrupted marker"):
            _close(session, 0.8)
    with Session(journal_engine, autoflush=False) as session:
        assert session.scalar(select(AnalyzerStateModel)) is None
        pending = session.scalars(select(NutritionEvent)).one()
        assert pending.payload == {"adherence_score": 0.8, "applied": False}
        assert _close(session, 1.0) == 1
        assert _close(session, 1.0) == 1
    with Session(journal_engine) as session:
        state = session.scalars(select(AnalyzerStateModel)).one().payload
        assert (state["n"], state["alpha"], state["beta"]) == (1, 1.0, 1.2)
        assert session.scalars(select(NutritionEvent)).one().payload == {
            "adherence_score": 0.8,
            "applied": True,
        }


@pytest.mark.parametrize("same_key", [True, False], ids=["duplicate-close", "distinct-first-meals"])
def test_parallel_journal_requests(journal_engine: Engine, same_key: bool) -> None:
    both_started = Barrier(2, timeout=10)

    def submit(index: int) -> None:
        with Session(journal_engine, autoflush=False) as session:
            both_started.wait()
            if same_key:
                _close(session, 1.0)
            else:
                asyncio.run(
                    nutrition_log.log_meal(
                        MealLogRequest(client_event_id=f"first-{index}"),
                        CurrentUser(user_id=1, api_key="synthetic"),
                        nutrition_log.get_adherence_service(session),
                        session,
                    )
                )

    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(submit, range(2)))
    with Session(journal_engine) as session:
        expected = 1 if same_key else 2
        rows = session.scalars(select(NutritionEvent)).all()
        assert len(rows) == expected
        assert all(row.payload and row.payload["applied"] is True for row in rows)
        state = session.scalars(select(AnalyzerStateModel)).one().payload
        assert (state["n"], state["alpha"], state["beta"]) == (expected, 1 + expected, 1)


@pytest.mark.parametrize(
    "payload",
    [None, {"applied": False, "adherence_score": True}, {"applied": False, "log_type": "slip"}],
)
def test_malformed_original_fails_closed(payload: dict[str, object] | None) -> None:
    row = NutritionEvent(source="meal_log", event_type="meal_logged", payload=payload)
    with pytest.raises(ValueError, match="Invalid"):
        nutrition_log._stored_event(row)


@pytest.mark.parametrize("drift", [False, True], ids=["competing-commit", "ownership-change"])
def test_postgres_subject_lock_precedes_locked_refresh(drift: bool) -> None:
    """Check generated PostgreSQL lock and the result of a concurrent change."""
    session = Mock(spec=Session)
    session.get_bind.return_value.dialect.name = "postgresql"
    record = NutritionEvent(
        subject_id=1,
        day=date(2026, 1, 1),
        source="day_close",
        event_type="day_closed",
        client_event_id="day-close:2026-01-01",
        payload={"applied": False, "adherence_score": 0.8},
    )

    def refresh(row: NutritionEvent, *, with_for_update: bool) -> None:
        assert with_for_update
        session.execute.assert_called_once()
        statement = session.execute.call_args.args[0]
        assert "pg_advisory_xact_lock" in str(statement)
        assert list(statement.compile().params.values()) == [1]
        if drift:
            row.subject_id = 2
        row.payload = {"applied": True, "adherence_score": 0.8}

    session.refresh.side_effect = refresh
    service = Mock()
    service.get.side_effect = _ServiceStub().get
    if drift:
        with pytest.raises(ValueError, match="ownership changed"):
            nutrition_log._record_once(session, service, record)
        service.get.assert_not_called()
    else:
        assert nutrition_log._record_once(session, service, record).user_id == 1
        service.get.assert_called_once_with(1)
    session.rollback.assert_called_once()
    service.record_domain_event.assert_not_called()


def test_lost_persistent_identity_fails_before_applying() -> None:
    session = Mock(spec=Session)
    session.get_bind.return_value.dialect.name = "sqlite"
    service = Mock()
    with pytest.raises(RuntimeError, match="Missing persisted nutrition event identity"):
        nutrition_log._record_once(session, service, NutritionEvent())
    session.rollback.assert_called_once()
    service.record_domain_event.assert_not_called()
