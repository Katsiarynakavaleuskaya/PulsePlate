"""Canonical hidden admin/debug operational routes."""

from __future__ import annotations

import os
import re
import secrets
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Security
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.responses import JSONResponse

from app.routers.api_key import require_app_api_key
from app.services import admin_operations as service

DEBUG_ENV_ROUTE_PATH = "/debug_env"
ADMIN_STATUS_ROUTE_PATH = "/api/v1/admin/status"
ADMIN_LOGS_CLEANUP_ROUTE_PATH = "/admin/logs/cleanup"
ADMIN_DB_STATUS_ROUTE_PATH = "/api/v1/admin/db-status"
ADMIN_FORCE_UPDATE_ROUTE_PATH = "/api/v1/admin/force-update"
ADMIN_CHECK_UPDATES_ROUTE_PATH = "/api/v1/admin/check-updates"
ADMIN_ROLLBACK_ROUTE_PATH = "/api/v1/admin/rollback"

ADMIN_OPERATION_ROUTE_SPECS: tuple[tuple[str, str], ...] = (
    (DEBUG_ENV_ROUTE_PATH, "GET"),
    (ADMIN_STATUS_ROUTE_PATH, "GET"),
    (ADMIN_LOGS_CLEANUP_ROUTE_PATH, "POST"),
    (ADMIN_DB_STATUS_ROUTE_PATH, "GET"),
    (ADMIN_FORCE_UPDATE_ROUTE_PATH, "POST"),
    (ADMIN_CHECK_UPDATES_ROUTE_PATH, "GET"),
    (ADMIN_ROLLBACK_ROUTE_PATH, "POST"),
)

router = APIRouter(tags=["admin-operations"], include_in_schema=False)


_FOOD_OPERATOR = HTTPBearer(auto_error=False, scheme_name="FoodUpdateOperator")


def _check_update_headers(request: Request) -> None:
    """Reject ambiguous keys before the compatibility guard can normalize them."""
    keys = request.headers.getlist("x-api-key")
    credentials = request.headers.getlist("authorization")
    configured = os.getenv("API_KEY", "")
    if (
        len(keys) != 1
        or len(credentials) != 1
        or not configured
        or not configured.isascii()
        or not re.fullmatch(r"[^,\s]+", keys[0], re.ASCII)
        or not keys[0].isascii()
        or not secrets.compare_digest(keys[0], configured)
        or not re.fullmatch(
            r"Bearer [A-Za-z0-9._~-]{32,256}", credentials[0], re.ASCII | re.IGNORECASE
        )
    ):
        raise HTTPException(status_code=403, detail="Forbidden")


def require_food_update_admin(
    _headers: None = Depends(_check_update_headers),
    app_key: str = Depends(require_app_api_key),
    operator: HTTPAuthorizationCredentials | None = Security(_FOOD_OPERATOR),
) -> None:
    """Require a dedicated operator credential in addition to the app key."""
    expected = os.getenv("FOOD_UPDATE_ADMIN_TOKEN", "")
    if (
        not re.fullmatch(r"[A-Za-z0-9._~-]{32,256}", expected)
        or operator is None
        or not app_key.isascii()
        or secrets.compare_digest(expected.replace("-", "_"), app_key.replace("-", "_"))
        or not secrets.compare_digest(operator.credentials, expected)
    ):
        raise HTTPException(status_code=403, detail="Forbidden")


@router.get(DEBUG_ENV_ROUTE_PATH, include_in_schema=False)
async def debug_env() -> JSONResponse:
    return await service.debug_env()


@router.get(
    ADMIN_STATUS_ROUTE_PATH,
    dependencies=[Depends(require_app_api_key)],
    include_in_schema=False,
)
async def admin_status() -> dict[str, str]:
    result: dict[str, str] = await service.admin_status()
    return result


@router.post(
    ADMIN_LOGS_CLEANUP_ROUTE_PATH,
    dependencies=[Depends(require_app_api_key)],
    include_in_schema=False,
)
async def cleanup_expired_logs(data_class: str | None = None) -> dict[str, Any]:
    result: dict[str, Any] = await service.cleanup_expired_logs(data_class=data_class)
    return result


@router.get(
    ADMIN_DB_STATUS_ROUTE_PATH,
    dependencies=[Depends(require_app_api_key)],
    include_in_schema=False,
)
async def get_database_status() -> JSONResponse:
    return await service.get_database_status()


@router.post(
    ADMIN_FORCE_UPDATE_ROUTE_PATH,
    include_in_schema=False,
)
async def force_database_update(
    source: str | None = None, _operator: None = Depends(require_food_update_admin)
) -> JSONResponse:
    return await service.force_database_update(source=source)


@router.get(
    ADMIN_CHECK_UPDATES_ROUTE_PATH,
    dependencies=[Depends(require_app_api_key)],
    include_in_schema=False,
)
async def check_for_updates() -> JSONResponse:
    return await service.check_for_updates()


@router.post(
    ADMIN_ROLLBACK_ROUTE_PATH,
    include_in_schema=False,
)
async def rollback_database(
    source: str, target_version: str, _operator: None = Depends(require_food_update_admin)
) -> dict[str, Any]:
    result: dict[str, Any] = await service.rollback_database(
        source=source, target_version=target_version
    )
    return result
