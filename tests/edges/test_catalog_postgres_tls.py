"""Run serially on each new DB-02A installation, including the restored copy."""

from __future__ import annotations

import asyncio
import os
from collections import Counter
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import timedelta
from pathlib import Path
from threading import Event

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Connection
from sqlalchemy.exc import DBAPIError, SQLAlchemyError

from core.food_apis.scheduler import DatabaseUpdateScheduler
from core.food_sources import catalog_connection as tls
from core.food_sources import catalog_postgres as pg
from core.food_sources.catalog_batch import Batch, Catalog, controls, digest
from core.food_sources.catalog_refresh import Approved, Refresh
from core.food_sources.catalog_snapshot import Snapshots
from tests.edges.test_catalog_postgres import DATA, _synthetic_batches, assert_control


def require_feature(key: str) -> None:
    assert key == "foodpg02_tls"
    if os.getenv("FOODPG02_TEST") != "1":
        raise pytest.skip.Exception(f"feature_disabled:{key} needs isolated PostgreSQL 18")


def _deliver(refresh: Refresh, batch: Batch) -> None:
    name = f"synthetic-{batch.version}.json"
    approval = Approved(
        policy="foodpg01.synthetic.v1",
        version=batch.version,
        fingerprint=digest(batch),
        counts=tuple(sorted(Counter(r.kind for r in batch.rows).items())),
    )
    (refresh.approvals / name).write_bytes(approval.model_dump_json().encode())
    (refresh.directory / name).write_bytes(batch.model_dump_json().encode())


def _denials(saved: tls.Receipt) -> None:
    for role in (tls.OWNER, tls.WRITER, tls.READER):
        with tls.connect(saved.target, role) as conn:
            tls.identify(conn, saved.target, role)
            assert (
                conn.scalar(text("SELECT has_database_privilege('foodpg02_decoy','CONNECT')"))
                is False
            )
            if role != tls.OWNER:
                attempts = [
                    "UPDATE foodpg01_catalog.entries SET position=0 WHERE false",
                    "DELETE FROM foodpg01_catalog.links WHERE false",
                    "TRUNCATE foodpg01_catalog.links",
                    "CREATE TABLE foodpg01_catalog.other(x int)",
                    "SET ROLE foodpg01_owner",
                ]
                if role == tls.READER:
                    attempts.append("INSERT INTO foodpg01_catalog.links DEFAULT VALUES")
                for query in attempts:
                    with pytest.raises(DBAPIError) as refused, conn.begin_nested():
                        conn.execute(text(query))
                    assert getattr(refused.value.orig, "sqlstate", None) in ("42501", "25006")


@pytest.mark.integration
def test_direct_and_restored_catalog(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    require_feature("foodpg02_tls")
    saved = tls.receipt()
    _denials(saved)
    store = pg.Store(saved)
    fixed = controls(DATA)
    initial = store.read(1)
    assert store.apply(fixed) == initial
    with pytest.raises(pg.RehearsalError, match="already_initialized"):
        pg.prepare_tls(restored=False)
    with pytest.raises(pg.RehearsalError, match="wrong_schema"):
        pg.Store(saved.model_copy(update={"links": saved.links + 1})).read(1)
    snapshots = Snapshots(tmp_path / "snapshots")
    snapshots.publish(store, 1, "pro_control")
    pin = snapshots.pin()
    with pg._session(tls.READER, saved) as conn:
        assert_control(conn, pin)
    batches = list(_synthetic_batches())
    first, second = batches[:2]
    with pg._session(tls.WRITER, saved), ThreadPoolExecutor(max_workers=1) as other:
        with pytest.raises(pg.RehearsalError, match="busy"):
            other.submit(store.apply, first).result(timeout=30)
    refresh = Refresh(tmp_path / "input", tmp_path / "approved", store)
    refresh.directory.mkdir()
    refresh.approvals.mkdir()
    worker = DatabaseUpdateScheduler(install_signal_handlers=False, catalog_refresh=refresh)
    worker.update_interval = timedelta(0)
    recorded = Event()
    finish = Event()
    record = pg._record

    def pause_before_commit(receipt: tls.Receipt, catalog: Catalog) -> None:
        record(receipt, catalog)
        recorded.set()
        assert finish.wait(timeout=30)

    def tick() -> bool:
        complete: bool = asyncio.run(worker._run_update_check())
        return complete

    _deliver(refresh, first)
    contender = Refresh(refresh.directory, refresh.approvals, store)
    with monkeypatch.context() as patch, ThreadPoolExecutor(max_workers=1) as pool:
        patch.setattr(pg, "_record", pause_before_commit)
        writing = pool.submit(tick)
        try:
            assert recorded.wait(timeout=30)
            assert not contender()
            assert contender.notice is not None and contender.notice.reason == "busy"
            assert contender.notice.action == "retry"
            with pytest.raises(pg.RehearsalError, match="busy"):
                snapshots.activate(store, 1, "pro_control")
            assert snapshots.pin() == pin
        finally:
            finish.set()
        assert writing.result(timeout=30)
    assert contender() and contender.last_verified == refresh.last_verified == 1
    _deliver(refresh, second)
    assert asyncio.run(worker._run_update_check())
    assert refresh.last_verified == 2 and refresh.notice is None
    assert asyncio.run(worker._run_update_check())
    assert Refresh(refresh.directory, refresh.approvals, store)()
    assert store.apply(second) == store.read(3)
    with pytest.raises(pg.RehearsalError, match="version_conflict"):
        store.apply(Batch(source="synthetic", version=2, rows=first.rows))
    with pytest.raises(pg.RehearsalError, match="version_gap"):
        store.apply(batches[3])
    save = pg._save

    def interrupt(conn: Connection, catalog: Catalog) -> None:
        save(conn, catalog)
        raise SQLAlchemyError("controlled interruption")

    with monkeypatch.context() as patch:
        patch.setattr(pg, "_save", interrupt)
        with pytest.raises(pg.RehearsalError, match="target_rejected"):
            store.apply(batches[2])
    with pytest.raises(pg.RehearsalError, match="version_absent"):
        store.read(4)
    original = pg._session

    @contextmanager
    def lost_ack(role: str, schema: pg.Installation | tls.Receipt) -> Iterator[Connection]:
        with original(role, schema) as conn:
            yield conn
        if role == tls.WRITER:
            raise SQLAlchemyError("controlled loss after commit")

    with monkeypatch.context() as patch:
        patch.setattr(pg, "_session", lost_ack)
        assert store.apply(batches[2]) == store.read(4)

    @contextmanager
    def expired(role: str, schema: pg.Installation | tls.Receipt) -> Iterator[Connection]:
        with original(role, schema) as conn:
            yield conn
        if role == tls.WRITER:
            raise tls.DeadlineExceeded("deadline")

    with monkeypatch.context() as patch:
        patch.setattr(pg, "_session", expired)
        with pytest.raises(tls.DeadlineExceeded, match="deadline"):
            store.apply(batches[3])
    checkpoint = tls.checkpoint()
    assert checkpoint is not None and checkpoint.fingerprint == digest(store.read(5))
    for batch in batches[4:]:
        store.apply(batch)
    scaled = store.read(12)
    assert len(scaled.visible) == 2800 and not scaled.holds
    with pg._session(tls.READER, saved) as conn:
        assert (
            conn.scalar(text("SELECT count(*) FROM foodpg01_catalog.links WHERE generation=12"))
            == 10157
        )
        assert conn.scalar(text("SELECT count(*) FROM foodpg01_catalog.generations")) == 12
    replace = os.replace
    swaps: list[Path] = []

    def swap(source: str, destination: Path) -> None:
        if destination == snapshots.root / "current":
            with pytest.raises(pg.RehearsalError, match="busy"), pg._session(tls.WRITER, saved):
                pytest.fail("writer admitted during pointer replacement")
            swaps.append(destination)
        replace(source, destination)

    with monkeypatch.context() as patch:
        patch.setattr(os, "replace", swap)
        snapshots.publish(store, 12, "pro_control")
        assert pin.catalog == initial
        assert snapshots.pin().catalog == scaled
        with monkeypatch.context() as damaged:
            damaged.setattr(tls, "checkpoint", lambda: checkpoint)
            assert store.read(1) == initial
            with pytest.raises(pg.RehearsalError, match="commit_unknown"):
                snapshots.publish(store, 1, "pro_control")
            with pytest.raises(pg.RehearsalError, match="commit_unknown"):
                snapshots.activate(store, 1, "pro_control")
            assert snapshots.pin().catalog == scaled
        snapshots.activate(store, 1, "pro_control")
    assert len(swaps) == 2
    assert snapshots.pin() == pin

    # Drop this client's physical session after the final SQL read. The
    # coordinating filesystem guard must still prevent a new checkpoint.
    active: list[Connection] = []
    prior = tls.checkpoint()
    assert prior is not None

    @contextmanager
    def capture(
        role: str, schema: pg.Installation | tls.Receipt, *, shared: bool = False
    ) -> Iterator[Connection]:
        with original(role, schema, shared=shared) as conn:
            assert shared and role == tls.READER
            active.append(conn)
            yield conn

    def disconnect(source: str | Path, destination: Path) -> None:
        if not str(source).endswith(".previous"):
            driver = active[-1].connection.driver_connection
            assert driver is not None
            driver.close()
            with pytest.raises(pg.RehearsalError, match="busy"):
                tls.remember(checkpoint)
        replace(source, destination)

    with monkeypatch.context() as patch:
        patch.setattr(pg, "_session", capture)
        patch.setattr(os, "replace", disconnect)
        with pytest.raises(pg.RehearsalError, match="target_rejected|database_unavailable"):
            snapshots.activate(store, 12, "pro_control")
    assert len(active) == 1 and active[0].closed
    assert tls.checkpoint() == prior and snapshots.pin() == pin
    _deliver(refresh, batches[-1])
    unapproved = refresh.directory / "synthetic-12.json"
    unapproved.write_bytes(batches[-1].model_dump_json().encode())
    refused = Refresh(refresh.directory, refresh.approvals, store)
    assert not refused() and refused.notice is not None
    assert refused.notice.action == "review_batch"
    hold = Batch(source="synthetic", version=12, rows=(fixed.rows[10],))
    _deliver(refresh, hold)
    restarted = Refresh(refresh.directory, refresh.approvals, store)
    assert not restarted() and restarted.notice is not None
    assert restarted.notice.action == "correct_records"
    held = store.read(13)
    assert held.holds and len(held.visible) == len(scaled.visible)
    repair = Batch(source="synthetic", version=13, rows=fixed.rows)
    _deliver(refresh, repair)
    assert restarted() and store.read(14).holds == ()
