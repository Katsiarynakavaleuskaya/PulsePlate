"""SEC-AUTH migration round trips and real PostgreSQL session isolation."""

from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path
from threading import Barrier
from typing import NoReturn
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, delete, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool

from app.security import account_session as auth
from app.services.apple_sign_in import AppleClient, InvalidLogin
from core import db
from core.db_rls import apply_user_rls_context
from core.models import AccountIdentity, AccountOwner, AccountSession, User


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
    monkeypatch.setenv("FEATURE_ACCOUNT_APPLE_SIGN_IN", "true")
    monkeypatch.setenv("ACCOUNT_LEGACY_WORKERS_DRAINED", "true")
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
