"""Nutrition logging endpoints (meal/day).

RU: PRO эндпоинты логирования (meal-log / day-close), которые обновляют байесовскую микромодель adherence.
EN: PRO nutrition logging endpoints that feed the adherence micro-model.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from typing import TYPE_CHECKING, cast

from fastapi import APIRouter, Depends
from sqlalchemy import func, inspect, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.middleware.api_tiers import CurrentUser, get_current_user, require_pro_tier
from app.openapi.orm_imports import get_nutrition_event_model
from app.routers.bayes_adherence import get_adherence_service
from app.schemas.bayes_adherence import AdherenceResponse
from app.schemas.nutrition_log import DayCloseRequest, MealLogRequest
from core.bayes.adherence_adapter import DomainEvent
from core.bayes.adherence_service import AdherenceService
from core.db import get_session

if TYPE_CHECKING:
    # Static-only import for precise typing; runtime keeps lazy ORM resolution.
    from app.models import NutritionEvent as NutritionEventModel

NUTRITION_LOG_ROUTE_SPECS: tuple[tuple[str, str, bool], ...] = (
    ("/api/v1/pro/nutrition/meal-log", "POST", True),
    ("/api/v1/pro/nutrition/day-close", "POST", True),
)

router = APIRouter(
    prefix="/api/v1/pro/nutrition",
    tags=["pro", "nutrition-log"],
    dependencies=[Depends(require_pro_tier)],
)

# Idempotency constraint name for narrowed IntegrityError handling
IDEMP_CONSTRAINT = "uq_nutrition_events_idempotency"


def _nutrition_event_model() -> "type[NutritionEventModel]":
    """Resolve NutritionEvent ORM model lazily (OpenAPI import-safe).

    RU: Ленивое получение ORM-модели, чтобы не тянуть ORM при импорте роутера
    (важно для OpenAPI/schema-only путей).
    """
    return cast("type[NutritionEventModel]", get_nutrition_event_model())


def _is_idempotency_violation(err: IntegrityError) -> bool:
    """Check if IntegrityError is specifically an idempotency constraint violation.

    RU: Проверить, что IntegrityError связан именно с idempotency constraint.
    EN: Check if IntegrityError is from the idempotency constraint.

    This prevents treating other constraint violations (FK, check, etc.) as idempotent replays.
    """
    # Postgres (psycopg): check diag.constraint_name
    orig = getattr(err, "orig", None)
    diag = getattr(orig, "diag", None)
    if diag and getattr(diag, "constraint_name", None) == IDEMP_CONSTRAINT:
        return True

    # SQLite: check constraint name or column list in error message
    orig_str = str(orig) if orig is not None else ""
    err_str = str(err)
    if IDEMP_CONSTRAINT in orig_str or IDEMP_CONSTRAINT in err_str:
        return True
    sqlite_marker = (
        "nutrition_events.subject_id",
        "nutrition_events.day",
        "nutrition_events.source",
        "nutrition_events.client_event_id",
    )
    return all(marker in err_str for marker in sqlite_marker)


def _fetch_existing_event(
    session: Session, subject_id: int, day: date, source: str, client_event_id: str
) -> "NutritionEventModel" | None:
    NutritionEventModel = _nutrition_event_model()

    stmt = (
        select(NutritionEventModel)
        .where(
            NutritionEventModel.subject_id == subject_id,
            NutritionEventModel.day == day,
            NutritionEventModel.source == source,
            NutritionEventModel.client_event_id == client_event_id,
        )
        .limit(1)
    )
    return session.scalar(stmt)


def _is_event_applied(payload: dict | None) -> bool:
    return bool(payload and payload.get("applied") is True)


def _mark_event_applied(session: Session, event_record: "NutritionEventModel") -> None:
    payload = dict(event_record.payload or {})
    if payload.get("applied") is True:
        return
    payload["applied"] = True
    event_record.payload = payload
    # The analyzer store commits this same request session with the v1 update.
    session.flush()


def _event_from_meal_log(payload: MealLogRequest) -> DomainEvent:
    """Map MealLogRequest to DomainEvent.

    RU: Маппинг payload -> DomainEvent.
    EN: Map payload -> DomainEvent.
    """

    if payload.log_type == "meal_logged":
        return DomainEvent(name="meal_logged", weight=1.0)

    if payload.log_type == "slip":
        return DomainEvent(name="slip", weight=1.0)

    # partial
    score = payload.adherence_score
    if score is None:
        # This should be prevented by MealLogRequest validator; treat as server error if it happens.
        raise RuntimeError("adherence_score must be provided when log_type='partial'")
    weight = max(0.01, 1.0 - score)
    return DomainEvent(name="slip", weight=weight)


def _event_from_day_close(payload: DayCloseRequest) -> DomainEvent:
    """Map DayCloseRequest to DomainEvent.

    RU: Маппинг закрытия дня в событие adherence.
    EN: Map day-close payload to adherence event.
    """

    score = payload.adherence_score
    if score >= 1.0:
        return DomainEvent(name="meal_logged", weight=1.0)

    weight = max(0.01, 1.0 - score)
    return DomainEvent(name="slip", weight=weight)


def _to_response(result: object) -> AdherenceResponse:
    """Convert service result to AdherenceResponse schema.

    RU: Конвертирует результат сервиса в AdherenceResponse схему.
    EN: Convert service result to AdherenceResponse schema.

    NOTE: model_validate() returns Any for mypy; assign to local to keep return type.
    This helper centralizes the workaround pattern documented in app/AGENTS.md.
    """
    response: AdherenceResponse
    response = AdherenceResponse.model_validate(result, from_attributes=True)
    return response


def _stored_event(record: "NutritionEventModel") -> DomainEvent:
    """A retry cannot substitute its payload for the accepted journal entry."""
    data = record.payload
    if not isinstance(data, dict) or data.get("applied") is not False:
        raise ValueError("Invalid pending nutrition event")
    score = data.get("adherence_score")
    if score is not None and (isinstance(score, bool) or not isinstance(score, (int, float))):
        raise ValueError("Invalid stored adherence score")
    if record.source == "day_close" and record.event_type == "day_closed":
        return _event_from_day_close(
            DayCloseRequest.model_validate({"day": record.day, "adherence_score": score})
        )
    if record.source == "meal_log" and data.get("log_type") == record.event_type:
        return _event_from_meal_log(MealLogRequest.model_validate(data))
    raise ValueError("Invalid nutrition event source or type")


def _record_once(
    session: Session,
    service: AdherenceService,
    record: "NutritionEventModel",
) -> AdherenceResponse:
    """Persist the original request, then jointly commit its marker and statistics."""
    subject_id, day = record.subject_id, record.day
    source, key = record.source, record.client_event_id
    session.add(record)
    try:
        session.commit()
    except IntegrityError as exc:
        session.rollback()
        if key is None or not _is_idempotency_violation(exc):
            raise
        existing = _fetch_existing_event(session, subject_id, day, source, key)
        if existing is None or _is_event_applied(existing.payload):
            return _to_response(service.get(subject_id))
        record = existing

    try:
        # Serialize even distinct first events before the initial analyzer upsert.
        # An expired instance must not trigger a SELECT before the SQLite write lock.
        if session.get_bind().dialect.name == "postgresql":
            session.execute(select(func.pg_advisory_xact_lock(subject_id)))
        else:
            model = _nutrition_event_model()
            identity = inspect(record).identity
            if identity is None:
                raise RuntimeError("Missing persisted nutrition event identity")
            session.execute(
                update(model)
                .where(model.id == identity[0])
                .values(id=model.id)
                .execution_options(synchronize_session=False)
            )
        session.refresh(record, with_for_update=True)
        if (record.subject_id, record.day, record.source, record.client_event_id) != (
            subject_id,
            day,
            source,
            key,
        ):
            raise ValueError("Nutrition event ownership changed")
        if _is_event_applied(record.payload):
            session.rollback()
            return _to_response(service.get(subject_id))
        event = _stored_event(record)
        _mark_event_applied(session, record)
        return _to_response(service.record_domain_event(subject_id, event))
    except Exception:
        session.rollback()
        raise


@router.post("/meal-log", response_model=AdherenceResponse, summary="Log meal event (PRO)")
async def log_meal(
    payload: MealLogRequest,
    current_user: CurrentUser = Depends(get_current_user),
    service: AdherenceService = Depends(get_adherence_service),
    session: Session = Depends(get_session),
) -> AdherenceResponse:
    """Log a meal event and update adherence micro-model.

    RU: Логировать событие приёма пищи и обновить микромодель adherence.
    EN: Log a meal event and update adherence micro-model.

    Idempotency: If client_event_id is provided and matches an existing event,
    returns current state when the event is already applied.
    """
    record = _nutrition_event_model()(
        subject_id=current_user.user_id,
        day=datetime.now(timezone.utc).date(),
        source="meal_log",
        event_type=payload.log_type,
        client_event_id=payload.client_event_id,
        payload={
            "log_type": payload.log_type,
            "adherence_score": payload.adherence_score,
            "applied": False,
        },
    )
    return await run_in_threadpool(_record_once, session, service, record)


@router.post("/day-close", response_model=AdherenceResponse, summary="Close day (PRO)")
async def close_day(
    payload: DayCloseRequest,
    current_user: CurrentUser = Depends(get_current_user),
    service: AdherenceService = Depends(get_adherence_service),
    session: Session = Depends(get_session),
) -> AdherenceResponse:
    """Close a day and finalize adherence via event collector.

    RU: Закрыть день и финализировать adherence через коллектор событий.
    EN: Close a day and finalize adherence via event collector.

    This is the sole canonical trigger for adherence finalization.
    Idempotent: repeated calls for same day return existing state without re-finalization.
    """
    record = _nutrition_event_model()(
        subject_id=current_user.user_id,
        day=payload.day,
        source="day_close",
        event_type="day_closed",
        client_event_id=f"day-close:{payload.day.isoformat()}",
        payload={"adherence_score": payload.adherence_score, "applied": False},
    )
    return await run_in_threadpool(_record_once, session, service, record)
