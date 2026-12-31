"""SEC-AUTH S01–S12. Only synthetic keys and an in-memory Apple transport."""

from __future__ import annotations

import asyncio
import base64
import json
import os
import secrets
import subprocess
import sys
import textwrap
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from hashlib import sha256
from pathlib import Path
from threading import Barrier, BoundedSemaphore
from typing import TYPE_CHECKING, Any
from unittest.mock import patch
from urllib.parse import parse_qs
from uuid import uuid4

import httpx
import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool

from app.schemas.account_profile import ProfileConfirmation
from app.schemas.user_coaching_state import AccountPlanningGoal
from app.security import account_session as auth
from app.services import apple_sign_in as apple
from app.services.coaching_state_builder import build_account_planning_context
from core import db, db_fallback
from core.models import (
    AccountAttempt,
    AccountIdentity,
    AccountOwner,
    AccountProfileGoal,
    AccountSession,
    User,
)
from tests._helpers.api_headers import API_KEY_HEADERS

if TYPE_CHECKING:
    from httpx2 import Response

START = "/api/v1/auth/apple/start"
EXCHANGE = "/api/v1/auth/apple/exchange"
ME = "/api/v1/account/me"
ROOT = "/api/v1/account/profile"
LOGOUT = "/api/v1/auth/logout"
FLAG = "FEATURE_ACCOUNT_APPLE_SIGN_IN"
DRAINED = "ACCOUNT_LEGACY_WORKERS_DRAINED"


def _encoded(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


@pytest.fixture(scope="module")
def signing_key() -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@dataclass
class Provider:
    key: rsa.RSAPrivateKey
    response: str = field(default="", repr=False)
    issued_identities: list[str] = field(default_factory=list, repr=False)
    calls: int = 0
    failure: str = ""

    def jwk(self) -> dict[str, str]:
        return {
            "kid": "current",
            "alg": "RS256",
            "kty": "RSA",
            "use": "sig",
            "n": _encoded(self.key.public_key().public_numbers().n.to_bytes(256, "big")),
            "e": "AQAB",
        }

    def sign(
        self,
        nonce: str,
        subject: str = "owner-a",
        *,
        changes: dict[str, object] | None = None,
        header: bytes = b'{"kid":"current","alg":"RS256"}',
    ) -> str:
        now = int(time.time())
        claims = {
            "iss": "https://appleid.apple.com",
            "aud": "native.app",
            "sub": subject,
            "iat": now - 1,
            "exp": now + 300,
            "nonce": nonce,
            **(changes or {}),
        }
        body = _encoded(header) + "." + _encoded(json.dumps(claims).encode())
        signature = self.key.sign(body.encode(), padding.PKCS1v15(), hashes.SHA256())
        return body + "." + _encoded(signature)

    def serve(self, request: httpx.Request) -> httpx.Response:
        self.calls += 1
        assert request.url.host == "appleid.apple.com"
        if self.failure == "timeout":
            raise httpx.ReadTimeout("unavailable")
        if self.failure == "redirect":
            return httpx.Response(302, headers={"Location": "https://example.invalid"})
        if self.failure == "oversized":
            return httpx.Response(200, content=b"x" * 32769)
        if request.url.path == "/auth/keys":
            return httpx.Response(
                200, json={"keys": None if self.failure == "missing" else [self.jwk()]}
            )
        assert request.method == "POST" and request.url.path == "/auth/token"
        assert parse_qs(request.content.decode())["client_id"] == ["native.app"]
        if self.failure == "denied":
            return httpx.Response(400, json={"error": "invalid_grant"})
        if self.failure == "configuration":
            return httpx.Response(400, json={"error": "invalid_client"})
        if self.failure == "malformed":
            return httpx.Response(400, content=b"broken")
        if self.failure == "bad_json":
            return httpx.Response(200, content=b"broken")
        if self.failure == "no_token":
            return httpx.Response(200, json={})
        self.issued_identities.append(self.response)
        return httpx.Response(
            200, json={"id_token": self.response, "refresh_token": "never-return"}
        )


@pytest.fixture
def provider(monkeypatch: pytest.MonkeyPatch, signing_key: rsa.RSAPrivateKey) -> Provider:
    monkeypatch.setenv(FLAG, "true")
    monkeypatch.setenv(DRAINED, "true")
    monkeypatch.setenv("ACCOUNT_APPLE_TEAM_ID", "test-team")
    monkeypatch.setenv("ACCOUNT_APPLE_CLIENT_ID", "native.app")
    monkeypatch.setenv("ACCOUNT_APPLE_CLIENT_SECRET", secrets.token_urlsafe(32))
    monkeypatch.setattr(apple, "_PUBLIC_KEYS", apple.ApplePublicKeys())
    provider = Provider(signing_key)
    original = httpx.AsyncClient

    def transport(**kwargs: Any) -> httpx.AsyncClient:
        return original(transport=httpx.MockTransport(provider.serve), **kwargs)

    monkeypatch.setattr(apple.httpx, "AsyncClient", transport)
    return provider


def checked(response: Response, status: int = 200) -> dict[str, object]:
    assert response.status_code == status, response.status_code
    assert response.headers["cache-control"] == "no-store"
    if status == 204:
        assert not response.content
        return {}
    assert response.headers["content-type"].startswith("application/json")
    body: object = response.json()
    assert isinstance(body, dict) and all(isinstance(key, str) for key in body)
    if status >= 400:
        assert set(body) == {"detail"}
    return body


def string_field(data: dict[str, object], key: str) -> str:
    value = data[key]
    assert isinstance(value, str) and value
    return value


def make_payload(
    client: TestClient, provider: Provider, owner: str = "owner-a", *, email: str | None = None
) -> dict[str, str]:
    challenge = checked(client.post(START))
    provider.response = provider.sign(
        string_field(challenge, "nonce"), owner, changes={"email": email} if email else None
    )
    return {
        "state": string_field(challenge, "state"),
        "code": "test-authorization-code",
        "identity_token": provider.response,
    }


def login(
    client: TestClient, provider: Provider, owner: str = "owner-a", *, email: str | None = None
) -> dict[str, str]:
    body = checked(client.post(EXCHANGE, json=make_payload(client, provider, owner, email=email)))
    assert set(body) == {"token_type", "access_token", "expires_at"}
    assert body["token_type"] == "Bearer"
    return {"Authorization": "Bearer " + string_field(body, "access_token")}


def test_separate_sessions_owners_and_legacy_isolation(
    isolated_test_client: TestClient,
    provider: Provider,
    caplog: pytest.LogCaptureFixture,
) -> None:
    client = isolated_test_client
    first, second, other = (
        login(client, provider),
        login(client, provider),
        login(client, provider, "owner-b"),
    )
    if first == second:
        pytest.fail("Independent logins reused a session credential", pytrace=False)
    me = checked(client.get(ME, headers=first))
    assert set(me) == {"account_ref", "status"}
    assert me == checked(client.get(ME, headers=second))
    assert me != checked(client.get(ME, headers=other))
    with db.get_session_factory()() as session:
        assert session.scalar(select(func.count()).select_from(User)) == 2
        assert session.scalar(select(func.count()).select_from(AccountIdentity)) == 2
        assert session.scalar(select(func.count()).select_from(AccountSession)) == 3
        user_id = session.scalar(
            select(AccountOwner.user_id).where(AccountOwner.account_ref == me["account_ref"])
        )
        assert user_id
        stored = set(session.scalars(select(AccountSession.token_digest)))
        if any(headers["Authorization"][7:] in stored for headers in (first, second, other)):
            pytest.fail("Session store contains a raw credential", pytrace=False)
    created = client.post(
        "/api/v1/users", headers=API_KEY_HEADERS, json={"email": "one@example.com", "name": "One"}
    )
    assert created.status_code == 201
    page = client.get("/api/v1/users?limit=1", headers=API_KEY_HEADERS)
    assert page.headers["content-type"].startswith("application/json")
    assert page.json()[0]["email"] == "one@example.com"
    assert client.get(f"/api/v1/users/{user_id}", headers=API_KEY_HEADERS).status_code == 404
    assert client.delete(f"/api/v1/users/{user_id}", headers=API_KEY_HEADERS).status_code == 204
    assert client.get("/api/v1/bayes/adherence/risk", headers=first).status_code in {401, 403}
    for _ in range(2):
        checked(client.post(LOGOUT, headers=first), 204)
    checked(client.get(ME, headers=first), 401)
    assert checked(client.get(ME, headers=second)) == me
    auth.revoke_all(user_id)
    checked(client.get(ME, headers=second), 401)
    third = login(client, provider)
    assert checked(client.get(ME, headers=third)) == me
    auth.revoke_all(user_id, block=True)
    checked(client.post(EXCHANGE, json=make_payload(client, provider)), 403)
    with db.get_session_factory().begin() as session:
        owner = session.get(AccountOwner, user_id)
        assert owner is not None
        owner.account_status = "active"
    checked(client.get(ME, headers=third), 401)
    checked(client.get(ME, headers=other))
    assert provider.calls == 6
    raw_tokens = [
        headers["Authorization"].removeprefix("Bearer ")
        for headers in (first, second, other, third)
    ]
    protected = (
        *raw_tokens,
        *provider.issued_identities,
        "test-authorization-code",
        "never-return",
    )
    if any(value in caplog.text for value in protected):
        pytest.fail("Account credential found in captured logs", pytrace=False)


@pytest.fixture
def confirmed_planning_session(
    isolated_test_client: TestClient, provider: Provider, monkeypatch: pytest.MonkeyPatch
) -> tuple[dict[str, str], str, dict[str, str]]:
    """Confirm over HTTP on one device and read through another Apple session."""
    monkeypatch.setenv("FEATURE_ACCOUNT_PROFILE", "true")
    client = isolated_test_client
    first = login(client, provider)
    reader = login(client, provider)["Authorization"].removeprefix("Bearer ")
    proposal = {
        "base_revision": 0,
        "profile": {
            "sex": "female",
            "age": 39,
            "age_observed_on": "2020-01-01",
            "height_cm": 166.5,
            "weight_kg": 81.9,
            "units": "metric",
            "activity": "moderate",
            "goal": "maintain",
        },
        "new_goal": {
            "code": "meal_planning",
            "starts_on": "2020-01-01",
            "ends_before": "2099-01-01",
        },
        "grant": "planning_prompts",
    }
    preview = checked(client.post(ROOT + "/preview", headers=first, json=proposal))
    assert build_account_planning_context(token=reader).model_dump() == {"reason": "no_goal"}
    operation = {"operation_id": uuid4().hex, "preview_ref": string_field(preview, "preview_ref")}
    result = checked(client.post(ROOT + "/confirm", headers=first, json=operation))
    confirmed = ProfileConfirmation.model_validate(result)
    coaching = confirmed.current.coaching
    assert coaching is not None and coaching.permission is not None
    active = build_account_planning_context(token=reader)
    assert isinstance(active, AccountPlanningGoal)
    assert active.revision == confirmed.accepted_revision == confirmed.current.revision == 1
    assert active.goal.goal_version_ref == coaching.version_ref
    assert active.permission_ref == coaching.permission.permission_ref
    assert active.purpose == coaching.permission.purpose == "planning_prompts"
    assert active.notice_version == coaching.permission.notice_version
    assert active.starts_on == coaching.goal.starts_on
    assert active.ends_before == coaching.goal.ends_before
    return first, reader, operation


@pytest.mark.parametrize(
    ("action", "reason"), (("pause", "paused"), ("revoke_permission", "no_permission"))
)
def test_planning_consent_is_rechecked_across_apple_sessions(
    isolated_test_client: TestClient,
    confirmed_planning_session: tuple[dict[str, str], str, dict[str, str]],
    monkeypatch: pytest.MonkeyPatch,
    action: str,
    reason: str,
) -> None:
    first, reader, operation = confirmed_planning_session
    active = build_account_planning_context(token=reader)
    assert isinstance(active, AccountPlanningGoal)
    assert active.revision == 1 and active.purpose == "planning_prompts"
    with pytest.raises(ValidationError, match="active goal and valid period"):
        AccountPlanningGoal.model_validate({**active.model_dump(), "ends_before": active.starts_on})

    restriction = {
        "base_revision": active.revision,
        "action": action,
        "goal_version_ref": active.goal.goal_version_ref,
    }
    if action == "revoke_permission":
        restriction["permission_ref"] = active.permission_ref
    client = isolated_test_client
    changed = checked(client.post(ROOT + "/restrict", headers=first, json=restriction))
    assert changed["revision"] == 2
    checked(client.post(ROOT + "/confirm", headers=first, json=operation))
    assert build_account_planning_context(token=reader).model_dump() == {"reason": reason}
    monkeypatch.setenv("FEATURE_ACCOUNT_PROFILE", "false")
    assert build_account_planning_context(token=reader).model_dump() == {"reason": "disabled"}


@pytest.mark.parametrize("broken", ("grant_timestamp", "goal_reference"))
def test_planning_session_rejects_inconsistent_authority(
    confirmed_planning_session: tuple[dict[str, str], str, dict[str, str]], broken: str
) -> None:
    _, reader, _ = confirmed_planning_session
    with db.get_session_factory().begin() as session:
        goal = session.scalars(select(AccountProfileGoal)).one()
        if broken == "grant_timestamp":
            goal.granted_at = None
        else:
            goal.goal_ref = "invalid reference"
    with pytest.raises(auth.AccountUnavailable):
        build_account_planning_context(token=reader)


def test_free_bmi_and_account_access_do_not_grant_paid_authority(
    isolated_test_client: TestClient, provider: Provider
) -> None:
    client = isolated_test_client
    bmi = client.post(
        "/api/v1/bmi/calculate",
        headers={},
        json={
            "weight_kg": 70.0,
            "height_cm": 170.0,
            "age": 30,
            "gender": "male",
            "pregnant": "no",
            "athlete": "no",
            "lang": "en",
        },
    )
    assert bmi.status_code == 200
    assert bmi.headers["content-type"].startswith("application/json")
    assert bmi.json()["bmi"] > 0
    with db.get_session_factory()() as session:
        assert session.scalar(select(func.count()).select_from(User)) == 0

    bearer = login(client, provider)
    checked(client.get(ME, headers=bearer))
    assert client.get("/api/v1/vip/health", headers=bearer).status_code in {401, 403}
    status = client.get("/api/v1/pro/payments/ru-by/reconcile/synthetic", headers=bearer)
    assert status.status_code == 401
    assert provider.calls == 2
    with db.get_session_factory()() as session:
        # No consent ledger exists in this server scope. Check the entire
        # non-account model inventory for unintended side effects.
        tables = db.load_canonical_orm_metadata().sorted_tables
        for table in tables:
            if table.name not in {
                "users",
                "account_owners",
                "account_identities",
                "account_sessions",
            }:
                assert session.scalar(select(func.count()).select_from(table)) == 0, table.name


def test_replay_failure_and_binding_reassignment(
    isolated_test_client: TestClient, provider: Provider
) -> None:
    client = isolated_test_client
    payload = make_payload(client, provider)
    provider.response = provider.sign("wrong")
    checked(client.post(EXCHANGE, json=payload), 401)
    checked(client.post(EXCHANGE, json=payload), 401)
    assert provider.calls == 2
    a, b = login(client, provider), login(client, provider, "owner-b")
    owner_b = auth.authenticated(b["Authorization"][7:]).user_id
    owner_a = auth.authenticated(a["Authorization"][7:]).user_id
    with db.get_session_factory().begin() as session:
        binding = session.scalars(
            select(AccountIdentity).where(AccountIdentity.user_id == owner_a)
        ).one()
        digest = binding.subject_digest
        binding.user_id = owner_b
    checked(client.get(ME, headers=a), 401)
    checked(client.get(ME, headers=b))
    with db.get_session_factory().begin() as session:
        restored_binding = session.get(AccountIdentity, digest)
        assert restored_binding is not None
        restored_binding.user_id = owner_a
    checked(client.get(ME, headers=a), 401)
    checked(client.get(ME, headers=b))


def test_credential_conflicts_off_switch_and_store_failure(
    isolated_test_client: TestClient,
    provider: Provider,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = isolated_test_client
    headers = login(client, provider)
    checked(client.get(ME), 401)
    checked(client.get(ME, headers=API_KEY_HEADERS), 401)
    checked(client.get(ME, headers=list(headers.items()) * 2), 401)
    checked(client.get(ME, headers={**headers, **API_KEY_HEADERS}), 401)
    checked(client.get(ME, headers={**headers, "Cookie": "session=opaque"}), 401)
    checked(client.get(ME + "?user_id=2", headers=headers), 401)
    checked(client.post(START, headers=headers), 401)
    monkeypatch.setenv(FLAG, "false")
    checked(client.post(START), 403)
    checked(client.get(ME, headers=headers), 403)
    checked(client.post(LOGOUT, headers=headers), 204)
    monkeypatch.setenv(FLAG, "true")
    checked(client.get(ME, headers=headers), 401)
    with monkeypatch.context() as patch:
        patch.setattr(db_fallback, "is_fallback_active", lambda: True)
        checked(client.post(START), 503)
    with monkeypatch.context() as patch:
        patch.setattr(
            db,
            "get_session_factory",
            lambda: (_ for _ in ()).throw(OperationalError("db", {}, Exception())),
        )
        checked(client.post(START), 503)
    with monkeypatch.context() as patch:
        patch.setattr(auth, "is_production_like_env", lambda: True)
        checked(client.post(START), 503)
    monkeypatch.delenv("ACCOUNT_APPLE_CLIENT_SECRET")
    checked(client.post(START), 503)


def test_exchange_validation_redacts_inputs(
    isolated_test_client: TestClient, provider: Provider
) -> None:
    client = isolated_test_client
    payload = make_payload(client, provider)
    encoded = json.dumps(payload)
    for content in (
        json.dumps({**payload, "extra": "sensitive"}),
        json.dumps([payload]),
        encoded[:-1],
        encoded + " " * 16384,
    ):
        response = client.post(
            EXCHANGE, content=content, headers={"Content-Type": "application/json"}
        )
        checked(response, 422)
        if any(value in response.text for value in (*payload.values(), "sensitive")):
            pytest.fail("Invalid exchange echoed sensitive input", pytrace=False)
    checked(client.post(EXCHANGE, content=encoded, headers={"Content-Type": "text/plain"}), 422)
    assert not provider.calls
    checked(client.post(EXCHANGE, json=payload))


def test_provider_failures(
    isolated_test_client: TestClient, provider: Provider, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = isolated_test_client
    for mode in (
        "timeout",
        "redirect",
        "oversized",
        "missing",
        "denied",
        "configuration",
        "malformed",
        "bad_json",
        "no_token",
    ):
        monkeypatch.setattr(apple, "_PUBLIC_KEYS", apple.ApplePublicKeys())
        provider.failure = mode
        payload = make_payload(client, provider)
        checked(client.post(EXCHANGE, json=payload), 401 if mode == "denied" else 503)
        checked(client.post(EXCHANGE, json=payload), 401)
    provider.failure = ""
    challenge = checked(client.post(START))
    payload = {
        "code": "code",
        "state": string_field(challenge, "state"),
        "identity_token": provider.sign(string_field(challenge, "nonce")),
    }
    provider.response = provider.sign(string_field(challenge, "nonce"), "another-subject")
    checked(client.post(EXCHANGE, json=payload), 401)
    payload = make_payload(client, provider)
    payload["identity_token"] = provider.response.rsplit(".", 1)[0] + "." + _encoded(bytes(256))
    checked(client.post(EXCHANGE, json=payload), 401)
    assert provider.calls == 15
    payload = make_payload(client, provider)
    payload["identity_token"] = "malformed"
    before = provider.calls
    checked(client.post(EXCHANGE, json=payload), 401)
    assert provider.calls == before
    with db.get_session_factory()() as session:
        for model in (User, AccountOwner, AccountIdentity, AccountSession, AccountAttempt):
            assert session.scalar(select(func.count()).select_from(model)) == 0


@pytest.mark.parametrize(
    "changes",
    [
        {"iss": "other"},
        {"aud": ["native.app"]},
        {"exp": 0},
        {"sub": ""},
        {"iat": True},
        {"iat": int(time.time()) + 100000},
        {"nbf": "today"},
        {"nonce": "different"},
    ],
)
def test_signed_invalid_claims(provider: Provider, changes: dict[str, object]) -> None:
    with pytest.raises(apple.InvalidLogin):
        apple._verify(
            apple._parse(provider.sign("nonce", changes=changes)),
            [provider.jwk()],
            "native.app",
            "nonce",
        )


def test_strict_apple_profile(provider: Provider) -> None:
    token = provider.sign("nonce")
    key = provider.jwk()
    for keys in ([], [key, key], [{**key, "use": "enc"}], [{**key, "n": "AQAB"}]):
        with pytest.raises(apple.InvalidLogin):
            apple._verify(apple._parse(token), list(keys), "native.app", "nonce")
    for header in (
        b'{"kid":"current","alg":"none"}',
        b'{"kid":"current","kid":"current","alg":"RS256"}',
        b"[]",
    ):
        with pytest.raises((ValueError, apple.InvalidLogin)):
            apple._parse(provider.sign("nonce", header=header))
    for raw in (None, "!", "AB"):
        with pytest.raises(ValueError):
            apple._decode(raw)
    with pytest.raises(apple.InvalidLogin):
        apple._parse(None)


def test_failed_issue_and_expiration_boundaries(
    isolated_sqlite_database: Path,
    provider: Provider,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = 100
    monkeypatch.setattr(auth, "_now", lambda: now)
    client = apple.configured_client()
    expired = auth.start(client)
    now = expired.expires_at
    with pytest.raises(apple.InvalidLogin):
        auth.consume(client, expired.state)
    attempt = auth.consume(client, auth.start(client).state)
    now = attempt.expires_at
    with pytest.raises(apple.InvalidLogin):
        auth.issue("a" * 64, attempt)
    with db.get_session_factory()() as session:
        assert session.scalar(select(func.count()).select_from(User)) == 0
        assert session.scalar(select(func.count()).select_from(AccountIdentity)) == 0
    issued = auth.issue("b" * 64, auth.consume(client, auth.start(client).state))
    now += auth.IDLE_SECONDS
    with pytest.raises(apple.InvalidLogin):
        auth.authenticated(issued.access_token)
    with db.get_session_factory().begin() as session:
        record = session.scalars(select(AccountSession)).one()
        record.idle_until = issued.expires_at + 1
    now = issued.expires_at
    with pytest.raises(apple.InvalidLogin):
        auth.authenticated(issued.access_token)
    auth.start(client)
    with db.get_session_factory()() as session:
        assert session.scalar(select(func.count()).select_from(AccountSession)) == 0
    with pytest.raises(IntegrityError), db.get_session_factory().begin() as session:
        session.add(User(name="no email"))


def test_bounded_login_returns_private_429(tmp_path: Path) -> None:
    """Observe real decorators and middleware at their import-time configuration."""
    env = {
        "PATH": os.environ["PATH"],
        "HOME": str(tmp_path),
        "APP_ENV": "test",
        "TESTING": "true",
        "SERVER_SALT": "account-gate-test-salt-with-2-classes",
        "RATE_LIMITING_IN_TESTS": "true",
        "RATE_LIMIT_APPLE_VERIFY": "2/minute",
        "DATABASE_URL": f"sqlite:///{tmp_path / 'limited.sqlite3'}",
        FLAG: "true",
        DRAINED: "true",
        "ACCOUNT_APPLE_TEAM_ID": "team",
        "ACCOUNT_APPLE_CLIENT_ID": "native.app",
        "ACCOUNT_APPLE_CLIENT_SECRET": secrets.token_urlsafe(32),
    }
    source = """
        from tests._client import open_test_client
        from app.main import app, ensure_canonical_app_bootstrap
        from app.effective_routes import route_ownership_counts
        from app.routers import account
        from app.security import account_session as auth
        from app.services import apple_sign_in as apple
        from core import db
        db.init_db()
        ensure_canonical_app_bootstrap(app)
        ensure_canonical_app_bootstrap(app)
        for method, path, endpoint in (
            ("POST", "/api/v1/auth/apple/start", account.start_login),
            ("POST", "/api/v1/auth/apple/exchange", account.exchange_login),
            ("POST", "/api/v1/auth/logout", account.logout),
            ("GET", "/api/v1/account/me", account.read_self),
        ):
            assert route_ownership_counts(app.routes, path, method, endpoint) == (1, 0)
        with open_test_client() as client:
            for expected in (200, 200, 429):
                result = client.post("/api/v1/auth/apple/start")
                assert result.status_code == expected, result.status_code
                assert result.headers["cache-control"] == "no-store"
                if expected == 429:
                    assert result.headers["retry-after"] == "60"
            exchange = "/api/v1/auth/apple/exchange"
            for _ in range(2):
                assert client.post(exchange, json={}).status_code == 422
            service = apple.configured_client()
            challenge = auth.start(service)
            blocked = client.post(exchange, json={
                "state": challenge.state, "code": "example", "identity_token": "synthetic"
            })
            assert blocked.status_code == 429
            assert blocked.headers["cache-control"] == "no-store"
            assert auth.consume(service, challenge.state).nonce == challenge.nonce
    """
    completed = subprocess.run(
        [sys.executable, "-c", textwrap.dedent(source)],
        env=env,
        timeout=90,
        cwd=Path(__file__).resolve().parents[2],
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr[-3000:]


def test_session_insert_failure_rolls_back_owner_and_binding(
    isolated_test_client: TestClient,
    provider: Provider,
) -> None:
    with db.get_session_factory().begin() as session:
        session.execute(
            text(
                "CREATE TRIGGER reject_session BEFORE INSERT ON account_sessions "
                "BEGIN SELECT RAISE(ABORT, 'synthetic failure'); END"
            )
        )
    payload = make_payload(isolated_test_client, provider)
    checked(isolated_test_client.post(EXCHANGE, json=payload), 503)
    checked(isolated_test_client.post(EXCHANGE, json=payload), 401)
    with db.get_session_factory()() as session:
        for model in (User, AccountOwner, AccountIdentity, AccountSession):
            assert session.scalar(select(func.count()).select_from(model)) == 0


def test_account_session_contract_and_authenticated_owner_pair() -> None:
    from tests.security._api_authz_contracts import (
        API_AUTHZ_CONTRACTS,
        OwnershipPolicy,
        PrincipalSource,
    )

    owners = [
        contract
        for contract in API_AUTHZ_CONTRACTS
        if contract.principal_source == PrincipalSource.ACCOUNT_SESSION
    ]
    assert {contract.key for contract in owners} == {
        ("GET", ME),
        ("POST", LOGOUT),
        ("GET", ROOT),
        ("POST", ROOT + "/preview"),
        ("POST", ROOT + "/confirm"),
        ("POST", ROOT + "/restrict"),
    }
    assert all(c.ownership_policy == OwnershipPolicy.AUTHENTICATED_SUBJECT for c in owners)


def test_no_issuance_without_reader_drain_confirmation(
    isolated_test_client: TestClient, provider: Provider, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = isolated_test_client
    first = login(client, provider)
    payload = make_payload(client, provider, "unregistered")
    monkeypatch.delenv(DRAINED)
    checked(client.post(START), 403)
    checked(client.post(EXCHANGE, json=payload), 403)
    checked(client.post(LOGOUT, headers=first), 204)
    assert provider.calls == 2
    with db.get_session_factory()() as session:
        assert session.scalar(select(func.count()).select_from(AccountOwner)) == 1
        assert session.scalar(select(func.count()).select_from(AccountSession)) == 0


def test_identity_is_independent_of_email_and_native_contacts_stay_isolated(
    isolated_test_client: TestClient, provider: Provider
) -> None:
    from core.compliance.dsar_service import export_direct_user_artifacts

    client = isolated_test_client
    a = login(client, provider, email="shared@example.com")
    moved = login(client, provider, email="relay@example.com")
    b = login(client, provider, "owner-b", email="shared@example.com")
    first = checked(client.get(ME, headers=a))
    assert checked(client.get(ME, headers=moved)) == first
    assert checked(client.get(ME, headers=b)) != first
    uid = auth.authenticated(a["Authorization"][7:]).user_id
    with db.get_session_factory().begin() as session:
        record = session.get(User, uid)
        assert record is not None and record.email is None and record.name is None
        record.name, record.email = "Native", "address@example.com"
    with db.get_session_factory()() as session:
        with pytest.raises(ValueError, match="verified account ownership"):
            export_direct_user_artifacts(session=session, user_id=uid)
    response = client.get("/api/v1/users", headers=API_KEY_HEADERS)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/json")
    assert response.json() == []
    assert client.get(f"/api/v1/users/{uid}", headers=API_KEY_HEADERS).status_code == 404
    assert client.delete(f"/api/v1/users/{uid}", headers=API_KEY_HEADERS).status_code == 204
    with db.get_session_factory()() as session:
        assert session.get(User, uid) is not None


def test_numeric_support_helpers_reject_native_ownership_before_setting_rls(
    isolated_test_client: TestClient, provider: Provider
) -> None:
    from core.compliance import dsar_service

    headers = login(isolated_test_client, provider)
    native_id = auth.authenticated(headers["Authorization"][7:]).user_id
    factory = db.get_session_factory()
    with factory.begin() as session:
        legacy = User(name="Legacy", email="legacy-support@example.com")
        session.add(legacy)
        session.flush()
        legacy_id = legacy.id

    with (
        factory() as session,
        patch.object(
            dsar_service, "apply_user_rls_context", wraps=dsar_service.apply_user_rls_context
        ) as apply_context,
    ):
        for helper in (
            dsar_service.export_direct_user_artifacts,
            dsar_service.build_direct_user_deletion_plan,
            dsar_service.delete_direct_user_artifacts,
        ):
            with pytest.raises(ValueError, match="verified account ownership"):
                helper(session=session, user_id=native_id)
        apply_context.assert_not_called()
        exported = dsar_service.export_direct_user_artifacts(session=session, user_id=legacy_id)
        assert exported["user_id"] == legacy_id
        apply_context.assert_called_once_with(session, user_id=legacy_id)


def test_binding_reactivation_cannot_revive_old_sessions(
    isolated_test_client: TestClient, provider: Provider
) -> None:
    client = isolated_test_client
    devices = [login(client, provider) for _ in range(2)]
    for status in ("revoked", "active"):
        with db.get_session_factory().begin() as session:
            binding = session.scalars(select(AccountIdentity)).one()
            assert binding.changed_at is not None
            binding.status = status
        for headers in devices:
            checked(client.get(ME, headers=headers), 401)
    checked(client.get(ME, headers=login(client, provider)))


def test_login_rejects_bodies_and_duplicates_before_consumption(
    isolated_test_client: TestClient, provider: Provider
) -> None:
    client = isolated_test_client
    checked(client.post(START, content=b"unexpected"), 422)
    checked(client.post(START, content=iter([b"a", b"b"])), 422)
    with db.get_session_factory()() as session:
        assert session.scalar(select(func.count()).select_from(AccountAttempt)) == 0
    payload = make_payload(client, provider)
    for key, value in payload.items():
        # Both first-wins and last-wins decoding would yield a valid request.
        duplicate = json.dumps({key: value})[:-1] + "," + json.dumps(payload)[1:]
        response = client.post(
            EXCHANGE, content=duplicate, headers={"Content-Type": "application/json"}
        )
        checked(response, 422)
        if value in response.text:
            pytest.fail("Duplicate field value echoed in validation response", pytrace=False)
    assert not provider.calls
    checked(client.post(EXCHANGE, json=payload))


def test_account_telemetry_never_previews_credentials_or_stores_artifacts(
    app: FastAPI,
    isolated_test_client: TestClient,
    provider: Provider,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.middleware import request_telemetry as telemetry

    client = isolated_test_client
    vault = tmp_path / "vault"
    monkeypatch.setenv("TELEMETRY_VAULT_DIR", str(vault))
    monkeypatch.setenv("TELEMETRY_VAULT_KEY", base64.b64encode(secrets.token_bytes(32)).decode())
    recorder = telemetry.InMemorySpanRecorder(16)
    for attr, value in (
        ("request_telemetry_recorder", recorder),
        ("request_telemetry_sampler", telemetry.DeterministicHashSampler(rate=1)),
        ("request_telemetry_reservoir", telemetry.HourlyReservoir(n=16)),
    ):
        monkeypatch.setattr(app.state, attr, value, raising=False)
    assert client.get("/health").status_code == 200
    assert recorder.snapshot()[-1]["attributes"]["pp.full_capture"]
    artifacts = set(vault.rglob("*.bin"))
    assert len(artifacts) == 1
    with (
        patch.object(telemetry, "store_capture_artifact") as store,
        patch.object(
            telemetry,
            "_clone_request_with_preview_buffer",
            wraps=telemetry._clone_request_with_preview_buffer,
        ) as preview,
    ):
        credentials = login(client, provider)
        checked(client.get(ME, headers=credentials))
        checked(client.get(ME + "?user_id=synthetic-value", headers=credentials), 401)
        checked(client.post(EXCHANGE, json={"code": "sensitive-code"}), 422)
        checked(client.post(LOGOUT, headers=credentials), 204)
        store.assert_not_called()
        preview.assert_not_called()
    assert set(vault.rglob("*.bin")) == artifacts
    spans = recorder.snapshot()[1:]
    assert len(spans) == 6
    for span in spans:
        assert span["attributes"]["pp.full_capture"] is False
        assert span["attributes"]["pp.full_capture_requested"] is False
    for private_value in (
        "synthetic-value",
        "sensitive-code",
        "test-authorization-code",
        provider.response,
        credentials["Authorization"][7:],
    ):
        assert private_value not in str(spans)


def test_expired_cleanup_is_bounded(
    isolated_sqlite_database: Path,
    provider: Provider,
) -> None:
    with db.get_session_factory().begin() as session:
        for i in range(auth.CLEANUP_BATCH_SIZE + 5):
            session.add(
                AccountAttempt(state_digest=str(i), client_scope="scope", nonce="n", expires_at=0)
            )
    auth.start(apple.configured_client())
    with db.get_session_factory()() as session:
        assert (
            session.scalar(
                select(func.count())
                .select_from(AccountAttempt)
                .where(AccountAttempt.expires_at == 0)
            )
            == 5
        )


def test_sqlite_simultaneous_first_login(
    isolated_sqlite_database: Path, provider: Provider, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine = create_engine(
        f"sqlite:///{isolated_sqlite_database}",
        poolclass=NullPool,
        connect_args={"check_same_thread": False},
    )
    factory = sessionmaker(engine)
    monkeypatch.setattr(db, "get_session_factory", lambda: factory)
    barrier = Barrier(2, timeout=10)
    client = apple.configured_client()
    attempts = [auth.consume(client, auth.start(client).state) for _ in range(2)]
    subject = sha256(uuid4().bytes).hexdigest()

    def first_login(index: int) -> str:
        barrier.wait()
        return auth.issue(subject, attempts[index]).access_token

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            tokens = list(pool.map(first_login, range(2)))
        assert len(set(tokens)) == 2
        assert len({auth.authenticated(token).account_ref for token in tokens}) == 1
        with factory() as session:
            for model in (User, AccountOwner, AccountIdentity):
                assert session.scalar(select(func.count()).select_from(model)) == 1
    finally:
        engine.dispose()


def test_expired_and_revoked_tokens_do_not_return_after_process_restart(
    isolated_sqlite_database: Path, provider: Provider
) -> None:
    client = apple.configured_client()
    tokens = [
        auth.issue("b" * 64, auth.consume(client, auth.start(client).state)).access_token
        for _ in range(3)
    ]
    auth.logout(tokens[0])
    with db.get_session_factory().begin() as session:
        expired = session.get(AccountSession, sha256(tokens[1].encode()).hexdigest())
        assert expired
        expired.expires_at = 0
    env = {
        "PATH": os.environ["PATH"],
        "HOME": str(isolated_sqlite_database.parent),
        "APP_ENV": "test",
        "TESTING": "true",
        "DATABASE_URL": f"sqlite:///{isolated_sqlite_database}",
        FLAG: "true",
    }
    source = """
        import json
        import sys
        from core import db
        from app.security import account_session as auth
        from app.services.apple_sign_in import InvalidLogin
        db.init_db()
        revoked, expired, valid = json.load(sys.stdin)
        for credential in (revoked, expired):
            try:
                auth.authenticated(credential)
            except InvalidLogin:
                continue
            raise AssertionError("invalid session accepted")
        assert auth.authenticated(valid).user_id
    """
    result = subprocess.run(
        [sys.executable, "-c", textwrap.dedent(source)],
        input=json.dumps(tokens),
        env=env,
        text=True,
        capture_output=True,
        timeout=90,
        cwd=Path(__file__).resolve().parents[2],
        check=False,
    )
    assert result.returncode == 0, result.stderr[-1500:]


def test_apple_public_key_rotation_cooldown_and_budget(
    isolated_test_client: TestClient, provider: Provider, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = isolated_test_client
    now = 100.0
    monkeypatch.setattr(apple, "monotonic", lambda: now)
    slots = BoundedSemaphore(1)
    monkeypatch.setattr(apple, "_UPSTREAM_SLOTS", slots)
    with slots:
        checked(client.post(EXCHANGE, json=make_payload(client, provider)), 503)
    malformed = make_payload(client, provider)
    malformed["identity_token"] = "not-a-token"
    checked(client.post(EXCHANGE, json=malformed), 401)
    assert not provider.calls
    login(client, provider)
    login(client, provider)
    assert provider.calls == 3  # One public key fetch, two exchanges.

    def unknown_key() -> None:
        challenge = checked(client.post(START))
        nonce = string_field(challenge, "nonce")
        provider.response = provider.sign(nonce)
        token = provider.sign(nonce, header=b'{"kid":"unknown","alg":"RS256"}')
        # With that key ID admitted, the same signature and challenge must pass.
        matching_key = {**provider.jwk(), "kid": "unknown"}
        assert apple._verify(apple._parse(token), [matching_key], "native.app", nonce) == "owner-a"
        payload = {
            "state": string_field(challenge, "state"),
            "code": "test-authorization-code",
            "identity_token": token,
        }
        checked(client.post(EXCHANGE, json=payload), 401)

    unknown_key()
    assert provider.calls == 3
    now += apple._REFRESH_COOLDOWN
    unknown_key()
    unknown_key()
    assert provider.calls == 4
    now += apple._KEY_TTL
    provider.failure = "timeout"
    for _ in range(2):
        checked(client.post(EXCHANGE, json=make_payload(client, provider)), 503)
    assert provider.calls == 5
    provider.failure = ""
    now += apple._REFRESH_COOLDOWN
    login(client, provider)
    assert provider.calls == 7


@pytest.mark.parametrize("failed", [False, True])
def test_concurrent_key_refresh_is_single_flight(
    failed: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def run() -> None:
        entered = asyncio.Event()
        release = asyncio.Event()
        calls = 0

        async def fetch(http: httpx.AsyncClient, path: str) -> dict[str, object]:
            nonlocal calls
            calls += 1
            assert path == "/auth/keys"
            entered.set()
            await release.wait()
            if failed:
                raise apple.AppleUnavailable
            return {"keys": [{"kid": "new"}]}

        monkeypatch.setattr(apple, "_fetch", fetch)
        cache = apple.ApplePublicKeys()
        async with asyncio.timeout(3), httpx.AsyncClient(trust_env=False) as http:

            async def read_keys(*, follower: bool) -> list[object] | None:
                if follower:
                    # The leader cannot resume until this caller yields in get().
                    release.set()
                if failed:
                    with pytest.raises(apple.AppleUnavailable):
                        await cache.get(http, "new")
                    return None
                return await cache.get(http, "new")

            async with asyncio.TaskGroup() as group:
                first = group.create_task(read_keys(follower=False))
                await entered.wait()
                second = group.create_task(read_keys(follower=True))
            assert calls == 1
            expected = None if failed else [{"kid": "new"}]
            assert first.result() == second.result() == expected

    asyncio.run(run())
