"""Offline controls for the sole test TCP target. Native proof runs separately."""

from __future__ import annotations

import asyncio
import os
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from sqlalchemy.exc import DBAPIError

from core.food_apis.scheduler import DatabaseUpdateScheduler
from core.food_sources import catalog_connection as tls
from core.food_sources import catalog_postgres as pg
from core.food_sources.catalog_batch import Batch, candidate, controls, digest
from core.food_sources.catalog_refresh import Refresh
from core.food_sources.catalog_snapshot import Snapshots


@pytest.fixture
def sandbox(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    for key in list(os.environ):
        if key.startswith("PG") or key in ("FOODPG01_TEST", "SSL_CERT_FILE", "SSL_CERT_DIR"):
            monkeypatch.delenv(key)
    monkeypatch.setattr(tls, "ROOT", tmp_path)
    monkeypatch.setattr(tls.pq, "version", lambda: 180006)
    tmp_path.chmod(0o700)
    for name, body in [("ca.crt", "sample"), ("marker", "a" * 64), ("reader", "b" * 48)]:
        path = tmp_path / name
        path.write_text(body + "\n", encoding="ascii")
        path.chmod(0o600)
    return tmp_path


@pytest.mark.parametrize(
    "key",
    [
        "PGHOSTADDR",
        "PGHOST",
        "PGSERVICE",
        "PGSERVICEFILE",
        "PGOPTIONS",
        "PGSSLMODE",
        "PGSSLROOTCERT",
        "PGPASSFILE",
        "PGUSER",
        "PGPASSWORD",
        "SSL_CERT_FILE",
        "FOODPG01_TEST",
    ],
)
def test_no_ambient_route(sandbox: Path, monkeypatch: pytest.MonkeyPatch, key: str) -> None:
    monkeypatch.setenv("DATABASE_URL", "never_used")
    assert tls.profile().database == "foodpg02"
    monkeypatch.setenv(key, "never_used")
    with pytest.raises(pg.RehearsalError, match="profile_rejected"):
        tls.profile()


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("destination", "staging"),
        ("destination", "managed"),
        ("host", "pool"),
        ("host", "localhost,other"),
        ("database", "defaultdb"),
        ("database", "foodpg01"),
        ("database", "postgres"),
        ("port", 6432),
        ("sslmode", "require"),
        ("url", "arbitrary"),
    ],
)
def test_closed_profile(sandbox: Path, field: str, value: object) -> None:
    with pytest.raises(ValueError):
        tls.Profile.model_validate({**tls.profile().model_dump(), field: value})


def test_private_inputs(sandbox: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    marker = sandbox / "marker"
    valid = marker.read_bytes()
    marker.chmod(0o644)
    with pytest.raises(tls.RehearsalError, match="profile_rejected"):
        tls.profile()
    marker.unlink()
    marker.symlink_to(sandbox / "ca.crt")
    with pytest.raises(tls.RehearsalError, match="profile_rejected"):
        tls.profile()
    marker.unlink()
    marker.write_bytes(valid)
    marker.chmod(0o600)
    assert tls.profile().marker == "a" * 64
    sandbox.chmod(0o755)
    with pytest.raises(tls.RehearsalError, match="profile_rejected"):
        tls.profile()
    sandbox.chmod(0o700)
    assert tls.profile().marker == "a" * 64
    monkeypatch.setattr(tls.pq, "version", lambda: 150001)
    with pytest.raises(tls.RehearsalError, match="profile_rejected"):
        tls.profile()


@pytest.fixture
def connected(sandbox: Path, monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    for role, character in (("writer", "c"), ("owner", "d")):
        secret = sandbox / role
        secret.write_text(character * 40, encoding="ascii")
        secret.chmod(0o600)
    factory = MagicMock()
    monkeypatch.setattr(tls, "create_engine", factory)
    peer = MagicMock()
    peer.return_value.__enter__.return_value.getsockname.return_value = ("127.0.0.1", 24501)
    monkeypatch.setattr(tls.socket, "fromfd", peer)
    conn = factory.return_value.connect.return_value.__enter__.return_value
    conn.connection.driver_connection.pgconn.ssl_in_use = True
    conn.connection.driver_connection.pgconn.backend_pid = 321
    conn.execute.return_value.one_or_none.return_value = (41, 42)
    conn.execute.return_value.__iter__.return_value = tuple(tls._EXPECTED_ACL)
    return factory


def test_direct_transport_checks(connected: MagicMock, sandbox: Path) -> None:
    target = pg.probe()
    assert connected.call_count == 3
    for call in connected.call_args_list:
        assert "b" * 48 not in call.args[0]
        assert call.kwargs["poolclass"] is tls.NullPool and call.kwargs["hide_parameters"]
        params = call.kwargs["connect_args"]
        assert params["host"] == "localhost" and params["hostaddr"] == "127.0.0.1"
        assert params["port"] == "5432" and params["dbname"] == "foodpg02"
        assert params["sslmode"] == "verify-full" and params["gssencmode"] == "disable"
        assert params["channel_binding"] == "require" and params["require_auth"] == "scram-sha-256"
        assert params["sslcertmode"] == "disable" and params["passfile"] == os.devnull
        assert params["sslrootcert"] == str(sandbox / "ca.crt")
        assert params["connect_timeout"] == "5"
        assert "transaction_timeout=60s" in params["options"]
    engine = connected.return_value
    assert engine.dispose.call_count == 3
    conn = engine.connect.return_value.__enter__.return_value
    assert conn.execute.call_args_list[-2].args[1]["readonly"] == "on"
    assert conn.execute.call_args_list[-2].args[1]["client"] == 24501
    conn.execute.return_value.one_or_none.side_effect = [(1, 2), (1, 3), (1, 2), None]
    for _ in range(2):
        with pytest.raises(tls.RehearsalError, match="wrong_target"):
            pg.probe()
    conn.connection.driver_connection.pgconn.ssl_in_use = False
    with pytest.raises(tls.RehearsalError, match="wrong_target"):
        pg.probe()
    assert engine.dispose.call_count == 8
    conn.connection.driver_connection.pgconn.ssl_in_use = True
    conn.execute.return_value.one_or_none.side_effect = None
    with pytest.raises(tls.RehearsalError, match="profile_rejected"), tls.connect(target, "other"):
        pytest.fail("unknown login")
    reader = sandbox / "reader"
    reader.write_text("invalid", encoding="ascii")
    with pytest.raises(tls.RehearsalError, match="profile_rejected"):
        pg.probe()
    reader.unlink()
    with pytest.raises(tls.RehearsalError, match="profile_rejected"):
        pg.probe()
    conn.connection.driver_connection = None
    with pytest.raises(tls.RehearsalError, match="wrong_target"):
        pg.probe()
    connected.side_effect = tls.SQLAlchemyError("driver-canary")
    with pytest.raises(tls.RehearsalError, match="^target_rejected$"):
        pg.probe()


def _configure(factory: MagicMock) -> MagicMock:
    conn: MagicMock = factory.return_value.connect.return_value.__enter__.return_value

    def execute(query: object, params: object = None) -> MagicMock:
        result = MagicMock()
        if str(query) == tls._TARGET_ACL:
            result.__iter__.return_value = tuple(tls._EXPECTED_ACL)
        elif str(query) == pg._INSTALLATION:
            result.one_or_none.return_value = (101, 102, 103, 104, 105)
        else:
            result.one_or_none.return_value = (41, 42)
        return result

    def scalar(query: object, params: object = None) -> object:
        if str(query) == pg._STRUCTURE:
            return "canonical"
        if "to_regnamespace" in str(query) or "max(" in str(query):
            return None
        if "count(*)" in str(query) and str(query) != pg._GRANTS:
            return 1
        return True

    conn.execute.side_effect = execute
    conn.scalar.side_effect = scalar
    return conn


def test_installation_and_locked_identity(
    sandbox: Path, connected: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    conn = _configure(connected)
    saved = pg.prepare_tls(restored=False)
    assert saved == tls.receipt()
    path = sandbox / "receipt.json"
    assert path.stat().st_mode & 0o777 == 0o600
    with pytest.raises(tls.RehearsalError, match="already_initialized"):
        pg.prepare_tls(restored=False)
    with pytest.raises(FileExistsError):
        tls.save_receipt(saved)
    with pytest.raises(tls.RehearsalError, match="wrong_schema"):
        pg.Store(saved.model_copy(update={"owner_oid": 4})).read(1)
    with pg._session(tls.WRITER, saved):
        pass
    conn.scalar.side_effect = [False, True, ""]
    for reason in ("wrong_grants", "wrong_schema"):
        with pytest.raises(tls.RehearsalError, match=reason):
            pg.Store(saved).read(1)
    conn.scalar.side_effect = [True, "changed"]
    with pytest.raises(tls.RehearsalError, match="wrong_schema"):
        pg.Store(saved).read(1)
    path.write_bytes(path.read_bytes() + b" ")
    with pytest.raises(tls.RehearsalError, match="receipt_invalid"):
        tls.receipt()
    path.unlink()
    conn.scalar.side_effect = [True, "collision"]
    with pytest.raises(tls.RehearsalError, match="schema_collision"):
        pg.prepare_tls(restored=False)
    _configure(connected)
    fixed = candidate(controls(Path(__file__).parents[2] / "data"), None)
    monkeypatch.setattr(pg, "_load", lambda connection, g: fixed)
    for name, value in [("restore.sha256", "b" * 64), ("structure.sha256", saved.structure)]:
        (sandbox / name).write_text(value, encoding="ascii")
        (sandbox / name).chmod(0o600)
    with pytest.raises(tls.RehearsalError, match="restore_mismatch"):
        pg.prepare_tls(restored=True)
    assert not path.exists()
    (sandbox / "restore.sha256").write_text(digest(fixed), encoding="ascii")
    restored = pg.prepare_tls(restored=True)
    assert restored == saved
    assert tls.checkpoint() == tls.Checkpoint(
        installation=digest(restored), generation=1, fingerprint=digest(fixed)
    )
    conn.scalar.side_effect = [1, 2]
    pg._reconcile(conn, saved)
    with pytest.raises(tls.RehearsalError, match="commit_unknown"):
        pg._reconcile(conn, saved)
    checkpoint = sandbox / "checkpoint.json"
    checkpoint.write_bytes(checkpoint.read_bytes() + b" ")
    with pytest.raises(tls.RehearsalError, match="commit_unknown"):
        tls.checkpoint()
    checkpoint.write_bytes(b"broken")
    with pytest.raises(tls.RehearsalError, match="commit_unknown"):
        tls.checkpoint()
    (sandbox / "marker").write_bytes(b"not-an-id")
    with pytest.raises(tls.RehearsalError, match="profile_rejected"):
        tls.profile()


@pytest.mark.parametrize(
    ("state", "action", "attempts"),
    [
        ("42P01", "review_target", 1),
        ("42501", "review_target", 1),
        ("28P01", "review_target", 1),
        ("08004", "review_target", 1),
        (None, "review_target", 1),
        ("08007", "reconcile", 1),
        ("40003", "reconcile", 1),
        ("55P03", "retry", 2),
    ],
)
def test_scheduler_retries_only_known_transient_states(
    connected: MagicMock, sandbox: Path, state: str | None, action: str, attempts: int
) -> None:
    conn = _configure(connected)
    saved = pg.prepare_tls(restored=False)
    fixed = candidate(controls(Path(__file__).parents[2] / "data"), None)
    verified = MagicMock()
    verified.publication.return_value = nullcontext(lambda: fixed)
    snapshots = Snapshots(sandbox / "versions")
    fingerprint = snapshots.publish(verified, 1, "pro_control")
    refresh = Refresh(sandbox / "inbox", sandbox / "approvals", pg.Store(saved))
    worker = DatabaseUpdateScheduler(install_signal_handlers=False, catalog_refresh=refresh)

    class DriverError(Exception):
        sqlstate = state

    connected.reset_mock()
    conn.execute.side_effect = DBAPIError(None, None, DriverError("private-driver-canary"))
    for _ in range(2):
        assert not asyncio.run(worker._run_update_check())
        assert refresh.notice is not None and refresh.notice.action == action
        assert "private-driver-canary" not in repr(refresh.notice)
    assert connected.call_count == attempts
    assert digest(snapshots.pin().catalog) == fingerprint


@pytest.mark.parametrize("damage", ["missing", "malformed", "unreadable"])
def test_reconciliation_identifies_damaged_prior_approval(
    connected: MagicMock, sandbox: Path, damage: str
) -> None:
    _configure(connected)
    store = MagicMock(schema=pg.prepare_tls(restored=False))
    fixed = controls(Path(__file__).parents[2] / "data")
    batch = Batch(source="synthetic", version=1, rows=(fixed.rows[0],))
    store.latest_synthetic.return_value = candidate(batch, None)
    refresh = Refresh(sandbox / "inbox", sandbox / "approvals", store, last_verified=1)
    refresh.directory.mkdir()
    refresh.approvals.mkdir()
    name = "synthetic-1.json"
    (refresh.directory / name).write_bytes(batch.model_dump_json().encode())
    if damage == "malformed":
        (refresh.approvals / name).write_bytes(b"damaged")
    if damage == "unreadable":
        (refresh.approvals / name).mkdir()
    assert not refresh() and not refresh()
    assert refresh.notice is not None
    assert refresh.notice.version == 1 and refresh.notice.action == "reconcile"
    store.latest_synthetic.assert_called_once()
    store.apply.assert_not_called()


@pytest.mark.parametrize(
    "grant",
    [
        ("database", "-", "CONNECT", True, False),
        ("schema", "-", "USAGE", True, False),
        ("table", "-", "SELECT", True, False),
        ("column", "-", "SELECT", True, False),
        ("table", "another_role", "SELECT", True, False),
        ("schema", tls.READER, "USAGE", True, True),
        ("database", tls.WRITER, "CONNECT", False, False),
    ],
)
def test_target_requires_exact_direct_grants(
    connected: MagicMock, grant: tuple[str, str, str, bool, bool]
) -> None:
    conn = connected.return_value.connect.return_value.__enter__.return_value
    pg.probe()
    valid = (grant[0], grant[1], grant[2], True, False)
    rows = (tls._EXPECTED_ACL - {valid}) | {grant}
    conn.execute.return_value.__iter__.return_value = tuple(rows)
    with pytest.raises(tls.RehearsalError, match="wrong_grants"):
        pg.probe()


def test_shared_reader_lease_precedes_data_transaction(connected: MagicMock) -> None:
    conn = _configure(connected)
    saved = pg.prepare_tls(restored=False)
    store = pg.Store(saved)
    conn.reset_mock()
    assert store.latest_synthetic() is None
    operations = [str(c.args[0]) if c.args else c[0] for c in conn.mock_calls]
    lease = operations.index("SELECT pg_try_advisory_lock_shared(:key)")
    lock = operations.index(pg._LOCK + " IN ACCESS SHARE MODE")
    assert operations[:lease].count("begin") == 1
    assert operations[lease:lock].count("begin") == 1
    assert conn.begin.return_value.__exit__.call_count == 2
    conn.scalar.side_effect = [False, None]
    for reason in ("busy", "lease_unknown"):
        with pytest.raises(tls.RehearsalError, match=reason):
            store.latest_synthetic()
