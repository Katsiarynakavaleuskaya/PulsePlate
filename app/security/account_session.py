"""Server-only account state. No API key, tier or profile inference."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import secrets
import time
from collections.abc import Iterator

from sqlalchemy import delete, select, update, text
from sqlalchemy.orm import Session

from app.schemas.account import AccountAccess, AppleChallenge
from app.services.apple_sign_in import AppleClient, InvalidLogin
from app.utils.feature_flags import is_explicit_truthy_env_var
from core import db, db_fallback
from settings import is_production_like_env

CHALLENGE_SECONDS = 300
SESSION_SECONDS = 30 * 86400
IDLE_SECONDS = 7 * 86400


class AccountDisabled(Exception):
    """Login or access is disabled for this account."""


class AccountUnavailable(Exception):
    """No approved account store is available."""


@dataclass(frozen=True)
class AccountPrincipal:
    user_id: int
    account_ref: str
    session_digest: str


@dataclass(frozen=True)
class ConsumedAttempt:
    nonce: str
    expires_at: int


def _now() -> int:
    return int(time.time())


def _fingerprint(token: str) -> str:
    return hashlib.sha256(token.encode("ascii")).hexdigest()


def require_enabled() -> None:
    if not is_explicit_truthy_env_var("FEATURE_ACCOUNT_APPLE_SIGN_IN"):
        raise AccountDisabled


@contextmanager
def _transaction() -> Iterator[Session]:
    factory = db.get_session_factory()
    with factory.begin() as session:
        if db_fallback.is_fallback_active() or (
            is_production_like_env() and session.get_bind().dialect.name != "postgresql"
        ):
            raise AccountUnavailable
        yield session


def start(client: AppleClient) -> AppleChallenge:
    from core.models import AccountAttempt, AccountSession

    require_enabled()
    now = _now()
    state = secrets.token_urlsafe(32)
    nonce = secrets.token_urlsafe(32)
    expiry = now + CHALLENGE_SECONDS
    with _transaction() as session:
        session.execute(delete(AccountAttempt).where(AccountAttempt.expires_at <= now))
        session.execute(delete(AccountSession).where(AccountSession.expires_at <= now))
        session.add(
            AccountAttempt(
                state_digest=_fingerprint(state),
                nonce=nonce,
                client_scope=client.scope,
                expires_at=expiry,
            )
        )
    return AppleChallenge(state=state, nonce=nonce, expires_at=expiry)


def consume(client: AppleClient, state: str) -> ConsumedAttempt:
    """Commit consumption *before* contacting Apple, including on uncertain outcomes."""
    from core.models import AccountAttempt

    require_enabled()
    with _transaction() as session:
        row = session.execute(
            delete(AccountAttempt)
            .where(
                AccountAttempt.state_digest == _fingerprint(state),
                AccountAttempt.client_scope == client.scope,
                AccountAttempt.expires_at > _now(),
            )
            .returning(AccountAttempt.nonce, AccountAttempt.expires_at)
        ).one_or_none()
        if row is None:
            raise InvalidLogin
        return ConsumedAttempt(row.nonce, row.expires_at)


def issue(subject_digest: str, attempt: ConsumedAttempt) -> AccountAccess:
    from core.models import AccountIdentity, AccountSession, User

    with _transaction() as session:
        lookup = (
            select(User, AccountIdentity)
            .join(AccountIdentity, AccountIdentity.user_id == User.id)
            .where(AccountIdentity.subject_digest == subject_digest)
            .with_for_update()
        )
        # Serialize concurrent first logins before the row exists. Hash collisions
        # only serialize unrelated attempts. The full digest owns the lookup.
        if session.get_bind().dialect.name == "postgresql":
            session.execute(
                text("SELECT pg_advisory_xact_lock(:identity)"),
                {
                    "identity": int.from_bytes(
                        bytes.fromhex(subject_digest[:16]), "big", signed=True
                    )
                },
            )
        existing = session.execute(lookup).one_or_none()
        if existing is None:
            owner = User(account_ref=secrets.token_urlsafe(32))
            session.add(owner)
            session.flush()
            binding = AccountIdentity(subject_digest=subject_digest, user_id=owner.id)
            session.add(binding)
            session.flush()
        else:
            owner, binding = existing
        if not owner.account_ref or owner.account_status != "active" or binding.status != "active":
            raise AccountDisabled
        require_enabled()
        now = _now()
        if now >= attempt.expires_at:
            raise InvalidLogin
        token = secrets.token_urlsafe(32)
        expiry = now + SESSION_SECONDS
        session.add(
            AccountSession(
                token_digest=_fingerprint(token),
                subject_digest=subject_digest,
                account_ref=owner.account_ref,
                generation=owner.session_generation,
                expires_at=expiry,
                idle_until=now + IDLE_SECONDS,
            )
        )
    return AccountAccess(access_token=token, expires_at=expiry)


@contextmanager
def authenticated_transaction(token: str) -> Iterator[tuple[Session, AccountPrincipal]]:
    """Keep the account, identity and session locked through owner-scoped work."""
    from core.models import AccountIdentity, AccountSession, User

    require_enabled()
    with _transaction() as session:
        if session.get_bind().dialect.name == "postgresql":
            # pg_settings reports these values in ms. Zero means unlimited.
            # Apply only within this transaction and retain stricter deployment limits.
            session.execute(text("""
                    SELECT set_config(name, LEAST(NULLIF(setting::int, 0),
                        CASE name WHEN 'lock_timeout' THEN 2000 ELSE 5000 END)::text, true)
                    FROM pg_catalog.pg_settings
                    WHERE name IN ('lock_timeout', 'statement_timeout')
                    """))
        row = session.execute(
            select(User, AccountSession)
            .join(AccountIdentity, AccountIdentity.user_id == User.id)
            .join(AccountSession, AccountSession.subject_digest == AccountIdentity.subject_digest)
            .where(
                AccountSession.token_digest == _fingerprint(token),
                AccountIdentity.status == "active",
                User.account_status == "active",
                AccountSession.generation == User.session_generation,
                AccountSession.account_ref == User.account_ref,
            )
            .with_for_update()
        ).one_or_none()
        now = _now()
        if row is None:
            raise InvalidLogin
        owner, record = row
        if not owner.account_ref or now >= min(record.idle_until, record.expires_at):
            raise InvalidLogin
        record.idle_until = min(now + IDLE_SECONDS, record.expires_at)
        yield session, AccountPrincipal(owner.id, owner.account_ref, record.token_digest)


def authenticated(token: str) -> AccountPrincipal:
    with authenticated_transaction(token) as (_, principal):
        return principal


def logout(token: str) -> None:
    """Idempotently remove just this credential even when new logins are off."""
    from core.models import AccountSession

    with _transaction() as session:
        session.execute(
            delete(AccountSession).where(AccountSession.token_digest == _fingerprint(token))
        )


def revoke_all(user_id: int, *, block: bool = False) -> None:
    """Internal operation. A later unblock cannot restore the old generation."""
    from core.models import User

    statement = (
        update(User)
        .where(User.id == user_id, User.account_ref.is_not(None))
        .values(session_generation=User.session_generation + 1)
    )
    if block:
        statement = statement.values(account_status="blocked")
    with _transaction() as session:
        session.execute(statement)
