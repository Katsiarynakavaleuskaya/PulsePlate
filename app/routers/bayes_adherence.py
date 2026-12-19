"""Bayesian adherence API endpoints.

RU: API эндпоинты для байесовской модели adherence.
EN: Bayesian adherence API endpoints.
"""

from __future__ import annotations

from collections.abc import Callable
from functools import partial
from threading import Lock
from typing import TypeVar

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.concurrency import run_in_threadpool
from sqlalchemy import false, func, select, text, update
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.middleware.api_tiers import CurrentUser, get_current_user, require_pro_tier
from app.schemas.bayes_adherence import AdherenceEventRequest, AdherenceResponse
from core.analyzer.store_cache import TTLCacheAnalyzerStore
from core.analyzer.store_sqlalchemy import SQLAlchemyAnalyzerStore
from core.bayes.adherence_service import AdherenceResult, AdherenceService
from core.db import get_session

BAYES_ADHERENCE_ROUTE_SPECS: tuple[tuple[str, str, bool], ...] = (
    ("/api/v1/bayes/adherence/event", "POST", True),
    ("/api/v1/bayes/adherence/risk", "GET", True),
)

router = APIRouter(
    prefix="/api/v1/bayes/adherence",
    tags=["bayes"],
    dependencies=[Depends(require_pro_tier)],  # Router-level PRO protection
)


def get_adherence_service(session: Session = Depends(get_session)) -> AdherenceService:
    """Dependency providing AdherenceService with TTL-cached store.

    Args:
        session: SQLAlchemy session (injected by FastAPI)

    Returns:
        AdherenceService instance

    Note:
        TTL cache is request-scoped because SQLAlchemy session is request-scoped.
        Process-wide cache would require session factory pattern and careful invalidation.
    """
    base_store = SQLAlchemyAnalyzerStore(session=session)
    store = TTLCacheAnalyzerStore(inner=base_store, ttl_seconds=30)
    return AdherenceService(store=store)


_T = TypeVar("_T")
_write_counts: dict[int, int] = {}
_counts_lock = Lock()


def _busy() -> HTTPException:
    return HTTPException(status_code=503, detail="Nutrition writer busy")


async def run_adherence_write(subject_id: int, operation: Callable[[], _T]) -> _T:
    """Bound worker and connection use before enqueueing any database work."""
    with _counts_lock:
        count = _write_counts.get(subject_id, 0)
        if count >= 2:
            raise _busy()
        _write_counts[subject_id] = count + 1
    try:
        result: _T = await run_in_threadpool(operation)
        return result
    except OperationalError as exc:
        if getattr(exc.orig, "sqlstate", None) == "55P03" or getattr(
            exc.orig, "sqlite_errorcode", None
        ) in (5, 6):
            raise _busy() from exc
        raise
    finally:
        with _counts_lock:
            _write_counts[subject_id] -= 1
            if not _write_counts[subject_id]:
                del _write_counts[subject_id]


def bound_adherence_lock_wait(session: Session) -> None:
    """Limit unique-index and row lock waits for this transaction only."""
    if session.get_bind().dialect.name == "postgresql":
        session.execute(text("SET LOCAL lock_timeout = '1s'"))


def lock_adherence_writer(session: Session, subject_id: int) -> None:
    """Serialize competing first writes before either writer reads analyzer state."""
    if session.get_bind().dialect.name == "postgresql":
        bound_adherence_lock_wait(session)
        if session.scalar(select(func.pg_try_advisory_xact_lock(subject_id))) is not True:
            raise _busy()
    else:
        # SQLite acquires its writer reservation even if this DML matches no rows.
        from core.models import AnalyzerStateModel

        session.execute(
            update(AnalyzerStateModel)
            .where(false())
            .values(id=AnalyzerStateModel.id)
            .execution_options(synchronize_session=False)
        )


def _record_direct(
    session: Session,
    service: AdherenceService,
    subject_id: int,
    payload: AdherenceEventRequest,
) -> AdherenceResult:
    try:
        lock_adherence_writer(session, subject_id)
        return service.record_event(
            user_id=subject_id,
            event_type=payload.event_type,
            weight=payload.weight,
            analyzer_key=payload.analyzer_key,
        )
    except Exception:
        session.rollback()
        raise


@router.post(
    "/event",
    response_model=AdherenceResponse,
    summary="Record adherence event (PRO/VIP)",
)
async def record_event(
    payload: AdherenceEventRequest,
    current_user: CurrentUser = Depends(get_current_user),
    service: AdherenceService = Depends(get_adherence_service),
    session: Session = Depends(get_session),
) -> AdherenceResponse:
    """Record an adherence event (meal_logged or slip).

    RU: Записать событие adherence (успех или срыв).
    EN: Record an adherence event (success or slip).

    Args:
        payload: Event data (event_type, weight)
        current_user: Authenticated user context derived from API key
        service: AdherenceService dependency

    Returns:
        Updated adherence metrics

    Security:
        user identity is derived from auth context to prevent horizontal privilege escalation.
        Each API key has isolated Bayesian state.
    """
    result = await run_adherence_write(
        current_user.user_id,
        partial(_record_direct, session, service, current_user.user_id, payload),
    )
    return AdherenceResponse(
        user_id=result.user_id,
        analyzer_key=result.analyzer_key,
        alpha=result.alpha,
        beta=result.beta,
        n=result.n,
        risk_slip=result.risk_slip,
        confidence=result.confidence,
        needs_more_data=result.needs_more_data,
    )


@router.get(
    "/risk",
    response_model=AdherenceResponse,
    summary="Get adherence slip risk (PRO/VIP)",
)
async def get_risk(
    current_user: CurrentUser = Depends(get_current_user),
    analyzer_key: str = Query("v1:adherence", min_length=3, max_length=64),
    service: AdherenceService = Depends(get_adherence_service),
) -> AdherenceResponse:
    """Get current adherence slip risk and confidence.

    RU: Получить текущий риск срыва и уверенность модели.
    EN: Get current slip risk and model confidence.

    Args:
        current_user: Authenticated user context derived from API key
        analyzer_key: Analyzer key (default: v1:adherence)
        service: AdherenceService dependency

    Returns:
        Current adherence metrics

    Security:
        user identity is derived from auth context to prevent horizontal privilege escalation.
    """
    result = await run_in_threadpool(
        service.get, user_id=current_user.user_id, analyzer_key=analyzer_key
    )
    return AdherenceResponse(
        user_id=result.user_id,
        analyzer_key=result.analyzer_key,
        alpha=result.alpha,
        beta=result.beta,
        n=result.n,
        risk_slip=result.risk_slip,
        confidence=result.confidence,
        needs_more_data=result.needs_more_data,
    )
