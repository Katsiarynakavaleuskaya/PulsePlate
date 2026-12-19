"""Native account routes. No implicit cookie or API-key authentication."""

import asyncio
from collections.abc import Callable, Coroutine
from decimal import Decimal, InvalidOperation
import json
import re
from typing import Any

from fastapi import APIRouter, Depends, Request, Response, Security
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import ValidationError
from slowapi.errors import RateLimitExceeded
from sqlalchemy.exc import SQLAlchemyError

from app.schemas.account import AccountAccess, AccountSelf, AppleChallenge, AppleExchange
from app.schemas.account_profile import (
    ConfirmRequest,
    PreviewRequest,
    ProfileConfirmation,
    ProfilePreview,
    ProfileRead,
    ProfileState,
    RestrictRequest,
)
from app.security import account_session as sessions
from app.security.rate_limit import (
    RATE_LIMIT_429_RESPONSES,
    RATE_LIMIT_APPLE_VERIFY,
    limit_if_available,
)
from app.services import account_profile as profiles
from app.services import apple_sign_in as apple

_BEARER = HTTPBearer(auto_error=False, scheme_name="AccountBearer")
_MAX_BODY = 16384


def _error(status: int, detail: str) -> JSONResponse:
    return JSONResponse(
        {"detail": detail}, status_code=status, headers={"Cache-Control": "no-store"}
    )


class AccountRoute(APIRoute):
    """Keep credentials out of validation errors and authentication responses out of caches."""

    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handler = super().get_route_handler()

        async def handle(request: Request) -> Response:
            try:
                if self.body_field is not None:
                    await _check_profile_body(request)
                response = await handler(request)
            except apple.InvalidLogin:
                return _error(401, "Invalid account credential")
            except sessions.AccountDisabled:
                return _error(403, "Account access disabled")
            except (apple.AppleUnavailable, sessions.AccountUnavailable, SQLAlchemyError):
                return _error(503, "Account service unavailable")
            except RateLimitExceeded as exc:
                denied = _error(429, "Rate limit exceeded")
                if exc.limit is not None:
                    denied.headers["Retry-After"] = str(exc.limit.limit.get_expiry())
                return denied
            except profiles.ProfileConflict:
                return _error(409, "Profile conflict")
            except (RequestValidationError, ValidationError, ValueError, RecursionError):
                return _error(422, "Invalid account request")
            response.headers["Cache-Control"] = "no-store"
            return response

        return handle


router = APIRouter(
    prefix="/api/v1",
    tags=["account"],
    route_class=AccountRoute,
    responses={
        401: {"description": "Invalid account credential"},
        403: {"description": "Account access disabled"},
        422: {"description": "Invalid account request"},
        503: {"description": "Account service unavailable"},
        **RATE_LIMIT_429_RESPONSES,
    },
)


def _unambiguous(request: Request) -> None:
    if "cookie" in request.headers or "x-api-key" in request.headers or request.query_params:
        raise apple.InvalidLogin


def require_login_request(request: Request) -> None:
    _unambiguous(request)
    if "authorization" in request.headers:
        raise apple.InvalidLogin
    sessions.require_enabled()


def require_session_token(
    request: Request, bearer: HTTPAuthorizationCredentials | None = Security(_BEARER)
) -> str:
    _unambiguous(request)
    if (
        len(request.headers.getlist("authorization")) != 1
        or bearer is None
        or not re.fullmatch("[A-Za-z0-9_-]{43}", bearer.credentials)
    ):
        raise apple.InvalidLogin
    token: str = bearer.credentials
    return token


async def _bounded_body(request: Request) -> bytes:
    """Cap bytes even when Content-Length is absent."""
    if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
        raise ValueError("expected JSON")
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > _MAX_BODY:
            raise ValueError("oversized request")
        body.extend(chunk)
    return bytes(body)


def _unique_fields(pairs: list[tuple[str, object]]) -> dict[str, object]:
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("duplicate JSON key")
    return fields


def _exact_number(value: str) -> float:
    number = float(value)
    try:
        if not Decimal(value).is_finite() or Decimal(value) != Decimal(str(number)):
            raise ValueError("invalid JSON number")
    except InvalidOperation:
        raise ValueError("invalid JSON number") from None
    return number


async def _check_profile_body(request: Request) -> None:
    body = await _bounded_body(request)
    json.loads(
        body.decode("utf-8"),
        object_pairs_hook=_unique_fields,
        parse_constant=_exact_number,
        parse_float=_exact_number,
    )
    # Starlette consumed the bounded stream. Replay exactly these bytes to FastAPI.
    request._body = body


async def _read_exchange(request: Request) -> AppleExchange:
    body = await _bounded_body(request)
    pairs = json.loads(body.decode("utf-8"), object_pairs_hook=list)
    if not isinstance(pairs, list) or len(pairs) != 3 or not body.lstrip().startswith(b"{"):
        raise ValueError("invalid account request")
    payload: AppleExchange = AppleExchange.model_validate(dict(pairs))
    return payload


@router.post(
    "/auth/apple/start",
    response_model=AppleChallenge,
    dependencies=[Depends(require_login_request)],
)
@limit_if_available(RATE_LIMIT_APPLE_VERIFY)
def start_login(request: Request) -> AppleChallenge:
    return sessions.start(apple.configured_client())


@router.post(
    "/auth/apple/exchange",
    response_model=AccountAccess,
    dependencies=[Depends(require_login_request)],
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {"application/json": {"schema": AppleExchange.model_json_schema()}},
        }
    },
)
@limit_if_available(RATE_LIMIT_APPLE_VERIFY)
async def exchange_login(request: Request) -> AccountAccess:
    payload = await _read_exchange(request)
    client = apple.configured_client()
    attempt = await asyncio.to_thread(sessions.consume, client, payload.state)
    subject = await apple.verified_subject(client, payload, attempt.nonce)
    return await asyncio.to_thread(sessions.issue, subject, attempt)


@router.get("/account/me", response_model=AccountSelf)
@limit_if_available("60/minute")
def read_self(request: Request, token: str = Depends(require_session_token)) -> AccountSelf:
    principal = sessions.authenticated(token)
    return AccountSelf(account_ref=principal.account_ref)


@router.post("/auth/logout", status_code=204, response_model=None)
@limit_if_available("30/minute")
def logout(request: Request, token: str = Depends(require_session_token)) -> Response:
    sessions.logout(token)
    return Response(status_code=204)


_PROFILE_CONFLICT: dict[int | str, dict[str, Any]] = {
    409: {"description": "Profile or reviewed operation changed"}
}


@router.get("/account/profile", response_model=ProfileRead)
@limit_if_available("60/minute")
def read_profile(request: Request, token: str = Depends(require_session_token)) -> ProfileRead:
    return profiles.read(token)


@router.post("/account/profile/preview", response_model=ProfilePreview, responses=_PROFILE_CONFLICT)
@limit_if_available("30/minute")
def preview_profile(
    request: Request, payload: PreviewRequest, token: str = Depends(require_session_token)
) -> ProfilePreview:
    return profiles.preview(token, payload)


@router.post(
    "/account/profile/confirm", response_model=ProfileConfirmation, responses=_PROFILE_CONFLICT
)
@limit_if_available("30/minute")
def confirm_profile(
    request: Request, payload: ConfirmRequest, token: str = Depends(require_session_token)
) -> ProfileConfirmation:
    return profiles.confirm(token, payload)


@router.post("/account/profile/restrict", response_model=ProfileState, responses=_PROFILE_CONFLICT)
@limit_if_available("30/minute")
def restrict_profile(
    request: Request, payload: RestrictRequest, token: str = Depends(require_session_token)
) -> ProfileState:
    return profiles.restrict(token, payload)
