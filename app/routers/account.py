"""Native account routes. No implicit cookie or API-key authentication."""

import asyncio
from collections.abc import Callable, Coroutine
import json
import re
from typing import Any

from fastapi import APIRouter, Depends, Request, Response, Security
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import ValidationError
from slowapi.errors import RateLimitExceeded
from sqlalchemy.exc import SQLAlchemyError

from app.schemas.account import AccountAccess, AccountSelf, AppleChallenge, AppleExchange
from app.security import account_session as sessions
from app.security.rate_limit import (
    RATE_LIMIT_429_RESPONSES,
    RATE_LIMIT_APPLE_VERIFY,
    limit_if_available,
)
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
            except (ValidationError, ValueError, RecursionError):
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
    sessions.require_issuance_enabled()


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


async def _read_exchange(request: Request) -> AppleExchange:
    """Cap bytes even without Content-Length and reject duplicate JSON keys."""
    if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
        raise ValueError("expected JSON")
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > _MAX_BODY:
            raise ValueError("oversized request")
        body.extend(chunk)
    fields = json.loads(body.decode("utf-8"), object_pairs_hook=apple.unique_object)
    payload: AppleExchange = AppleExchange.model_validate(fields)
    return payload


@router.post(
    "/auth/apple/start",
    response_model=AppleChallenge,
    dependencies=[Depends(require_login_request)],
)
@limit_if_available(RATE_LIMIT_APPLE_VERIFY)
async def start_login(request: Request) -> AppleChallenge:
    async for chunk in request.stream():
        if chunk:
            raise ValueError("unexpected login body")
    return await asyncio.to_thread(sessions.start, apple.configured_client())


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
