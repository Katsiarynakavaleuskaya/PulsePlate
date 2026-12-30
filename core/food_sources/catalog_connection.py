"""Closed direct TLS profile for a disposable, loopback-only PostgreSQL 18 fixture."""

from __future__ import annotations

import fcntl
import hashlib
import os
import re
import socket
import stat
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Literal

from psycopg import pq
from pydantic import Field
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Connection
from sqlalchemy.exc import DBAPIError, SQLAlchemyError
from sqlalchemy.pool import NullPool

from core.food_apis.scheduler_runtime import FOOD_UPDATE_ADVISORY_LOCK_KEY

from .catalog_batch import Frozen

ROOT = Path("/run/foodpg02")
OWNER = "foodpg01_owner"
WRITER = "foodpg01_writer"
READER = "foodpg01_reader"
_ROLES = {OWNER: "owner", WRITER: "writer", READER: "reader"}
_READ_ONLY = "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"
_TRANSIENT_STATES = ("08006", "40001", "40P01", "53300", "55P03", "57P03")


class RehearsalError(RuntimeError):
    """Stable diagnostics only. Never interpolate driver exceptions or inputs."""


class DeadlineExceeded(RehearsalError):
    """An operation deadline is terminal even when COMMIT may have succeeded."""


class Profile(Frozen):
    destination: Literal["disposable"] = "disposable"
    host: Literal["localhost"] = "localhost"
    port: Literal[5432] = 5432
    database: Literal["foodpg02"] = "foodpg02"
    marker: str = Field(pattern="^[a-f0-9]{64}$", repr=False)
    ca: str = Field(pattern="^[a-f0-9]{64}$")


class Receipt(Frozen):
    """Independent of the socket rehearsal. The latter's drop path rejects this type."""

    revision: Literal["foodpg01.v1"]
    target: Profile
    database_oid: int = Field(gt=0)
    marker_oid: int = Field(gt=0)
    schema_oid: int = Field(gt=0)
    owner_oid: int = Field(gt=0)
    generations: int = Field(gt=0)
    entries: int = Field(gt=0)
    links: int = Field(gt=0)
    structure: str = Field(pattern="^[a-f0-9]{64}$")


def directory() -> Path:
    info = ROOT.lstat()
    if (
        not stat.S_ISDIR(info.st_mode)
        or info.st_uid != os.geteuid()
        or stat.S_IMODE(info.st_mode) != 0o700
        or ROOT.resolve(strict=True) != ROOT
    ):
        raise RehearsalError("profile_rejected")
    return ROOT


def _private(name: str) -> bytes:
    def regular_file(path: str, flags: int) -> int:
        return os.open(path, flags | os.O_NOFOLLOW | os.O_NONBLOCK)

    with open(directory() / name, "rb", opener=regular_file) as stream:
        info = os.fstat(stream.fileno())
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.geteuid()
            or stat.S_IMODE(info.st_mode) != 0o600
            or info.st_nlink != 1
            or not 0 < info.st_size <= 65536
        ):
            raise RehearsalError("profile_rejected")
        return stream.read(65537)


def expected(name: Literal["restore.sha256", "structure.sha256", "marker"]) -> str:
    value = _private(name).decode("ascii").removesuffix("\n")
    if not re.fullmatch("[a-f0-9]{64}", value):
        raise RehearsalError("profile_rejected")
    return value


def profile() -> Profile:
    """The directory is privately provisioned and immutable for the operation."""
    if pq.version() < 160000 or any(
        k.startswith("PG") or k in ("SSL_CERT_FILE", "SSL_CERT_DIR", "FOODPG01_TEST")
        for k in os.environ
    ):
        raise RehearsalError("profile_rejected")
    try:
        return Profile(marker=expected("marker"), ca=hashlib.sha256(_private("ca.crt")).hexdigest())
    except (OSError, ValueError):
        raise RehearsalError("profile_rejected") from None


def _write(name: str, raw: bytes, *, create: bool) -> None:
    root = directory()
    out = root / name
    with tempfile.NamedTemporaryFile(dir=root, delete=False) as tmp:
        try:
            tmp.write(raw)
            tmp.flush()
            os.fsync(tmp.fileno())
            if create:
                os.link(tmp.name, out)
            else:
                os.replace(tmp.name, out)
        finally:
            Path(tmp.name).unlink(missing_ok=True)
    fd = os.open(root, os.O_DIRECTORY | os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def save_receipt(receipt: Receipt) -> None:
    _write("receipt.json", receipt.model_dump_json().encode(), create=True)


def receipt() -> Receipt:
    try:
        raw = _private("receipt.json")
        saved: Receipt = Receipt.model_validate_json(raw)
        if saved.model_dump_json().encode() != raw:
            raise ValueError
        return saved
    except (OSError, ValueError):
        raise RehearsalError("receipt_invalid") from None


class Checkpoint(Frozen):
    installation: str = Field(pattern="^[a-f0-9]{64}$")
    generation: int = Field(gt=0)
    fingerprint: str = Field(pattern="^[a-f0-9]{64}$")


@contextmanager
def directory_lease(root: Path, *, shared: bool = False) -> Iterator[int]:
    """Cooperating processes on one local filesystem, independent of PostgreSQL liveness."""
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        mode = fcntl.LOCK_SH if shared else fcntl.LOCK_EX
        try:
            fcntl.flock(fd, mode | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RehearsalError("busy") from None
        yield fd
    finally:
        os.close(fd)


def remember(checkpoint: Checkpoint) -> None:
    """A lost reader session must not permit a checkpoint change during publication."""
    with directory_lease(directory()):
        _write("checkpoint.json", checkpoint.model_dump_json().encode(), create=False)


def checkpoint() -> Checkpoint | None:
    try:
        raw = _private("checkpoint.json")
        saved: Checkpoint = Checkpoint.model_validate_json(raw)
        if saved.model_dump_json().encode() != raw:
            raise ValueError
        return saved
    except FileNotFoundError:
        return None
    except (ValueError, OSError):
        raise RehearsalError("commit_unknown") from None


# This fixture admits no other user data or default grant rules. The separate
# negative-control DB must exist, with no connection path from these identities.
_TARGET = """
WITH roles AS (
  SELECT * FROM pg_roles WHERE rolname IN ('foodpg01_owner','foodpg01_writer','foodpg01_reader')
)
SELECT d.oid, guard.oid
FROM pg_database d, pg_class guard JOIN pg_namespace n ON n.oid=guard.relnamespace
WHERE d.datname=current_database() AND d.datname='foodpg02'
  AND d.datdba='postgres'::regrole AND current_user=session_user AND current_user=:role
  AND current_setting('server_version_num')::integer / 10000 = 18
  AND current_setting('transaction_read_only')=:readonly
  AND current_setting('transaction_isolation')=:isolation
  AND inet_server_addr()='127.0.0.1' AND inet_server_port()=5432
  AND inet_client_addr()='127.0.0.1' AND inet_client_port()=:client
  AND pg_backend_pid()=:pid AND NOT pg_is_in_recovery()
  AND EXISTS (SELECT FROM pg_stat_ssl WHERE pid=pg_backend_pid() AND ssl)
  AND n.nspname='foodpg02_guard' AND n.nspowner='postgres'::regrole
  AND guard.relname='identity' AND guard.relkind='r' AND guard.relowner=n.nspowner
  AND NOT guard.relrowsecurity AND NOT guard.relhassubclass
  AND (SELECT count(*)=1 AND bool_and(marker=:marker) FROM foodpg02_guard.identity)
  AND (SELECT count(*) FROM roles)=3
  AND EXISTS (SELECT FROM pg_database WHERE datname='foodpg02_decoy' AND datallowconn)
  AND NOT EXISTS (SELECT FROM pg_default_acl)
  AND NOT EXISTS (
    SELECT FROM roles r WHERE NOT r.rolcanlogin OR r.rolsuper OR r.rolinherit
      OR r.rolcreaterole OR r.rolcreatedb OR r.rolreplication OR r.rolbypassrls
      OR EXISTS (SELECT FROM pg_auth_members WHERE member=r.oid OR roleid=r.oid)
      OR NOT has_database_privilege(r.oid,d.oid,'CONNECT')
      OR has_database_privilege(r.oid,d.oid,'TEMP,CONNECT WITH GRANT OPTION,CREATE WITH GRANT OPTION')
      OR has_database_privilege(r.oid,d.oid,'CREATE') <> (r.rolname='foodpg01_owner')
      OR EXISTS (SELECT FROM pg_database other WHERE other.oid<>d.oid AND
          (other.datdba=r.oid OR (other.datallowconn AND
          has_database_privilege(r.oid,other.oid,'CONNECT,CREATE,TEMP'))))
      OR EXISTS (SELECT FROM pg_namespace ns WHERE ns.nspname <> 'foodpg01_catalog'
          AND has_schema_privilege(r.oid,ns.oid,'CREATE'))
      OR NOT has_schema_privilege(r.oid,n.oid,'USAGE')
      OR NOT has_table_privilege(r.oid,guard.oid,'SELECT')
      OR has_table_privilege(r.oid,guard.oid,'DELETE,TRUNCATE,TRIGGER,MAINTAIN,SELECT WITH GRANT OPTION')
      OR has_any_column_privilege(r.oid,guard.oid,'INSERT,UPDATE,REFERENCES,SELECT WITH GRANT OPTION')
  )
  AND NOT EXISTS (
    SELECT FROM pg_class c JOIN pg_namespace ns ON ns.oid=c.relnamespace
    WHERE ns.nspname !~ '^pg_' AND ns.nspname NOT IN ('information_schema','foodpg01_catalog')
      AND c.relkind IN ('r','p','v','m','f','S') AND c.oid<>guard.oid
  )
"""


# Effective privileges alone cannot distinguish an intended direct grant from
# a redundant PUBLIC or third-party grant. Expand NULL to the server defaults.
_TARGET_ACL = """
WITH guard AS (
  SELECT c.oid, c.relowner, c.relacl, n.nspowner, n.nspacl
  FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
  WHERE n.nspname='foodpg02_guard' AND c.relname='identity'
), grants AS (
  SELECT 'database' AS scope, a.* FROM pg_database d,
    LATERAL aclexplode(coalesce(d.datacl,acldefault('d',d.datdba))) a
    WHERE d.datname=current_database()
  UNION ALL
  SELECT 'schema', a.* FROM guard g,
    LATERAL aclexplode(coalesce(g.nspacl,acldefault('n',g.nspowner))) a
  UNION ALL
  SELECT 'table', a.* FROM guard g,
    LATERAL aclexplode(coalesce(g.relacl,acldefault('r',g.relowner))) a
  UNION ALL
  SELECT 'column', a.* FROM guard g JOIN pg_attribute col ON col.attrelid=g.oid,
    LATERAL aclexplode(coalesce(col.attacl,acldefault('c',g.relowner))) a
)
SELECT scope, grantee::regrole::text, privilege_type, grantor='postgres'::regrole, is_grantable
FROM grants WHERE grantee<>'postgres'::regrole OR scope='column'
"""
_EXPECTED_ACL = {
    (scope, role, privilege, True, False)
    for role in _ROLES
    for scope, privilege in (("database", "CONNECT"), ("schema", "USAGE"), ("table", "SELECT"))
} | {("database", OWNER, "CREATE", True, False)}


def _options(target: Profile, role: str) -> dict[str, str]:
    secret = _private(_ROLES[role]).decode("ascii").removesuffix("\n")
    if not re.fullmatch("[a-zA-Z0-9]{32,128}", secret):
        raise RehearsalError("profile_rejected")
    return {
        "host": target.host,
        "hostaddr": "127.0.0.1",
        "port": str(target.port),
        "dbname": target.database,
        "user": role,
        "password": secret,
        "passfile": os.devnull,
        "sslmode": "verify-full",
        "sslrootcert": str(ROOT / "ca.crt"),
        "sslcertmode": "disable",
        "gssencmode": "disable",
        "require_auth": "scram-sha-256",
        "channel_binding": "require",
        "connect_timeout": "5",
        "tcp_user_timeout": "15000",
        "options": (
            "-c search_path=pg_catalog -c statement_timeout=15s "
            "-c lock_timeout=3s -c transaction_timeout=60s"
        ),
    }


@contextmanager
def connect(target: Profile, role: str, *, shared: bool = False) -> Iterator[Connection]:
    """Do not leak DBAPI messages. Preserve ambiguous completion for Store.apply."""
    if target != profile() or role not in _ROLES:
        raise RehearsalError("profile_rejected")
    try:
        engine = create_engine(
            "postgresql+psycopg://",
            connect_args=_options(target, role),
            poolclass=NullPool,
            hide_parameters=True,
        )
        try:
            with engine.connect() as conn:
                if shared:
                    # Acquire in a separate transaction. A SELECT in the data transaction
                    # would take its snapshot *before* acquiring the lock. NullPool closes
                    # this physical session, releasing the lock even on rollback.
                    with conn.begin():
                        conn.execute(text(_READ_ONLY))
                        identify(conn, target, READER)
                        acquired = conn.scalar(
                            text("SELECT pg_try_advisory_lock_shared(:key)"),
                            {"key": FOOD_UPDATE_ADVISORY_LOCK_KEY},
                        )
                        if acquired is not True:
                            raise RehearsalError("busy" if acquired is False else "lease_unknown")
                with conn.begin():
                    if role == READER:
                        conn.execute(text(_READ_ONLY))
                    yield conn
        finally:
            engine.dispose()
    except (OSError, UnicodeError):
        raise RehearsalError("profile_rejected") from None
    except SQLAlchemyError as exc:
        # Retry only structured transient failures. Missing SQLSTATE (including
        # some TLS/authentication failures) cannot prove a transient condition.
        state = getattr(exc.orig, "sqlstate", None) if isinstance(exc, DBAPIError) else None
        if isinstance(state, str) and state in ("08007", "40003"):
            raise RehearsalError("commit_unknown") from None
        if isinstance(state, str) and state in _TRANSIENT_STATES:
            raise RehearsalError("database_unavailable") from None
        raise RehearsalError("target_rejected") from None


def identify(conn: Connection, target: Profile, role: str) -> tuple[int, int]:
    """Match both ends of this connection before granting a catalog operation."""
    driver = conn.connection.driver_connection
    if driver is None:
        raise RehearsalError("wrong_target")
    raw = driver.pgconn
    if not raw.ssl_in_use:
        raise RehearsalError("wrong_target")
    with socket.fromfd(raw.socket, socket.AF_INET, socket.SOCK_STREAM) as peer:
        port = peer.getsockname()[1]
    identity = conn.execute(
        text(_TARGET),
        {
            "role": role,
            "marker": target.marker,
            "pid": raw.backend_pid,
            "client": port,
            "readonly": "on" if role == READER else "off",
            "isolation": "repeatable read" if role == READER else "read committed",
        },
    ).one_or_none()
    if identity is None:
        raise RehearsalError("wrong_target")
    grants = [tuple(row) for row in conn.execute(text(_TARGET_ACL))]
    if len(grants) != len(_EXPECTED_ACL) or set(grants) != _EXPECTED_ACL:
        raise RehearsalError("wrong_grants")
    return identity[0], identity[1]
