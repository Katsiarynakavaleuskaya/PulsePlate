"""No network, provider clients or application DB setup in the catalog-only worker."""

from __future__ import annotations

import asyncio
import threading
from pathlib import Path
from unittest.mock import create_autospec

import pytest
from sqlalchemy.exc import SQLAlchemyError

from core.food_apis.scheduler import DatabaseUpdateScheduler
from core.food_apis.scheduler_runtime import SchedulerConfigurationError
from core.food_sources.catalog_batch import Batch, candidate, controls, digest
from core.food_sources.catalog_postgres import RehearsalError, Store
from core.food_sources.catalog_refresh import Approved, Refresh

DATA = Path(__file__).parents[1] / "data"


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
    "fault", ["authority", "unknown", "changed", "schema", "volume", "too_big"]
)
def test_refuses_unapproved_sources(tmp_path: Path, fault: str) -> None:
    fixed = controls(DATA)
    batch = Batch(source="synthetic", version=1, rows=(fixed.rows[0],))
    refresh = _drop(tmp_path, batch if fault != "unknown" else fixed)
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
    assert not refresh()
    assert refresh.notice is not None and refresh.notice.reason == "input_rejected"
    assert not refresh()
    assert refresh.last_verified is None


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
    assert refresh.notice.affected == 1
    assert "secret_data" not in repr(refresh.notice)
    assert store.apply.call_count == attempts


def test_replay_and_partial_delivery(tmp_path: Path) -> None:
    food = controls(DATA).rows[0]
    batch = Batch(source="synthetic", version=1, rows=(food, food))
    refresh = _drop(tmp_path, batch)
    assert not refresh()
    assert refresh.notice is not None and refresh.notice.reason == "records_rejected"
    assert refresh.notice.affected == 2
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
    correction = Batch(source="synthetic", version=3, rows=(food,))
    store.latest_synthetic.return_value = candidate(correction, next_catalog)
    assert restarted() and restarted.notice is None
    store.apply.assert_not_called()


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
