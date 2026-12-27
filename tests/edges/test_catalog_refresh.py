"""No network, provider clients or application DB setup in the catalog-only worker."""

from __future__ import annotations

import asyncio
import os
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import cast
from unittest.mock import Mock, create_autospec

import pytest
from sqlalchemy.exc import SQLAlchemyError

from core.food_apis.scheduler import DatabaseUpdateScheduler
from core.food_apis import scheduler
from core.food_apis.scheduler_runtime import SchedulerConfigurationError
from core.food_sources.catalog_batch import Batch, candidate, controls, digest
from core.food_sources.catalog_postgres import RehearsalError, Store
from core.food_sources.catalog_refresh import Approved, Refresh

DATA = Path(__file__).parents[2] / "data"


def _drop(tmp_path: Path, batch: Batch) -> Refresh:
    approvals = tmp_path / "approved"
    inbox = tmp_path / "inbox"
    approvals.mkdir()
    inbox.mkdir()
    name = "synthetic-1.json"
    approval = Approved(
        policy="foodpg01.synthetic.v1",
        version=1,
        fingerprint=digest(batch),
        counts=(("food", len(batch.rows)),),
    )
    (inbox / name).write_bytes(batch.model_dump_json().encode())
    (approvals / name).write_bytes(approval.model_dump_json().encode())
    store = create_autospec(Store, instance=True)
    store.latest_synthetic.return_value = None
    store.apply.return_value = candidate(batch, None)
    return Refresh(inbox, approvals, store)


@pytest.mark.parametrize(
    "fault",
    ["authority", "unknown", "changed", "schema", "volume", "too_big", "duplicate", "space"],
)
def test_refuses_unapproved_sources(tmp_path: Path, fault: str) -> None:
    fixed = controls(DATA)
    batch = Batch(
        source="pro_control" if fault == "unknown" else "synthetic",
        version=1,
        rows=(fixed.rows[0],),
    )
    refresh = _drop(tmp_path, batch)
    policy = refresh.approvals / "synthetic-1.json"
    path = refresh.directory / policy.name
    if fault == "authority":
        refresh.approvals = refresh.directory
    elif fault == "changed":
        path.write_bytes(b"unexpected")
    elif fault == "schema":
        policy.unlink()
    elif fault == "volume":
        policy.write_bytes(policy.read_bytes().replace(b'"food",1', b'"food",2'))
    elif fault == "too_big":
        path.write_bytes(b"a" * (1024 * 1024 + 1))
    elif fault == "duplicate":
        policy.write_bytes(b'{"version":9,' + policy.read_bytes()[1:])
    elif fault == "space":
        policy.write_bytes(policy.read_bytes() + b" ")
    assert not refresh()
    assert refresh.notice is not None and refresh.notice.reason == "input_rejected"
    assert refresh.notice.received is None
    assert not refresh()
    assert refresh.last_verified is None
    cast(Mock, refresh.store.apply).assert_not_called()


@pytest.mark.parametrize(
    ("failure", "attempts", "action"),
    [
        (RehearsalError("busy"), 3, "inspect_failure"),
        (RehearsalError("commit_unknown"), 1, "reconcile"),
        (RehearsalError("secret_data"), 1, "review_target"),
        (SQLAlchemyError("secret_data"), 3, "inspect_failure"),
        (OSError("secret_data"), 3, "inspect_failure"),
    ],
)
def test_bounded_transient_attempts_and_sanitized_notices(
    tmp_path: Path, failure: Exception, attempts: int, action: str
) -> None:
    batch = Batch(source="synthetic", version=1, rows=(controls(DATA).rows[0],))
    refresh = _drop(tmp_path, batch)
    store = create_autospec(Store, instance=True)
    store.latest_synthetic.return_value = None
    store.apply.side_effect = failure
    refresh.store = store
    for _ in range(4):
        assert not refresh()
    assert refresh.notice is not None and refresh.notice.action == action
    assert refresh.notice.received == 1
    assert refresh.notice.rejected_occurrences is None
    assert refresh.notice.held_identities is None
    assert "secret_data" not in repr(refresh.notice)
    assert store.apply.call_count == attempts


def test_replay_and_partial_delivery(tmp_path: Path) -> None:
    food = controls(DATA).rows[0]
    batch = Batch(source="synthetic", version=1, rows=(food, food))
    refresh = _drop(tmp_path, batch)
    assert not refresh()
    assert refresh.notice is not None and refresh.notice.reason == "records_rejected"
    assert refresh.notice.received == 2
    assert refresh.notice.rejected_occurrences == 2
    assert refresh.notice.held_identities == 1
    store = create_autospec(Store, instance=True)
    rejected = candidate(batch, None)
    store.latest_synthetic.return_value = rejected
    refresh.store = store
    notice = refresh.notice
    assert not refresh()
    assert refresh.notice == notice
    assert refresh.last_verified == 1
    restarted = Refresh(refresh.directory, refresh.approvals, store)
    assert not restarted()
    assert restarted.notice == notice
    unrelated = Batch(source="synthetic", version=2, rows=(controls(DATA).rows[1],))
    next_catalog = candidate(unrelated, rejected)
    store.latest_synthetic.return_value = next_catalog
    assert not restarted()
    assert restarted.notice is not None and restarted.notice.action == "correct_records"
    assert restarted.notice.received == 1
    assert restarted.notice.rejected_occurrences == 0
    assert restarted.notice.held_identities == 1
    correction = Batch(source="synthetic", version=3, rows=(food,))
    store.latest_synthetic.return_value = candidate(correction, next_catalog)
    assert restarted() and restarted.notice is None
    store.apply.assert_not_called()


@pytest.mark.parametrize("fault", ["file", "directory_link", "dangling", "missing", "permission"])
def test_unavailable_input_cannot_appear_to_be_an_empty_inbox(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fault: str
) -> None:
    batch = Batch(source="synthetic", version=1, rows=(controls(DATA).rows[0],))
    refresh = _drop(tmp_path, batch)
    path = refresh.directory / "synthetic-1.json"
    if fault == "file":
        refresh.approvals = path
    elif fault == "directory_link":
        link = tmp_path / "link"
        link.symlink_to(refresh.approvals, target_is_directory=True)
        refresh.approvals = link
    elif fault == "permission":
        original = Path.lstat

        def unreadable(target: Path) -> os.stat_result:
            if target == path:
                raise PermissionError("secret_data")
            return original(target)

        monkeypatch.setattr(Path, "lstat", unreadable)
    else:
        path.unlink()
        if fault == "dangling":
            (refresh.approvals / path.name).unlink()
            path.symlink_to(tmp_path / "not-present")
    assert not refresh()
    assert refresh.notice is not None and refresh.notice.reason == "source_unavailable"
    assert refresh.notice.received is None
    assert "secret_data" not in repr(refresh.notice)


@pytest.mark.parametrize("side", ["approvals", "directory"])
@pytest.mark.parametrize("alias", ["linked_parent", "traversal"])
def test_rejects_alias_above_a_real_input_directory(tmp_path: Path, side: str, alias: str) -> None:
    batch = Batch(source="synthetic", version=1, rows=(controls(DATA).rows[0],))
    refresh = _drop(tmp_path, batch)
    original = refresh.approvals if side == "approvals" else refresh.directory
    parent = tmp_path / "alias"
    if alias == "linked_parent":
        parent.symlink_to(tmp_path, target_is_directory=True)
    else:
        parent.mkdir()
        parent = parent / ".."
    configured = parent / original.name
    assert not configured.is_symlink() and configured.samefile(original)
    setattr(refresh, side, configured)
    assert not refresh()
    assert refresh.notice is not None and refresh.notice.reason == "source_unavailable"
    assert refresh.last_verified is None


def test_failed_catalog_check_retries_at_short_interval(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = datetime(2026, 12, 27, tzinfo=timezone.utc)
    attempts: list[datetime] = []
    waits: list[float] = []

    def refresh() -> bool:
        attempts.append(clock)
        return len(attempts) == 2

    worker = DatabaseUpdateScheduler(
        update_interval_hours=24,
        retry_interval_minutes=5,
        install_signal_handlers=False,
        catalog_refresh=refresh,
    )

    async def advance(seconds: float) -> None:
        nonlocal clock
        waits.append(seconds)
        clock += timedelta(seconds=seconds)
        if len(waits) == 3:
            worker.is_running = False

    monkeypatch.setattr(scheduler, "now_utc", lambda: clock)
    monkeypatch.setattr(scheduler.asyncio, "sleep", advance)
    worker.is_running = True
    asyncio.run(worker._update_loop())
    assert waits == [300, 60, 60]
    assert len(attempts) == 2 and attempts[1] - attempts[0] == timedelta(minutes=5)
    assert worker.last_update_check == attempts[1]


def test_dedicated_worker_has_one_timer_and_no_provider_path(tmp_path: Path) -> None:
    batch = Batch(source="synthetic", version=1, rows=(controls(DATA).rows[0],))
    refresh = _drop(tmp_path, batch)
    worker = DatabaseUpdateScheduler(install_signal_handlers=False, catalog_refresh=refresh)
    assert worker.get_status()["databases"] == {}
    assert asyncio.run(worker._run_update_check())
    assert refresh.last_verified == 1
    assert asyncio.run(worker._run_update_check())
    with pytest.raises(SchedulerConfigurationError, match="no provider"):
        asyncio.run(worker.force_update())


@pytest.mark.parametrize("fails", [False, True])
def test_stop_waits_for_catalog_transaction(fails: bool, caplog: pytest.LogCaptureFixture) -> None:
    released = threading.Event()
    finished = threading.Event()

    async def exercise() -> None:
        loop = asyncio.get_running_loop()
        running = asyncio.Event()

        def task() -> bool:
            loop.call_soon_threadsafe(running.set)
            assert released.wait(timeout=5)
            finished.set()
            if fails:
                raise SQLAlchemyError("secret_data")
            return True

        worker = DatabaseUpdateScheduler(install_signal_handlers=False, catalog_refresh=task)
        await worker.start()
        try:
            await asyncio.wait_for(running.wait(), timeout=5)
            stopped = asyncio.create_task(worker.stop())
            await asyncio.sleep(0)
            assert not stopped.done()
        finally:
            released.set()
        await stopped
        assert finished.is_set()

    asyncio.run(exercise())
    assert "secret_data" not in caplog.text
    if fails:
        assert "Catalog rehearsal failed during shutdown" in caplog.text


def test_worker_exception_has_no_payload(caplog: pytest.LogCaptureFixture) -> None:
    def task() -> bool:
        raise RuntimeError("secret_data")

    worker = DatabaseUpdateScheduler(install_signal_handlers=False, catalog_refresh=task)
    assert not asyncio.run(worker._run_update_check())
    assert "Catalog rehearsal failed" in caplog.text
    assert "secret_data" not in caplog.text


def test_inbox_symlink_cannot_supply_approved_bytes(tmp_path: Path) -> None:
    batch = Batch(source="synthetic", version=1, rows=(controls(DATA).rows[0],))
    refresh = _drop(tmp_path, batch)
    inbox = refresh.directory / "synthetic-1.json"
    moved = tmp_path / "moved"
    inbox.rename(moved)
    inbox.symlink_to(moved)
    assert not refresh()
    assert refresh.notice is not None and refresh.notice.reason == "source_unavailable"
    assert refresh.last_verified is None
