"""Independent reference values for the conditional daily projection."""

from __future__ import annotations

import asyncio
from collections.abc import Generator, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
import os
from pathlib import Path
from threading import Barrier
from typing import cast
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, event, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, make_transient_to_detached

from app.middleware.api_tiers import CurrentUser
from app.models import NutritionEvent
from app.routers import _helpers, nutrition_log
from app.schemas.nutrition_log import DayCloseRequest, MealLogRequest
from app.services import coaching_state_builder as builder
from core.bayes.adherence_service import AdherenceResult
from core.bayes.daily_adherence import Closing, estimate_daily, resolve_day
from core.db import load_canonical_orm_metadata, session_scope
from core.models import AnalyzerStateModel, User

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


@pytest.fixture
def journal_engine(tmp_path: Path) -> Generator[Engine, None, None]:
    from sqlalchemy.pool import NullPool

    worker = os.environ.get("PYTEST_XDIST_WORKER", "master")
    journal_path = tmp_path / f"journal_{worker}.sqlite"
    engine = create_engine(
        f"sqlite:///{journal_path}",
        connect_args={"check_same_thread": False},
        poolclass=NullPool,
    )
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


def _pending_close(*, subject_id: int = 1, persisted: bool = False) -> NutritionEvent:
    row = NutritionEvent(
        subject_id=subject_id,
        day=YESTERDAY,
        source="day_close",
        event_type="day_closed",
        client_event_id=f"day-close:{YESTERDAY.isoformat()}",
        payload={"applied": False, "adherence_score": 0.8},
        created_at=datetime(2026, 1, 31, 21, tzinfo=timezone.utc),
    )
    if persisted:
        row.id = 5
        make_transient_to_detached(row)
    return row


@pytest.mark.parametrize(
    ("field", "value", "diagnostic"),
    [
        pytest.param(None, None, "Invalid pending nutrition event", id="missing-payload"),
        pytest.param("applied", 0, "Invalid pending nutrition event", id="nonboolean-applied"),
        pytest.param("adherence_score", True, "Invalid stored adherence score", id="boolean-score"),
        pytest.param("log_type", "slip", "Invalid nutrition event source or type", id="wrong-type"),
    ],
)
def test_malformed_original_fails_closed(field: str | None, value: object, diagnostic: str) -> None:
    row = NutritionEvent(
        subject_id=1,
        day=YESTERDAY,
        source="meal_log",
        event_type="partial",
        client_event_id="breakfast",
        payload={"applied": False, "log_type": "partial", "adherence_score": 0.8},
        created_at=datetime(2026, 1, 31, 8, tzinfo=timezone.utc),
    )
    assert nutrition_log._stored_event(row).weight == pytest.approx(0.2)
    assert row.payload is not None
    row.payload = None if field is None else {**row.payload, field: value}
    with pytest.raises(ValueError, match=f"^{diagnostic}$"):
        nutrition_log._stored_event(row)


@pytest.mark.parametrize("drift", [False, True], ids=["competing-commit", "ownership-change"])
def test_postgres_subject_lock_precedes_locked_refresh(drift: bool) -> None:
    """Check generated PostgreSQL lock and the result of a concurrent change."""
    session = Mock(spec=Session)
    session.get_bind.return_value.dialect.name = "postgresql"
    record = _pending_close(persisted=True)

    def refresh(row: NutritionEvent, *, with_for_update: bool) -> None:
        assert with_for_update
        assert [str(call.args[0]) for call in session.execute.call_args_list] == [
            "SET LOCAL lock_timeout = '1s'",
            "SET LOCAL lock_timeout = '1s'",
        ]
        session.scalar.assert_called_once()
        statement = session.scalar.call_args.args[0]
        assert "pg_try_advisory_xact_lock" in str(statement)
        assert list(statement.compile().params.values()) == [1]
        if drift:
            row.subject_id = 2
        else:
            row.payload = {"applied": True, "adherence_score": 0.8}

    session.scalar.return_value = True
    session.refresh.side_effect = refresh
    service = Mock()
    service.get.return_value = AdherenceResult(
        user_id=1,
        analyzer_key="v1:adherence",
        alpha=1.0,
        beta=1.2,
        n=1,
        risk_slip=1.2 / 2.2,
        confidence=0.35,
        needs_more_data=True,
    )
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
        nutrition_log._record_once(session, service, _pending_close())
    session.rollback.assert_called_once()
    service.record_domain_event.assert_not_called()


def test_direct_and_journal_events_serialize_before_first_read(journal_engine: Engine) -> None:
    from app.routers.bayes_adherence import record_event
    from app.schemas.bayes_adherence import AdherenceEventRequest

    writers = Barrier(2, timeout=10)

    def synchronize(connection: object, cursor: object, statement: str, *args: object) -> None:
        if statement.startswith("UPDATE analyzer_state") and "WHERE 0 = 1" in statement:
            writers.wait()

    def submit(direct: bool) -> None:
        with Session(journal_engine, autoflush=False) as session:
            if direct:
                asyncio.run(
                    record_event(
                        AdherenceEventRequest.model_validate({"event_type": "slip"}),
                        CurrentUser(user_id=1, api_key="synthetic"),
                        nutrition_log.get_adherence_service(session),
                        session,
                    )
                )
            else:
                _close(session, 1.0)

    event.listen(journal_engine, "before_cursor_execute", synchronize)
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(submit, [True, False]))
    finally:
        event.remove(journal_engine, "before_cursor_execute", synchronize)

    with Session(journal_engine) as session:
        row = session.scalars(select(NutritionEvent)).one()
        assert row.payload and row.payload["applied"] is True
        state = session.scalars(select(AnalyzerStateModel)).one().payload
        assert (state["n"], state["alpha"], state["beta"]) == (2, 2, 2)


def test_direct_writer_rolls_back_if_store_fails() -> None:
    from app.routers.bayes_adherence import _record_direct
    from app.schemas.bayes_adherence import AdherenceEventRequest

    session = Mock(spec=Session)
    session.get_bind.return_value.dialect.name = "postgresql"
    service = Mock()
    session.scalar.return_value = True
    service.record_event.side_effect = RuntimeError("store error")
    with pytest.raises(RuntimeError, match="store error"):
        payload = AdherenceEventRequest.model_validate({"event_type": "slip"})
        _record_direct(session, service, 1, payload)
    session.rollback.assert_called_once()


@pytest.mark.parametrize("path", ["meal-log", "day-close"])
@pytest.mark.parametrize(
    "value", [True, False, "1", 0, 1], ids=["true", "false", "text", "zero", "one"]
)
def test_score_requires_json_number(
    isolated_test_client: TestClient, pro_headers: dict[str, str], path: str, value: object
) -> None:
    payload = {"log_type": "partial"} if path == "meal-log" else {"day": "2026-01-02"}
    response = isolated_test_client.post(
        f"/api/v1/pro/nutrition/{path}",
        headers=pro_headers,
        json={**payload, "adherence_score": value},
    )
    valid = type(value) is int
    assert response.status_code == (200 if valid else 422)
    assert response.headers["content-type"].startswith("application/json")
    with session_scope() as session:
        assert len(session.scalars(select(NutritionEvent)).all()) == int(valid)
        assert len(session.scalars(select(AnalyzerStateModel)).all()) == int(valid)


def test_meal_key_is_scoped_to_utc_day(journal_engine: Engine) -> None:
    with Session(journal_engine) as session:
        for expected, day in enumerate((date(2026, 3, 1), date(2026, 3, 2)), start=1):
            for _ in range(2):
                record = NutritionEvent(
                    subject_id=1,
                    day=day,
                    source="meal_log",
                    event_type="meal_logged",
                    client_event_id="breakfast",
                    payload={"applied": False, "log_type": "meal_logged", "adherence_score": None},
                )
                result = nutrition_log._record_once(
                    session, nutrition_log.get_adherence_service(session), record
                )
                assert result.n == expected
        assert len(session.scalars(select(NutritionEvent)).all()) == 2


def test_seven_partial_meals_are_not_daily_evidence(journal_engine: Engine) -> None:
    with Session(journal_engine) as session:
        for idx in range(7):
            asyncio.run(
                nutrition_log.log_meal(
                    MealLogRequest(
                        log_type="partial", adherence_score=0.99, client_event_id=f"part-{idx}"
                    ),
                    CurrentUser(user_id=1, api_key="synthetic"),
                    nutrition_log.get_adherence_service(session),
                    session,
                )
            )
        state = builder.build_user_coaching_state(1, session)
        assert state.adherence.n == 7
        assert state.adherence.beta == pytest.approx(1.07)
        assert state.adherence.confidence == 0.85
        assert state.daily_adherence is not None
        assert state.daily_adherence.observed_days == 0
        assert state.daily_adherence.incomplete_probability is None


def test_pending_event_busy_rolls_back_without_waiting_or_applying() -> None:
    from fastapi import HTTPException

    session = Mock(spec=Session)
    session.get_bind.return_value.dialect.name = "postgresql"
    session.scalar.return_value = False
    row = _pending_close(subject_id=2, persisted=True)
    service = Mock()
    with pytest.raises(HTTPException) as failure:
        nutrition_log._record_once(session, service, row)
    assert failure.value.status_code == 503
    assert failure.value.detail == "Nutrition writer busy"
    session.scalar.assert_called_once()
    session.rollback.assert_called_once()
    session.refresh.assert_not_called()
    service.record_domain_event.assert_not_called()


def test_writer_admission_precedes_dispatch_and_releases_on_cancel(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from fastapi import HTTPException

    from app.routers.bayes_adherence import record_event
    from app.schemas.bayes_adherence import AdherenceEventRequest

    async def exercise() -> None:
        ready = asyncio.Event()
        release = asyncio.Event()
        dispatched = 0

        async def pause(operation: object) -> None:
            nonlocal dispatched
            dispatched += 1
            if dispatched == 2:
                ready.set()
            assert dispatched <= 2 or release.is_set()
            await release.wait()

        monkeypatch.setattr(_helpers, "run_in_threadpool", pause)
        user = CurrentUser(user_id=987, api_key="synthetic")
        event = AdherenceEventRequest.model_validate({"event_type": "slip"})
        first = asyncio.create_task(record_event(event, user, Mock(), Mock()))
        second = asyncio.create_task(nutrition_log.log_meal(MealLogRequest(), user, Mock(), Mock()))
        await asyncio.wait_for(ready.wait(), timeout=5)
        with pytest.raises(HTTPException) as failure:
            await nutrition_log.close_day(
                DayCloseRequest(day=TODAY, adherence_score=1.0), user, Mock(), Mock()
            )
        assert failure.value.status_code == 503
        assert dispatched == 2
        first.cancel()
        with pytest.raises(asyncio.CancelledError):
            await first
        release.set()
        await _helpers.run_adherence_write(988, Mock())
        await _helpers.run_adherence_write(987, Mock())
        await second
        assert 987 not in _helpers._write_counts and 988 not in _helpers._write_counts

    asyncio.run(exercise())


def test_db_lock_timeout_releases_admission_and_other_errors_propagate() -> None:
    from fastapi import HTTPException
    from sqlalchemy.exc import OperationalError

    class LockTimeout(Exception):
        sqlstate = "55P03"

    session = Mock(spec=Session)
    session.get_bind.return_value.dialect.name = "postgresql"
    session.commit.side_effect = OperationalError("insert", None, LockTimeout())
    row = _pending_close(subject_id=123)
    with pytest.raises(HTTPException) as failure:
        asyncio.run(
            _helpers.run_adherence_write(
                123, lambda: nutrition_log._record_once(session, Mock(), row)
            )
        )
    assert failure.value.status_code == 503
    assert failure.value.detail == "Nutrition writer busy"
    session.commit.assert_called_once()
    assert 123 not in _helpers._write_counts
    session.rollback.assert_called_once()
    with pytest.raises(OperationalError):
        error = OperationalError("sql", None, Exception())
        asyncio.run(_helpers.run_adherence_write(123, Mock(side_effect=error)))
    assert 123 not in _helpers._write_counts


def test_pro_direct_and_diary_writes_share_one_state_and_replay_original_scores(
    isolated_test_client: TestClient, pro_headers: dict[str, str]
) -> None:
    client = isolated_test_client
    direct = client.post(
        "/api/v1/bayes/adherence/event", headers=pro_headers, json={"event_type": "slip"}
    )
    assert direct.status_code == 200
    assert direct.headers["content-type"].startswith("application/json")
    assert direct.json()["n"] == 1
    for route, request, score, count in [
        ("meal-log", {"log_type": "partial", "client_event_id": "meal"}, 0.75, 2),
        ("day-close", {"day": "2026-01-10"}, 0.8, 3),
    ]:
        for submitted in (score, 1.0):
            response = client.post(
                f"/api/v1/pro/nutrition/{route}",
                headers=pro_headers,
                json={**request, "adherence_score": submitted},
            )
            assert response.status_code == 200
            assert response.headers["content-type"].startswith("application/json")
            assert response.json()["n"] == count
    risk = client.get("/api/v1/bayes/adherence/risk", headers=pro_headers)
    assert risk.status_code == 200
    assert risk.headers["content-type"].startswith("application/json")
    assert risk.json()["alpha"] == 1
    assert risk.json()["beta"] == pytest.approx(2.45)
    with session_scope() as session:
        rows = session.scalars(select(NutritionEvent)).all()
        assert len(rows) == 2
        assert all(row.payload and row.payload["applied"] is True for row in rows)


def test_unrelated_integrity_error_cannot_be_taken_for_a_keyed_retry() -> None:
    session = Mock(spec=Session)
    session.get_bind.return_value.dialect.name = "sqlite"
    session.commit.side_effect = IntegrityError("insert", None, Exception("foreign key"))
    service = Mock()
    with pytest.raises(IntegrityError, match="foreign key"):
        nutrition_log._record_once(session, service, _pending_close())
    session.commit.assert_called_once()
    session.rollback.assert_called_once()
    service.get.assert_not_called()
    service.record_domain_event.assert_not_called()


def test_six_full_days_and_one_partial_keep_gap_size_and_withhold_truncated_evidence(
    journal_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = datetime(2026, 2, 1, 10, tzinfo=timezone.utc)
    monkeypatch.setattr(builder, "_now_utc", lambda: now)
    with Session(journal_engine) as session:
        session.add(User(id=2, name="Other", email="other@example.invalid"))
        for uid, score in [(1, 0.99), (2, 0.2)]:
            for age in range(1, 8):
                at = now - timedelta(days=age)
                session.add(
                    NutritionEvent(
                        subject_id=uid,
                        day=at.date(),
                        source="day_close",
                        event_type="day_closed",
                        client_event_id=f"day-close:{at.date()}",
                        payload={"applied": True, "adherence_score": score if age == 1 else 1.0},
                        created_at=at,
                    )
                )
        session.commit()
        for uid, gap in [(1, 0.01), (2, 0.8)]:
            state = builder.build_user_coaching_state(uid, session)
            estimate = state.daily_adherence
            assert estimate is not None and estimate.observed_days == 7
            assert estimate.incomplete_probability == pytest.approx(2 / 9)
            assert estimate.mean_gap == pytest.approx(gap / 7)
            assert estimate.mean_incomplete_gap == pytest.approx(gap)
            assert state.next_recommended_scenario is None
            assert "daily_adherence" not in builder.to_prompt_safe_context(state).model_dump()
        monkeypatch.setattr(builder, "RECENT_EVENT_SCAN_LIMIT", 6)
        limited = builder.build_user_coaching_state(1, session).daily_adherence
        assert limited is not None and limited.status == "truncated"
        assert limited.coverage is limited.incomplete_probability is None
        assert limited.mean_gap is limited.mean_incomplete_gap is None
