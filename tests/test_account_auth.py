"""SEC-AUTH and AC-02A integration with synthetic accounts and in-memory Apple transport."""

from __future__ import annotations

import asyncio
import base64
import json
import math
import os
import secrets
import sqlite3
import subprocess
import sys
import textwrap
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
from pathlib import Path
from threading import Barrier, BoundedSemaphore
from typing import TYPE_CHECKING, Any, NoReturn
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
from sqlalchemy import create_engine, delete, func, select, text
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.exc import IntegrityError, OperationalError, ProgrammingError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool

from app.schemas.account_profile import (
    CoachingGoal,
    ConfirmRequest,
    GoalVersion,
    NutritionProfile,
    PreviewRequest,
    ProfileConfirmation,
    ProfileEdit,
    ProfilePreview,
    ProfileRead,
    ProfileState,
    RestrictRequest,
)
from app.security import account_session as auth
from app.services import account_profile as profiles
from app.services import apple_sign_in as apple
from app.services.account_profile import (
    ProfileConflict,
    confirm_profile,
    prepare_profile,
    restrict_profile,
)
from app.services.apple_sign_in import AppleClient, InvalidLogin
from core import db, db_fallback
from core.db_rls import apply_user_rls_context
from core.models import (
    AccountAttempt,
    AccountIdentity,
    AccountOwner,
    AccountProfile,
    AccountProfileGoal,
    AccountProfilePreview,
    AccountProfileReceipt,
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
    response: str = ""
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
    assert first != second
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
        assert (
            first["Authorization"][7:]
            not in session.scalars(select(AccountSession.token_digest)).all()
        )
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
    for sensitive in (
        provider.response,
        first["Authorization"],
        "test-authorization-code",
        "never-return",
    ):
        assert sensitive not in caplog.text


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
    for content in (
        b'{"code":"sensitive","extra":"x","state":"invalid"}',
        b'{"code":"sensitive","code":"x","state":"invalid"}',
        b'["sensitive"]',
        b'{"code":"sensitive"',
        b"sensitive" * 3000,
    ):
        response = client.post(
            EXCHANGE, content=content, headers={"Content-Type": "application/json"}
        )
        checked(response, 422)
        assert "sensitive" not in response.text
    payload = make_payload(client, provider)
    encoded = json.dumps(payload)
    checked(client.post(EXCHANGE, content=encoded, headers={"Content-Type": "text/plain"}), 422)
    checked(client.post(EXCHANGE, json={**payload, "extra": "sensitive"}), 422)
    checked(
        client.post(
            EXCHANGE,
            content=encoded + " " * 16384,
            headers={"Content-Type": "application/json"},
        ),
        422,
    )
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
        cwd=Path(__file__).resolve().parents[1],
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


def test_sqlite_migration_preserves_legacy_child_and_refuses_unsafe_downgrade(
    tmp_path: Path,
) -> None:
    from alembic.config import Config
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    from alembic.script import ScriptDirectory

    scripts = ScriptDirectory.from_config(
        Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    )
    first = scripts.get_revision("202501010001")
    events = scripts.get_revision("202512220001")
    revision = scripts.get_revision("202612190001")
    assert first and events and revision
    engine = create_engine(
        f"sqlite:///{tmp_path / 'upgrade.sqlite3'}",
        poolclass=NullPool,
        connect_args={"check_same_thread": False},
    )
    try:
        with engine.begin() as conn, Operations.context(MigrationContext.configure(conn)):
            conn.exec_driver_sql("PRAGMA foreign_keys=ON")
            with pytest.raises(RuntimeError, match="dedicated SQLite"):
                revision.module.upgrade()
            conn.exec_driver_sql("PRAGMA foreign_keys=OFF")
            first.module.upgrade()
            events.module.upgrade()
            conn.exec_driver_sql(
                "INSERT INTO users (id, email, name) VALUES (12, 'one@example.com', 'One')"
            )
            conn.exec_driver_sql(
                "INSERT INTO nutrition_events (subject_id, day, source, event_type) VALUES (12, '2026-01-01', 'manual', 'test')"
            )
            revision.module.upgrade()
            revision.module.downgrade()
            revision.module.upgrade()
            assert (
                conn.exec_driver_sql("SELECT subject_id FROM nutrition_events").scalar_one() == 12
            )
            assert conn.exec_driver_sql("SELECT name FROM users WHERE id=12").scalar_one() == "One"
            assert not conn.exec_driver_sql("PRAGMA foreign_key_check").all()
            conn.exec_driver_sql("INSERT INTO users(id) VALUES (13)")
            conn.exec_driver_sql(
                "INSERT INTO account_owners(user_id,account_ref) VALUES (13, 'registered')"
            )
            with pytest.raises(RuntimeError, match="Cannot downgrade"):
                revision.module.downgrade()
    finally:
        engine.dispose()


def require_feature(feature_key: str, reason: str) -> NoReturn:
    """Keep offline jobs deterministic without touching a default application database."""
    raise pytest.skip.Exception(f"feature_disabled:{feature_key} {reason}")


def test_real_postgres_first_login_atomic_consumption_and_reused_connection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    url = os.getenv("SEC_AUTH_TEST_DATABASE_URL")
    if not url:
        require_feature(
            "sec_auth_postgres", "set SEC_AUTH_TEST_DATABASE_URL to isolated migrated DB"
        )
    target = make_url(url)
    assert target.drivername == "postgresql+psycopg"
    assert target.database == "sec01" and target.username == "secapp"
    monkeypatch.setenv(FLAG, "true")
    monkeypatch.setenv(DRAINED, "true")
    engine = create_engine(target, pool_size=2, max_overflow=0)
    factory = sessionmaker(engine)
    monkeypatch.setattr(db, "get_session_factory", lambda: factory)
    subject = sha256(uuid4().bytes).hexdigest()
    client = AppleClient("team", "app", uuid4().hex)
    try:
        with engine.connect() as conn:
            assert conn.scalar(
                text(
                    "SELECT NOT rolsuper AND NOT rolbypassrls "
                    "FROM pg_roles WHERE rolname = current_user"
                )
            )
            assert (
                conn.scalar(
                    text(
                        "SELECT count(*) FROM pg_class WHERE relname IN "
                        "('account_identities', 'account_sessions', 'account_owners', 'users') "
                        "AND pg_get_userbyid(relowner) = current_user"
                    )
                )
                == 0
            )
        gate = Barrier(2, timeout=15)
        attempt = auth.start(client)

        def consume_once(_: int) -> bool:
            gate.wait()
            try:
                auth.consume(client, attempt.state)
            except InvalidLogin:
                return False
            return True

        def first_login(_: int) -> str:
            challenge = auth.start(client)
            consumed = auth.consume(client, challenge.state)
            gate.wait()
            return auth.issue(subject, consumed).access_token

        with ThreadPoolExecutor(max_workers=2) as pool:
            assert sorted(pool.map(consume_once, range(2))) == [False, True]
            tokens = list(pool.map(first_login, range(2)))
        assert len(set(tokens)) == 2
        a, b = [auth.authenticated(token) for token in tokens]
        assert a.user_id == b.user_id and a.account_ref == b.account_ref
        assert a.session_digest != b.session_digest
        with engine.connect() as connection:
            # Use the identical PostgreSQL connection across three transactions.
            for owner in (a.user_id, a.user_id + 1, None):
                with factory(bind=connection) as session, session.begin():
                    assert not session.scalar(
                        text("SELECT current_setting('app.current_user_id', true)")
                    )
                    if owner is not None:
                        apply_user_rls_context(session, user_id=owner)
                        assert session.scalar(
                            text("SELECT current_setting('app.current_user_id')")
                        ) == str(owner)
        auth.logout(tokens[0])
        with pytest.raises(InvalidLogin):
            auth.authenticated(tokens[0])
        assert auth.authenticated(tokens[1]) == b
    finally:
        try:
            with factory.begin() as session:
                user_id = session.scalar(
                    select(AccountIdentity.user_id).where(AccountIdentity.subject_digest == subject)
                )
                session.execute(
                    delete(AccountSession).where(AccountSession.subject_digest == subject)
                )
                session.execute(
                    delete(AccountIdentity).where(AccountIdentity.subject_digest == subject)
                )
                if user_id is not None:
                    session.execute(delete(AccountOwner).where(AccountOwner.user_id == user_id))
                    session.execute(
                        delete(User).where(
                            User.id == user_id, User.email.is_(None), User.name.is_(None)
                        )
                    )
        finally:
            engine.dispose()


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
    for field in payload:
        duplicate = '{"' + field + '":"ambiguous",' + json.dumps(payload)[1:]
        checked(
            client.post(EXCHANGE, content=duplicate, headers={"Content-Type": "application/json"}),
            422,
        )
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
        cwd=Path(__file__).resolve().parents[1],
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
        async with httpx.AsyncClient(trust_env=False) as http:
            first = asyncio.create_task(cache.get(http, "new"))
            await asyncio.wait_for(entered.wait(), timeout=3)
            second = asyncio.create_task(cache.get(http, "new"))
            await asyncio.sleep(0)
            release.set()
            results = await asyncio.gather(first, second, return_exceptions=True)
            assert calls == 1
            if failed:
                assert all(isinstance(item, apple.AppleUnavailable) for item in results)
            else:
                assert results == [[{"kid": "new"}], [{"kid": "new"}]]

    asyncio.run(run())


# AC-02A profile, confirmation and privacy contracts.
NOW = datetime(2026, 12, 19, 23, 59, tzinfo=timezone.utc)
PROFILE: dict[str, object] = {
    "sex": "female",
    "age": 39,
    "age_observed_on": "2026-12-01",
    "height_cm": 166.5,
    "weight_kg": 81.9,
    "units": "metric",
    "activity": "moderate",
    "goal": "maintain",
}
GOAL = {"code": "meal_planning", "starts_on": "2026-12-19", "ends_before": "2026-12-20"}
CONFIRM = ConfirmRequest(preview_ref="review-1", operation_id="save-1")


def _preview(state: ProfileState | None, **changes: object) -> ProfilePreview:
    request = PreviewRequest.model_validate(
        {"base_revision": state.revision if state else 0, **changes}
    )
    return prepare_profile(
        state,
        request,
        now=NOW,
        expires_at=NOW + timedelta(minutes=5),
        preview_ref=CONFIRM.preview_ref,
        notice_version="v1",
    )


def _confirm(state: ProfileState | None, preview: ProfilePreview) -> ProfileState:
    return confirm_profile(
        state,
        CONFIRM,
        preview=preview,
        now=NOW,
        notice_version="v1",
        new_goal_ref="goal-2" if state else "goal-1",
        new_permission_ref="grant-2" if state else "grant-1",
    )


@pytest.fixture
def active() -> ProfileState:
    return _confirm(None, _preview(None, profile=PROFILE, new_goal=GOAL, grant="planning_prompts"))


def _restrict(state: ProfileState, action: str) -> ProfileState:
    command = RestrictRequest.model_validate(
        {
            "base_revision": state.revision,
            "action": action,
            "goal_version_ref": "goal-1",
            "permission_ref": "grant-1" if action == "revoke_permission" else None,
        }
    )
    return restrict_profile(state, command)


def test_profile_only_keeps_explicit_choices_and_defensively_copies_flags() -> None:
    flags = ["VEGAN"]
    body = {"base_revision": 0, "profile": {**PROFILE, "diet_flags": flags}}
    decoded = PreviewRequest.model_validate(body)
    raw = PreviewRequest.model_validate_json(json.dumps(body))
    assert decoded == raw
    flags.clear()
    assert decoded.profile and decoded.profile.diet_flags == ("VEGAN",)
    preview = _preview(None, profile=decoded.profile)
    assert ProfilePreview.model_validate_json(preview.model_dump_json()) == preview
    saved = _confirm(None, preview)
    assert saved.revision == 1 and saved.coaching is None
    assert saved.profile.model_dump(mode="json") == {**PROFILE, "diet_flags": ["VEGAN"]}


@pytest.mark.parametrize("field", ["activity", "goal", "height_cm", "weight_kg", "sex", "units"])
def test_create_requires_explicit_profile(field: str) -> None:
    _preview(None, profile=PROFILE)
    with pytest.raises(ValidationError) as error:
        _preview(None, profile={k: v for k, v in PROFILE.items() if k != field})
    assert error.value.errors()[0]["loc"] == (field,)
    assert error.value.errors()[0]["type"] == "missing"


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("sex", "other"),
        ("age", True),
        ("age", 18.0),
        ("age", 17),
        ("age", 101),
        ("age_observed_on", "2026-12-04T00:00:00Z"),
        ("age_observed_on", "private123"),
        ("age_observed_on", "2026-W51-1"),
        ("age_observed_on", 12345),
        ("height_cm", 100),
        ("height_cm", 250),
        ("height_cm", False),
        ("weight_kg", 30),
        ("weight_kg", 300),
        ("weight_kg", 0),
        ("weight_kg", "81.9"),
        ("weight_kg", 81.9999),
        ("weight_kg", 10**500),
        ("weight_kg", math.inf),
        ("weight_kg", math.nan),
        ("activity", "high"),
        ("diet_flags", ["GF", "GF"]),
        ("diet_flags", ["VEGAN", "PALEO"]),
        ("diet_flags", ["unknown"]),
        ("diet_flags", ["GF"] * 11),
        ("account_id", 1),
        ("user_id", 1),
        ("user_confirmed", True),
        ("safe_goal", "meal_planning"),
    ],
)
def test_invalid_profile_field_fails_both_input_paths(field: str, value: object) -> None:
    NutritionProfile.model_validate(PROFILE)
    body = {**PROFILE, field: value}
    for raw in [True, False]:
        with pytest.raises(ValidationError) as exc:
            if raw:
                NutritionProfile.model_validate_json(json.dumps(body))
            else:
                NutritionProfile.model_validate(body)
        assert exc.value.errors()[0]["loc"][0] == field
        assert "private123" not in str(exc.value)


@pytest.mark.parametrize("value", ["id\n", " ", "", "id/id", "a" * 129, 1])
def test_confirmation_ids_are_bounded(value: object) -> None:
    body = {**CONFIRM.model_dump(), "preview_ref": value}
    with pytest.raises(ValidationError, match="preview_ref"):
        ConfirmRequest.model_validate_json(json.dumps(body))
    with pytest.raises(ValidationError, match="preview_ref"):
        ConfirmRequest.model_validate(body)


def test_untrusted_fields_are_rejected_at_every_level() -> None:
    valid = {"base_revision": 0, "profile": PROFILE, "new_goal": GOAL}
    assert PreviewRequest.model_validate(valid).new_goal == CoachingGoal.model_validate(GOAL)
    for field in ("status", "source", "goal_version_ref", "account_id", "user_confirmed"):
        with pytest.raises(ValidationError, match="extra_forbidden"):
            PreviewRequest.model_validate({**valid, "new_goal": {**GOAL, field: "active"}})
    with pytest.raises(ValidationError, match="extra_forbidden"):
        ConfirmRequest.model_validate({**CONFIRM.model_dump(), "profile": PROFILE})
    with pytest.raises(ValidationError, match="extra_forbidden"):
        PreviewRequest.model_validate({**valid, "user_id": 42})
    with pytest.raises(ValidationError, match="base_revision"):
        PreviewRequest.model_validate({**valid, "base_revision": False})


def test_saved_revision_cannot_reuse_empty_account_revision(active: ProfileState) -> None:
    with pytest.raises(ValidationError, match="revision"):
        ProfileState(revision=0, profile=active.profile)


def test_partial_edits_keep_observations_and_distinguish_clear_from_empty(
    active: ProfileState,
) -> None:
    first = _confirm(active, _preview(active, profile={"diet_flags": ["DAIRY_FREE"]}))
    preview = _preview(first, profile={"units": "imperial"})
    assert first.profile.units == "metric" and first.revision == 2
    assert preview.profile.weight_kg == 81.9 and preview.profile.height_cm == 166.5
    assert preview.profile.age_observed_on == date(2026, 12, 1)
    assert preview.profile.diet_flags == ("DAIRY_FREE",)
    second = _confirm(first, preview)
    assert second.coaching == active.coaching and second.revision == 3
    assert _preview(second, profile={"diet_flags": None}).profile.diet_flags is None
    assert _preview(second, profile={"diet_flags": []}).profile.diet_flags == ()
    assert _preview(second, profile={"units": "metric"}).profile == first.profile
    changed = _preview(second, profile={"age": 40, "age_observed_on": "2026-12-19"})
    assert changed.profile.age == 40 and changed.profile.age_observed_on == NOW.date()


@pytest.mark.parametrize(
    ("edit", "message"),
    [
        ({}, "empty profile edit"),
        ({"goal": None}, "cannot clear"),
        ({"age": 30}, "provided together"),
        ({"age_observed_on": "2026-12-12"}, "provided together"),
        ({"age": 40, "age_observed_on": "2026-12-20"}, "future age observation"),
        ({"goal": "loss", "units": "imperial", "weight_kg": -1}, "weight_kg"),
    ],
)
def test_invalid_patch_is_atomic(
    active: ProfileState, edit: dict[str, object], message: str
) -> None:
    before = active.model_dump_json()
    with pytest.raises(ValueError, match=message):
        _preview(active, profile=edit)
    assert active.model_dump_json() == before


def test_goal_change_pauses_previous_coaching_without_carrying_it_into_replacement(
    active: ProfileState,
) -> None:
    edits = {"units": "imperial", "goal": "gain", "diet_flags": ["GF"]}
    changed = _confirm(active, _preview(active, profile=edits))
    assert changed.coaching and changed.coaching.status == "paused"
    assert changed.profile.model_dump(mode="json") == {**PROFILE, **edits}
    replaced = _confirm(changed, _preview(changed, new_goal=GOAL))
    assert replaced.coaching and replaced.coaching.version_ref == "goal-2"
    assert replaced.coaching.permission is None
    with pytest.raises(ProfileConflict, match="goal unavailable"):
        _restrict(replaced, "pause")
    with pytest.raises(ValueError, match="fresh goal version"):
        confirm_profile(
            active,
            CONFIRM,
            preview=_preview(active, new_goal=GOAL),
            now=NOW,
            notice_version="v1",
            new_goal_ref="goal-1",
        )


def test_pause_revoke_resume_withdraw_are_separate(active: ProfileState) -> None:
    paused = _restrict(active, "pause")
    assert paused.coaching and paused.coaching.status == "paused"
    assert _restrict(paused, "pause") is paused
    with pytest.raises(ProfileConflict, match="review nutrition change"):
        _preview(paused, profile={"goal": "gain"}, resume=True)
    resumed = _confirm(paused, _preview(paused, resume=True))
    assert resumed.coaching == active.coaching
    revoked = _restrict(paused, "revoke_permission")
    assert revoked.coaching and revoked.coaching.permission is None
    assert revoked.coaching.goal == paused.coaching.goal
    assert _restrict(revoked, "revoke_permission") is revoked
    with pytest.raises(ProfileConflict, match="current permission required"):
        _preview(revoked, resume=True)
    renewed = _confirm(revoked, _preview(revoked, resume=True, grant="planning_prompts"))
    assert renewed.coaching and renewed.coaching.permission
    assert renewed.coaching.permission.permission_ref == "grant-2"
    with pytest.raises(ProfileConflict, match="permission unavailable"):
        _restrict(renewed, "revoke_permission")
    withdrawn = _restrict(renewed, "withdraw")
    assert withdrawn.coaching and withdrawn.coaching.status == "withdrawn"
    assert withdrawn.coaching.permission is None
    assert _restrict(withdrawn, "withdraw") is withdrawn
    assert _restrict(withdrawn, "pause") is withdrawn
    edited = _confirm(withdrawn, _preview(withdrawn, profile={"goal": "loss"}))
    assert edited.profile.goal == "loss" and edited.coaching == withdrawn.coaching
    with pytest.raises(ProfileConflict, match="no current goal"):
        _preview(withdrawn, resume=True)


def test_old_confirm_cannot_restore_revoked_permission(active: ProfileState) -> None:
    pending = _preview(active, profile={"weight_kg": 80})
    revoked = _restrict(active, "revoke_permission")
    assert revoked.coaching and revoked.coaching.status == "active"
    assert revoked.coaching.permission is None
    with pytest.raises(ProfileConflict, match="stale preview"):
        _confirm(revoked, pending)
    with pytest.raises(ProfileConflict, match="stale revision"):
        _preview(revoked, base_revision=1, profile={"weight_kg": 80})
    assert revoked.revision == 2 and revoked.profile.weight_kg == 81.9


def test_confirm_rechecks_preview_and_time_even_at_same_revision(active: ProfileState) -> None:
    paused = _restrict(active, "pause")
    pending = _preview(paused, resume=True)
    for preview in (None, pending):
        with pytest.raises(ProfileConflict, match="preview unavailable"):
            confirm_profile(
                paused, CONFIRM, preview=preview, now=pending.expires_at, notice_version="v1"
            )
    with pytest.raises(ProfileConflict, match="stale preview"):
        confirm_profile(paused, CONFIRM, preview=pending, now=NOW, notice_version="v2")
    with pytest.raises(ProfileConflict, match="outside permitted period"):
        confirm_profile(
            paused, CONFIRM, preview=pending, now=NOW + timedelta(minutes=1), notice_version="v1"
        )


def test_invalid_goal_commands(active: ProfileState) -> None:
    with pytest.raises(ValidationError, match="no changes"):
        _preview(active)
    with pytest.raises(ValidationError, match="replace and resume"):
        _preview(active, new_goal=GOAL, resume=True)
    with pytest.raises(ValidationError, match="empty coaching period"):
        _preview(active, new_goal={**GOAL, "ends_before": GOAL["starts_on"]})
    with pytest.raises(ValueError, match="expired goal"):
        _preview(active, new_goal={**GOAL, "starts_on": "2026-12-01", "ends_before": "2026-12-19"})
    with pytest.raises(ProfileConflict, match="not paused"):
        _preview(active, resume=True)
    with pytest.raises(ProfileConflict, match="no current goal"):
        _preview(None, profile=PROFILE, grant="planning_prompts")
    with pytest.raises(ValidationError, match="target a permission"):
        RestrictRequest(base_revision=1, action="revoke_permission", goal_version_ref="goal-1")
    assert active.coaching and active.coaching.permission
    with pytest.raises(ValidationError, match="withdrawn goal"):
        GoalVersion.model_validate({**active.coaching.model_dump(), "status": "withdrawn"})
    with pytest.raises(ValueError, match="fresh permission version"):
        confirm_profile(
            active,
            CONFIRM,
            preview=_preview(active, grant="planning_prompts"),
            now=NOW,
            notice_version="v1",
            new_permission_ref="grant-1",
        )


def test_server_time_and_expiry_are_required() -> None:
    request = PreviewRequest(base_revision=0, profile=ProfileEdit.model_validate(PROFILE))
    for now, message in [(NOW.replace(tzinfo=None), "timezone-aware"), (NOW, "invalid preview")]:
        with pytest.raises(ValueError, match=message):
            prepare_profile(
                None, request, now=now, expires_at=NOW, preview_ref="review", notice_version="v1"
            )


def test_active_alone_never_bypasses_period_or_consent(active: ProfileState) -> None:
    assert active.coaching
    goal = active.coaching
    assert goal.planning_block(now=NOW, notice_version="v1") is None
    assert goal.planning_block(now=NOW, notice_version="v2") == "no_permission"
    for outside in (NOW - timedelta(days=1), NOW + timedelta(minutes=1)):
        assert goal.planning_block(now=outside, notice_version="v1") == "outside_period"
    paused = _restrict(active, "pause")
    assert (
        paused.coaching
        and paused.coaching.planning_block(now=NOW, notice_version="v1") == "inactive"
    )
    revoked = _restrict(active, "revoke_permission")
    assert revoked.coaching
    assert revoked.coaching.planning_block(now=NOW, notice_version="v1") == "no_permission"


WRITES = "FEATURE_ACCOUNT_PROFILE"
# These dates cover the synthetic integration period independently of the UTC clock.
CREATE = {
    "base_revision": 0,
    "profile": {**PROFILE, "age_observed_on": "2020-01-01", "diet_flags": ["GF"]},
    "new_goal": {**GOAL, "starts_on": "2020-01-01", "ends_before": "2099-01-01"},
    "grant": "planning_prompts",
}


def _login(subject: str) -> str:
    client = AppleClient("test-team", "native.test", uuid4().hex)
    attempt = auth.consume(client, auth.start(client).state)
    return auth.issue(sha256(subject.encode()).hexdigest(), attempt).access_token


def _headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def owner(monkeypatch: pytest.MonkeyPatch, isolated_sqlite_database: Path) -> str:
    monkeypatch.setenv(FLAG, "true")
    monkeypatch.setenv(DRAINED, "true")
    monkeypatch.setenv(WRITES, "true")
    return _login("profile-owner")


def _prepare_save(token: str, body: dict[str, object] | None = None) -> ConfirmRequest:
    review = profiles.preview(token, PreviewRequest.model_validate(body or CREATE))
    return ConfirmRequest(preview_ref=review.preview_ref, operation_id=uuid4().hex)


def test_http_profile_without_coaching(isolated_test_client: TestClient, owner: str) -> None:
    client = isolated_test_client
    headers = _headers(owner)
    body = {"base_revision": 0, "profile": CREATE["profile"]}
    review = checked(client.post(ROOT + "/preview", headers=headers, json=body))
    assert review["new_goal"] is None and review["grant"] is None
    operation = {"operation_id": "profile-only", "preview_ref": review["preview_ref"]}
    result = checked(client.post(ROOT + "/confirm", headers=headers, json=operation))
    second = _headers(_login("profile-owner"))
    stored = checked(client.get(ROOT, headers=second))
    expected = {"revision": 1, "profile": CREATE["profile"], "coaching": None}
    assert result["current"] == stored["state"] == expected
    assert profiles.export_profile(owner)["account_profile_goals"] == []


def test_profile_rejects_session_after_binding_reactivation(
    isolated_test_client: TestClient, owner: str
) -> None:
    client = isolated_test_client
    op = _prepare_save(owner)
    saved = profiles.confirm(owner, op).current
    assert saved.coaching
    stale = _headers(owner)
    for status in ("revoked", "active"):
        with db.get_session_factory().begin() as session:
            session.scalars(select(AccountIdentity)).one().status = status
        checked(client.get(ROOT, headers=stale), 401)
        checked(client.post(ROOT + "/confirm", headers=stale, json=op.model_dump()), 401)
        checked(
            client.post(
                ROOT + "/restrict",
                headers=stale,
                json={
                    "base_revision": saved.revision,
                    "goal_version_ref": saved.coaching.version_ref,
                    "action": "withdraw",
                },
            ),
            401,
        )
        for operation in (profiles.export_profile, profiles.purge_profile):
            with pytest.raises(InvalidLogin):
                operation(owner)
    assert profiles.read(_login("profile-owner")).state == saved


def test_profile_telemetry_is_metadata_only_even_on_rejection(
    app: FastAPI,
    isolated_test_client: TestClient,
    owner: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.middleware import request_telemetry as telemetry

    client = isolated_test_client
    headers = _headers(owner)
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
        checked(client.get(ROOT, headers=headers))
        checked(client.get(ROOT + "?name=synthetic-value", headers=headers), 401)
        review = checked(client.post(ROOT + "/preview", headers=headers, json=CREATE))
        reference = str(review["preview_ref"])
        command = {"operation_id": "synthetic-save", "preview_ref": reference}
        result = checked(client.post(ROOT + "/confirm", headers=headers, json=command))
        saved = ProfileConfirmation.model_validate(result).current
        assert saved.coaching
        restriction = {
            "base_revision": saved.revision,
            "action": "pause",
            "goal_version_ref": saved.coaching.version_ref,
        }
        checked(client.post(ROOT + "/restrict", headers=headers, json=restriction))
        for suffix in ("/preview", "/confirm", "/restrict"):
            checked(client.post(ROOT + suffix, headers=headers, json={"private": "sample"}), 422)
        store.assert_not_called()
        preview.assert_not_called()
    spans = recorder.snapshot()[1:]
    assert len(spans) == 8
    assert set(vault.rglob("*.bin")) == artifacts
    for span in spans:
        assert span["attributes"]["pp.full_capture"] is False
        assert span["attributes"]["pp.full_capture_requested"] is False
    for private_value in (
        owner,
        reference,
        saved.coaching.version_ref,
        "synthetic-value",
        "synthetic-save",
    ):
        assert private_value not in str(spans)


def test_api_owner_session_and_exact_retry(
    isolated_test_client: TestClient, owner: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = isolated_test_client
    a = _headers(owner)
    second = _headers(_login("profile-owner"))
    b = _headers(_login("second-owner"))
    empty = {"status": "empty", "state": None, "writes_enabled": True}
    assert checked(client.get(ROOT, headers=a)) == empty
    review = checked(client.post(ROOT + "/preview", headers=a, json=CREATE))
    assert checked(client.get(ROOT, headers=second)) == empty
    operation = {"operation_id": "save", "preview_ref": review["preview_ref"]}
    denied = checked(client.post(ROOT + "/confirm", headers=b, json=operation), 409)
    assert checked(client.get(ROOT, headers=a)) == empty
    missing = {**operation, "preview_ref": "absent"}
    assert checked(client.post(ROOT + "/confirm", headers=b, json=missing), 409) == denied
    assert checked(client.get(ROOT, headers=b)) == empty
    result = checked(client.post(ROOT + "/confirm", headers=a, json=operation))
    accepted = ProfileConfirmation.model_validate(result)
    assert accepted.accepted_revision == 1 and accepted.current.profile.weight_kg == 81.9
    assert checked(client.post(ROOT + "/confirm", headers=second, json=operation)) == result
    assert checked(client.post(ROOT + "/confirm", headers=a, json=missing), 409) == denied
    state = ProfileRead.model_validate(checked(client.get(ROOT, headers=second)))
    assert state.state == accepted.current
    goal = accepted.current.coaching
    assert goal and goal.permission
    revoke = {
        "base_revision": accepted.current.revision,
        "action": "revoke_permission",
        "goal_version_ref": goal.version_ref,
        "permission_ref": goal.permission.permission_ref,
    }
    assert checked(client.post(ROOT + "/restrict", headers=b, json=revoke), 409) == denied
    assert ProfileRead.model_validate(checked(client.get(ROOT, headers=a))) == state
    monkeypatch.delenv(WRITES)
    checked(client.post(ROOT + "/preview", headers=second, json=CREATE), 403)
    checked(client.post(ROOT + "/confirm", headers=a, json=operation), 403)
    updated = checked(client.post(ROOT + "/restrict", headers=second, json=revoke))
    assert updated["revision"] == 2
    assert checked(client.post(ROOT + "/restrict", headers=a, json=revoke)) == updated
    assert checked(client.get(ROOT, headers=a))["writes_enabled"] is False
    monkeypatch.setenv(WRITES, "true")
    replay = checked(client.post(ROOT + "/confirm", headers=a, json=operation))
    assert replay["accepted_revision"] == 1 and replay["current"] == updated
    assert checked(client.get(ROOT, headers=b)) == empty
    auth.logout(owner)
    checked(client.post(ROOT + "/confirm", headers=a, json=operation), 401)
    for action in (profiles.export_profile, profiles.purge_profile):
        with pytest.raises(InvalidLogin):
            action(owner)


def test_late_restrictions_cannot_undo_resume(
    isolated_test_client: TestClient, owner: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = isolated_test_client
    headers = _headers(owner)
    original = profiles.confirm(owner, _prepare_save(owner)).current
    assert original.coaching
    pause = {
        "base_revision": original.revision,
        "action": "pause",
        "goal_version_ref": original.coaching.version_ref,
    }
    paused = checked(client.post(ROOT + "/restrict", headers=headers, json=pause))
    assert paused["revision"] == 2
    assert checked(client.post(ROOT + "/restrict", headers=headers, json=pause)) == paused

    # A fixed past timestamp distinguishes preservation from a same-second rewrite.
    with db.get_session_factory().begin() as session:
        session.scalars(select(AccountProfileGoal)).one().restricted_at = 101
    resume = _prepare_save(owner, {"base_revision": 2, "resume": True})
    current = profiles.confirm(owner, resume).current
    assert current.revision == 3 and current.coaching == original.coaching
    with db.get_session_factory().begin() as session:
        assert session.scalar(select(AccountProfileGoal.restricted_at)) == 101

    monkeypatch.delenv(WRITES)
    for action in ("pause", "withdraw"):
        stale = {**pause, "action": action}
        checked(client.post(ROOT + "/restrict", headers=headers, json=stale), 409)
        assert profiles.read(owner).state == current
    fresh = {**pause, "base_revision": current.revision, "action": "withdraw"}
    withdrawn = checked(client.post(ROOT + "/restrict", headers=headers, json=fresh))
    assert withdrawn["revision"] == 4
    assert checked(client.post(ROOT + "/restrict", headers=headers, json=fresh)) == withdrawn
    with db.get_session_factory().begin() as session:
        session.scalars(select(AccountProfileGoal)).one().restricted_at = 102
    monkeypatch.setenv(WRITES, "true")
    replacement = _prepare_save(owner, {"base_revision": 4, "new_goal": CREATE["new_goal"]})
    profiles.confirm(owner, replacement)
    with db.get_session_factory().begin() as session:
        prior = session.scalars(
            select(AccountProfileGoal).where(AccountProfileGoal.status == "withdrawn")
        ).one()
        assert prior.restricted_at == 102


def test_receipt_window_is_owner_scoped_and_does_not_block_restriction(
    owner: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(profiles, "MAX_OWNER_RECEIPTS", 1)
    other = _login("isolated-receipts")
    first = _prepare_save(owner)
    saved = profiles.confirm(owner, first)
    assert saved.current.coaching
    other_op = _prepare_save(other)
    other_saved = profiles.confirm(other, other_op)
    assert profiles.confirm(owner, first) == saved
    with pytest.raises(auth.AccountUnavailable):
        profiles.confirm(
            owner,
            _prepare_save(
                owner, {"base_revision": 1, "profile": {"age": 40, "age_observed_on": "2022-01-01"}}
            ),
        )
    assert profiles.read(owner).state == saved.current
    paused = profiles.restrict(
        owner,
        RestrictRequest(
            base_revision=1, action="pause", goal_version_ref=saved.current.coaching.version_ref
        ),
    )
    assert paused.revision == 2
    assert profiles.confirm(owner, first).current == paused
    with db.get_session_factory().begin() as session:
        receipt = session.scalars(
            select(AccountProfileReceipt).where(
                AccountProfileReceipt.operation_id == first.operation_id
            )
        ).one()
        receipt.confirmed_at -= 7 * 86400
    assert profiles.confirm(other, other_op) == other_saved
    with db.get_session_factory().begin() as session:
        assert len(session.scalars(select(AccountProfileReceipt)).all()) == 2
    assert profiles.export_profile(owner)["account_profile_receipts"] == []
    with pytest.raises(ProfileConflict, match="preview unavailable"):
        profiles.confirm(owner, first)
    assert profiles.read(owner).state == paused
    new = _prepare_save(owner, {"base_revision": 2, "profile": {"units": "imperial"}})
    assert profiles.confirm(owner, new).accepted_revision == 3
    assert profiles.confirm(other, other_op) == other_saved


def test_private_json_errors_and_credential_boundaries(
    isolated_test_client: TestClient, owner: str, caplog: pytest.LogCaptureFixture
) -> None:
    client = isolated_test_client
    headers = _headers(owner)
    payload = json.dumps(CREATE).encode()
    checked(client.post(ROOT + "/preview", headers=headers, content=payload), 422)
    for candidate in (
        b"\xff",
        b"{}" * 9000,
        b"[]",
        b'{"profile":{"age":1,"age":2}}',
        payload.replace(b"81.9", b"81.900000000000000000001"),
        payload.replace(b"81.9", b"1e999999999999999999999"),
        payload.replace(b"81.9", b"NaN"),
        payload.replace(b"81.9", b"Infinity"),
        payload.replace(b'"sex":', b'"account_ref":"private-value","sex":'),
        payload.replace(b'"sex":', b'"sex":"male","sex":'),
    ):
        response = client.post(
            ROOT + "/preview",
            headers={**headers, "Content-Type": "application/json"},
            content=candidate,
        )
        assert checked(response, 422) == {"detail": "Invalid account request"}
    assert "private-value" not in caplog.text and owner not in caplog.text
    for invalid in ({}, {"X-API-Key": "synthetic"}, {**headers, "Cookie": "session=ignored"}):
        checked(client.get(ROOT, headers=invalid), 401)
    checked(client.get(ROOT + "?unused=1", headers=headers), 401)
    assert profiles.read(owner).state is None


def test_expired_review_and_atomic_rollback(isolated_test_client: TestClient, owner: str) -> None:
    op = _prepare_save(owner)
    with db.get_session_factory().begin() as session:
        session.execute(
            text(
                "CREATE TRIGGER reject_receipt BEFORE INSERT ON account_profile_receipts "
                "BEGIN SELECT RAISE(ABORT, 'synthetic failure'); END"
            )
        )
    response = isolated_test_client.post(
        ROOT + "/confirm", headers=_headers(owner), json=op.model_dump()
    )
    assert checked(response, 503) == {"detail": "Account service unavailable"}
    assert profiles.read(owner).state is None
    with db.get_session_factory().begin() as session:
        session.execute(text("DROP TRIGGER reject_receipt"))
        pending = session.scalars(select(AccountProfilePreview)).one()
        pending.expires_at = 0
    with pytest.raises(ProfileConflict, match="preview unavailable"):
        profiles.confirm(owner, op)
    assert profiles.read(owner).state is None
    assert profiles.export_profile(owner)["account_profile_previews"] == []


def test_version_links_export_and_purge_are_account_scoped(owner: str) -> None:
    other = _login("another-owner")
    original = _prepare_save(owner)
    a = profiles.confirm(owner, original)
    b = profiles.confirm(other, _prepare_save(other))
    assert a.current.coaching and b.current.coaching
    newer = _prepare_save(owner, {"base_revision": 1, "new_goal": CREATE["new_goal"]})
    after = profiles.confirm(owner, newer)
    assert after.current.coaching and after.current.coaching.permission is None
    pending = _prepare_save(owner, {"base_revision": 2, "profile": {"units": "imperial"}})
    exported = profiles.export_profile(owner)
    goals = exported["account_profile_goals"]
    assert isinstance(goals, list) and len(goals) == 2
    by_id = {item["version_ref"]: item for item in goals}
    old = by_id[a.current.coaching.version_ref]
    new = by_id[after.current.coaching.version_ref]
    assert old["status"] == "superseded"
    assert old["superseded_by"] == new["version_ref"]
    assert new["supersedes"] == old["version_ref"]
    assert old["goal_ref"] == new["goal_ref"]
    serialized = json.dumps(exported)
    assert exported["account_profile_previews"] and exported["account_profile_receipts"]
    assert pending.preview_ref not in serialized and original.preview_ref not in serialized
    assert auth.authenticated(owner).account_ref not in serialized
    assert owner not in serialized and b.current.coaching.version_ref not in serialized
    profiles.purge_profile(owner)
    assert all(value == [] for value in profiles.export_profile(owner).values())
    assert profiles.read(other).state == b.current
    profiles.confirm(owner, _prepare_save(owner))
    for request in (original, pending):
        with pytest.raises(ProfileConflict, match="preview unavailable"):
            profiles.confirm(owner, request)


def test_restored_copy_requires_reauthorization_and_new_consent(
    isolated_sqlite_database: Path, owner: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    saved = profiles.confirm(owner, _prepare_save(owner)).current
    assert saved.coaching
    stale = _prepare_save(
        owner, {"base_revision": 1, "profile": {"age": 41, "age_observed_on": "2022-01-01"}}
    )
    restore = tmp_path / "restore.sqlite3"
    from contextlib import closing

    with (
        closing(sqlite3.connect(isolated_sqlite_database)) as src,
        closing(sqlite3.connect(restore)) as dst,
    ):
        src.backup(dst)
    withdrawn = profiles.restrict(
        owner,
        RestrictRequest(
            base_revision=saved.revision,
            action="withdraw",
            goal_version_ref=saved.coaching.version_ref,
        ),
    )
    assert withdrawn.coaching and withdrawn.coaching.status == "withdrawn"
    restored = create_engine(
        f"sqlite:///{restore}", poolclass=NullPool, connect_args={"check_same_thread": False}
    )
    factory = sessionmaker(restored)
    monkeypatch.setattr(db, "get_session_factory", lambda: factory)
    try:
        with factory.begin() as session, pytest.raises(auth.AccountUnavailable):
            profiles.invalidate_restored_profiles(session)
        monkeypatch.delenv(FLAG)
        monkeypatch.delenv(WRITES)
        with factory.begin() as session:
            profiles.invalidate_restored_profiles(session)
        monkeypatch.setenv(FLAG, "true")
        monkeypatch.setenv(WRITES, "true")
        with pytest.raises(InvalidLogin):
            profiles.read(owner)
        fresh = _login("profile-owner")
        state = profiles.read(fresh).state
        assert state and state.coaching and state.coaching.status == "paused"
        assert state.coaching.permission is None
        with pytest.raises(ProfileConflict, match="preview unavailable"):
            profiles.confirm(fresh, stale)
    finally:
        restored.dispose()


def test_exact_account_routes_and_bearer_schema(app: FastAPI) -> None:
    from app.effective_routes import iter_effective_route_candidates, route_methods, route_path

    schema = app.openapi()
    paths = schema["paths"]
    models = schema["components"]["schemas"]
    assert "resume" not in models["PreviewRequest"]["required"]
    assert "default" not in models["PreviewRequest"]["properties"]["resume"]
    assert "base_revision" in models["RestrictRequest"]["required"]
    edit = models["ProfileEdit"]
    for field in PROFILE:
        assert field not in edit.get("required", [])
        assert "null" not in json.dumps(edit["properties"][field])
        with pytest.raises(ValidationError, match="cannot clear required"):
            ProfileEdit.model_validate({field: None})
    assert {"type": "null"} in edit["properties"]["diet_flags"]["anyOf"]
    assert ProfileEdit(diet_flags=None).model_dump(exclude_unset=True) == {"diet_flags": None}
    routes = list(iter_effective_route_candidates(app.routes))
    for suffix in ("", "/preview", "/confirm", "/restrict"):
        method = "post" if suffix else "get"
        path = ROOT + suffix
        assert (
            sum(route_path(r) == path and method.upper() in route_methods(r) for r in routes) == 1
        )
        operation = paths[path][method]
        assert operation["security"] == [{"AccountBearer": []}]
        assert {"401", "403", "422", "429", "503"} <= operation["responses"].keys()
        if suffix:
            assert "409" in operation["responses"]
            assert "$ref" in operation["requestBody"]["content"]["application/json"]["schema"]


def test_private_profile_rate_limit(tmp_path: Path) -> None:
    """Run the actual decorated endpoint in a fresh process, without inheriting credentials."""
    source = """
        from tests._client import open_test_client
        from core import db
        from app.security import account_session as auth
        from app.services.apple_sign_in import AppleClient
        db.init_db()
        with open_test_client() as client:
            apple = AppleClient("team", "app", "synthetic")
            token = auth.issue("b" * 64, auth.consume(apple, auth.start(apple).state)).access_token
            headers = {"Authorization": "Bearer " + token}
            for index in range(31):
                result = client.post("/api/v1/account/profile/preview", headers=headers,
                    json={"base_revision":0, "profile":{"sex":"female", "age":30,
                        "age_observed_on":"2020-01-01", "height_cm":169, "weight_kg":81.9,
                        "units":"metric", "activity":"moderate", "goal":"maintain"}})
                assert result.status_code == (200 if index < 30 else 429), result.status_code
                assert result.headers["cache-control"] == "no-store"
            assert result.headers["retry-after"] == "60"
    """
    result = subprocess.run(
        [sys.executable, "-c", textwrap.dedent(source)],
        cwd=Path(__file__).resolve().parents[1],
        env={
            "PATH": os.environ["PATH"],
            "HOME": str(tmp_path),
            "APP_ENV": "test",
            "TESTING": "true",
            "SERVER_SALT": secrets.token_hex(32),
            "RATE_LIMITING_IN_TESTS": "true",
            "DATABASE_URL": f"sqlite:///{tmp_path / 'rate.sqlite3'}",
            FLAG: "true",
            DRAINED: "true",
            WRITES: "true",
        },
        capture_output=True,
        timeout=90,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr[-1500:]


def test_profile_migration_preserves_existing_accounts(tmp_path: Path) -> None:
    from alembic.config import Config
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    from alembic.script import ScriptDirectory

    scripts = ScriptDirectory.from_config(
        Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    )
    first = scripts.get_revision("202501010001")
    account = scripts.get_revision("202612190001")
    assert first and account
    migration = scripts.get_revision("202612190002")
    assert migration and migration.down_revision == "202612190001"
    engine = create_engine(
        f"sqlite:///{tmp_path / 'upgrade.sqlite3'}",
        poolclass=NullPool,
        connect_args={"check_same_thread": False},
    )
    try:
        with engine.begin() as conn, Operations.context(MigrationContext.configure(conn)):
            first.module.upgrade()
            account.module.upgrade()
            conn.exec_driver_sql("INSERT INTO users (id) VALUES (7)")
            conn.exec_driver_sql(
                "INSERT INTO account_owners (user_id, account_ref) VALUES (7, 'existing')"
            )
            migration.module.upgrade()
            migration.module.downgrade()
            migration.module.upgrade()
            owner_ref = conn.exec_driver_sql("SELECT account_ref FROM account_owners").scalar_one()
            assert owner_ref == "existing"
            conn.exec_driver_sql(
                "INSERT INTO account_profile_receipts VALUES ('existing','op','old',1,123)"
            )
            assert not conn.exec_driver_sql("PRAGMA foreign_key_check").all()
            with pytest.raises(RuntimeError, match="Cannot discard"):
                migration.module.downgrade()
    finally:
        engine.dispose()


def test_invalid_stored_profile_never_yields_a_valid_state(owner: str) -> None:
    profiles.confirm(owner, _prepare_save(owner))
    factory = db.get_session_factory()
    with factory.begin() as session:
        goal = session.scalars(select(AccountProfileGoal)).one()
        goal.permission_notice = None
    with pytest.raises(auth.AccountUnavailable):
        profiles.read(owner)
    with factory.begin() as session:
        goal = session.scalars(select(AccountProfileGoal)).one()
        goal.permission_notice = profiles.NOTICE_VERSION
        profile = session.scalars(select(AccountProfile)).one()
        profile.activity = "unknown"
    with pytest.raises(auth.AccountUnavailable):
        profiles.read(owner)
    with factory.begin() as session:
        session.execute(delete(AccountProfile))
    with pytest.raises(auth.AccountUnavailable):
        profiles.read(owner)


@pytest.mark.parametrize(
    ("query", "expected"),
    [("", 5), ("?connect_timeout=2", 2), ("?connect_timeout=0", 5), ("?connect_timeout=60", 5)],
)
def test_postgres_connection_and_pool_waits_are_bounded(
    monkeypatch: pytest.MonkeyPatch, query: str, expected: int
) -> None:
    options: dict[str, object] = {}

    def capture(url: str, **kwargs: object) -> Engine:
        options.update(kwargs)
        return create_engine("sqlite://")

    monkeypatch.setattr(db, "create_engine", capture)
    db._create_sync_engine("postgresql+psycopg://localhost/example" + query).dispose()
    assert options["connect_args"] == {"connect_timeout": expected}
    assert options["pool_timeout"] == 5
    with pytest.raises(ValueError, match="single integer"):
        db._create_sync_engine("postgresql://localhost/example?connect_timeout=2&connect_timeout=4")


def test_postgres_owner_locks_and_rls(monkeypatch: pytest.MonkeyPatch) -> None:
    """Two real database sessions and a reused connection on the isolated SEC-AUTH database."""
    url = os.getenv("SEC_AUTH_TEST_DATABASE_URL")
    if not url:
        require_feature("account_profile_postgres", "isolated migrated SEC_AUTH_TEST_DATABASE_URL")
    target = make_url(url)
    assert target.drivername == "postgresql+psycopg"
    assert target.database == "sec01" and target.username == "secapp"
    engine = create_engine(target, pool_size=2, max_overflow=0)
    factory = sessionmaker(engine)
    monkeypatch.setattr(db, "get_session_factory", lambda: factory)
    monkeypatch.setenv(FLAG, "true")
    monkeypatch.setenv(DRAINED, "true")
    monkeypatch.setenv(WRITES, "true")
    subjects = [uuid4().hex, uuid4().hex]
    digests = [sha256(value.encode()).hexdigest() for value in subjects]
    try:
        first, second = _login(subjects[0]), _login(subjects[0])
        other = _login(subjects[1])
        a, b = auth.authenticated(first), auth.authenticated(other)
        with auth.authenticated_transaction(first) as (session, _):
            settings = dict(
                session.execute(
                    text(
                        "SELECT name, setting::int FROM pg_catalog.pg_settings "
                        "WHERE name IN ('statement_timeout', 'lock_timeout')"
                    )
                )
                .tuples()
                .all()
            )
            assert 0 < settings["statement_timeout"] <= 5000
            assert 0 < settings["lock_timeout"] <= 2000
        sync = Barrier(2, timeout=20)

        def compete(candidate: tuple[str, ConfirmRequest]) -> int:
            token, op = candidate
            sync.wait()
            try:
                return profiles.confirm(token, op).accepted_revision
            except ProfileConflict:
                return -1

        with ThreadPoolExecutor(max_workers=2) as pool:
            for revision in (0, 1):
                inputs = [
                    (
                        token,
                        _prepare_save(
                            token,
                            (
                                {**CREATE, "base_revision": revision}
                                if revision == 0
                                else {"base_revision": revision, "profile": {"weight_kg": weight}}
                            ),
                        ),
                    )
                    for token, weight in ((first, 72.1), (second, 73.2))
                ]
                assert sorted(pool.map(compete, inputs)) == [-1, revision + 1]
            retry = _prepare_save(
                first, {"base_revision": 2, "profile": {"age": 35, "age_observed_on": "2022-01-01"}}
            )
            assert list(pool.map(compete, [(first, retry), (second, retry)])) == [3, 3]
        with pytest.raises(ProfileConflict, match="preview unavailable"):
            profiles.confirm(other, retry)
        profiles.confirm(other, _prepare_save(other))
        with engine.connect() as connection:
            with factory(bind=connection) as session:
                # No DDL privilege needed. An invisible policy target must fail admission.
                session.execute(text("SET LOCAL search_path = pg_catalog"))
                with pytest.raises(auth.AccountUnavailable):
                    profiles._set_owner(session, a.account_ref)
                session.rollback()
                for principal in (a, b):
                    assert not session.scalar(
                        text("SELECT current_setting('app.current_account_ref', true)")
                    )
                    session.execute(
                        text("SELECT set_config('app.current_user_id', :legacy, true)"),
                        {"legacy": str(principal.user_id)},
                    )
                    assert session.scalars(select(AccountProfile.account_ref)).all() == []
                    profiles._set_owner(session, principal.account_ref)
                    assert session.scalars(select(AccountProfile.account_ref)).all() == [
                        principal.account_ref
                    ]
                    session.rollback()
                profiles._set_owner(session, b.account_ref)
                with pytest.raises(ProgrammingError) as denied:
                    session.execute(
                        text(
                            "INSERT INTO account_profile_receipts "
                            "(account_ref, operation_id, preview_ref, revision, confirmed_at) "
                            "VALUES (:owner, 'other', 'unused', 1, 100)"
                        ),
                        {"owner": a.account_ref},
                    )
                assert getattr(denied.value.orig, "sqlstate", None) == "42501"
                session.rollback()
        state = profiles.read(first).state
        assert state and state.revision == 3 and state.profile.age == 35
        receipts = profiles.export_profile(first)["account_profile_receipts"]
        assert isinstance(receipts, list) and len(receipts) == 3
        profiles.purge_profile(first)
        assert profiles.read(first).state is None and profiles.read(other).state is not None
    finally:
        with factory.begin() as session:
            ids = session.scalars(
                select(AccountIdentity.user_id).where(AccountIdentity.subject_digest.in_(digests))
            ).all()
            session.execute(
                delete(AccountSession).where(AccountSession.subject_digest.in_(digests))
            )
            session.execute(
                delete(AccountIdentity).where(AccountIdentity.subject_digest.in_(digests))
            )
            session.execute(delete(AccountOwner).where(AccountOwner.user_id.in_(ids)))
            session.execute(
                delete(User).where(User.id.in_(ids), User.email.is_(None), User.name.is_(None))
            )
        engine.dispose()
