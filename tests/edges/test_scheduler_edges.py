import asyncio
import json
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import AsyncMock, call
from typing import Any, Callable, NoReturn

import pytest


def test_scheduler_update_loop_error_branch(monkeypatch: pytest.MonkeyPatch) -> None:
    from core.food_apis.scheduler import DatabaseUpdateScheduler

    sched = DatabaseUpdateScheduler(update_interval_hours=1)
    sched.is_running = True

    # Make _should_check_for_updates raise to hit except in _update_loop
    def throw_error(_: Any) -> NoReturn:
        raise RuntimeError("boom")

    monkeypatch.setattr(
        sched,
        "_should_check_for_updates",
        throw_error,
    )

    # Make asyncio.sleep return immediately
    async def fast_sleep(_: float) -> None:  # noqa: D401
        # Stop after first loop iteration
        sched.is_running = False
        return None

    monkeypatch.setattr(asyncio, "sleep", fast_sleep)

    asyncio.run(sched._update_loop())


def test_scheduler_signal_handler_invocation(monkeypatch: pytest.MonkeyPatch):
    from core.food_apis import scheduler as schedmod
    from core.food_apis.scheduler import DatabaseUpdateScheduler

    captured: dict[str, Callable[..., Any]] = {}

    def fake_signal(sig: Any, handler: Callable[..., Any]):  # noqa: D401
        captured[str(sig)] = handler
        return None

    monkeypatch.setattr(schedmod.signal, "signal", fake_signal)

    # Intercept create_task to avoid running real stop
    created = {}

    def fake_create_task(coro: Any) -> None:  # noqa: D401
        created["task"] = coro
        # Close coroutine to avoid unawaited warnings without running it
        if hasattr(coro, "close"):
            coro.close()
        return None

    monkeypatch.setattr(asyncio, "create_task", fake_create_task)

    # Instantiation sets up handler and registers it
    _ = DatabaseUpdateScheduler(update_interval_hours=1)

    # RU: В тестах signal handlers не устанавливаются (ранний return в _setup_signal_handlers).
    # EN: In test runtime signal handlers are not set up (early return in _setup_signal_handlers).
    assert captured == {}


def _use_local_lease(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.setenv("FOOD_UPDATE_SCHEDULER_MODE", "in_process_dev")
    monkeypatch.delenv("DATABASE_URL", raising=False)


def test_due_worker_refreshes_exact_usda_records_under_one_lease(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from core.food_apis.scheduler import DatabaseUpdateScheduler
    from core.food_apis.unified_db import COMMON_FOODS_MANIFEST, UnifiedFoodItem
    from core.food_apis.usda_client import USDAFoodItem
    from tests.helpers.fast_update_stubs import make_common_foods_envelope

    _use_local_lease(monkeypatch)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("UNIFIED_DB_COMMON_SLEEP_MS", "0")
    scheduler = DatabaseUpdateScheduler(install_signal_handlers=False)
    manager = scheduler.update_manager
    db = manager.unified_db
    cache = db.cache_dir / "common_foods.json"
    warm = make_common_foods_envelope()
    cache.write_text(json.dumps(warm), encoding="utf-8")
    for key, fdc_id in COMMON_FOODS_MANIFEST.items():
        db._memory_cache[f"usda_{fdc_id}"] = UnifiedFoodItem(**warm["items"][key])
    due = AsyncMock(return_value={"usda": True, "openfoodfacts": False})
    monkeypatch.setattr(manager, "check_for_updates", due)

    async def fresh_record(fdc_id: int) -> USDAFoodItem:
        return USDAFoodItem(
            fdc_id=fdc_id,
            description=f"Fresh {fdc_id}",
            food_category="Fixture",
            nutrients_per_100g={"protein_g": 8.0, "iron_mg": 1.0, "carbs_g": 0.0},
            data_type="SR Legacy",
            publication_date="2019-04-01",
        )

    details = AsyncMock(side_effect=fresh_record)
    monkeypatch.setattr(db.usda_client, "get_food_details", details)
    off = AsyncMock(side_effect=AssertionError("OFF is not due"))
    monkeypatch.setattr(manager, "_update_off_database", off)

    async def scenario() -> None:
        try:
            assert await scheduler._run_update_check() is True
            assert scheduler.last_update_check is not None
            assert await scheduler._run_update_check() is True
            due.assert_awaited_once()
            assert details.await_args_list == [call(fid) for fid in COMMON_FOODS_MANIFEST.values()]
            off.assert_not_awaited()
            items = json.loads(cache.read_text(encoding="utf-8"))["items"]
            assert items["chicken_breast"]["nutrients_per_100g"]["protein_g"] == 8.0
            assert manager.versions["usda"].checksum == manager._calculate_checksum(items)
            assert manager.versions["usda"].metadata["update_type"] == "scheduled"
        finally:
            await manager.close()

    asyncio.run(scenario())


def test_contended_or_failed_lease_prevents_due_check_and_provider_calls(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from core.food_apis import scheduler_runtime
    from core.food_apis.scheduler import DatabaseUpdateScheduler
    from core.food_apis.update_manager import run_scheduled_update

    _use_local_lease(monkeypatch)
    monkeypatch.chdir(tmp_path)
    scheduler = DatabaseUpdateScheduler(install_signal_handlers=False)
    manager = scheduler.update_manager
    due = AsyncMock(return_value={"usda": True, "openfoodfacts": True})
    mutation = AsyncMock()
    details = AsyncMock()
    monkeypatch.setattr(manager, "check_for_updates", due)
    monkeypatch.setattr(manager, "update_database", mutation)
    monkeypatch.setattr(manager.unified_db.usda_client, "get_food_details", details)

    async def competing_owner() -> None:
        assert await scheduler._run_update_check() is False
        with pytest.raises(scheduler_runtime.UpdateLeaseContended):
            await run_scheduled_update(manager)

    async def scenario() -> None:
        try:
            await scheduler_runtime.run_with_update_lease(competing_owner)
            fail = AsyncMock(side_effect=scheduler_runtime.UpdateLeaseAcquireError("unavailable"))
            monkeypatch.setattr(scheduler_runtime, "_run_with_local_lease", fail)
            assert await scheduler._run_update_check() is False
            with pytest.raises(scheduler_runtime.UpdateLeaseAcquireError):
                await run_scheduled_update(manager)
            assert scheduler.last_update_check is None
            due.assert_not_awaited()
            mutation.assert_not_awaited()
            details.assert_not_awaited()
        finally:
            await manager.close()

    asyncio.run(scenario())


@pytest.mark.parametrize("standalone_first", [True, False])
def test_unchanged_scheduled_usda_refresh_advances_only_shared_due_time(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, standalone_first: bool
) -> None:
    from core.food_apis.scheduler import DatabaseUpdateScheduler
    from core.food_apis.update_manager import DatabaseVersion, run_scheduled_update
    from tests.helpers.fast_update_stubs import make_common_foods_envelope

    _use_local_lease(monkeypatch)
    monkeypatch.chdir(tmp_path)
    now = datetime(2026, 12, 27, 13, 0, tzinfo=timezone.utc)
    monkeypatch.setattr("core.food_apis.update_manager.now_utc", lambda: now)
    monkeypatch.setattr("core.food_apis.scheduler.now_utc", lambda: now)
    monkeypatch.setattr("core.food_apis.update_manager.OFF_AVAILABLE", False)
    worker = DatabaseUpdateScheduler(install_signal_handlers=False)
    other = DatabaseUpdateScheduler(install_signal_handlers=False)
    manager = worker.update_manager
    snapshot = make_common_foods_envelope()
    cache = manager.unified_db.cache_dir / "common_foods.json"
    cache.write_text(json.dumps(snapshot), encoding="utf-8")
    baseline = DatabaseVersion(
        source="usda",
        version="v2-baseline",
        last_updated="2026-12-25T13:00:00+00:00",
        record_count=len(snapshot["items"]),
        checksum=manager._calculate_checksum(snapshot["items"]),
        metadata={"update_type": "scheduled"},
    )
    manager.versions["usda"] = baseline
    manager._save_versions()
    before = manager.versions_file.read_bytes()
    acquisition = AsyncMock(return_value=snapshot)
    for owner in (manager, other.update_manager):
        monkeypatch.setattr(owner.unified_db, "_acquire_common_foods_envelope", acquisition)

    async def scenario() -> None:
        try:
            manual = await worker.force_update("usda")
            assert manual["usda"].success
            assert manual["usda"].old_version == manual["usda"].new_version == baseline.version
            assert manager.versions_file.read_bytes() == before
            assert manager.versions["usda"] == baseline
            acquisition.assert_not_awaited()

            if standalone_first:
                standalone = await run_scheduled_update(other.update_manager)
                assert standalone["usda"].success
                assert standalone["usda"].new_version == baseline.version
                assert await worker._run_update_check()
            else:
                assert await worker._run_update_check()
                assert await run_scheduled_update(other.update_manager) == {}

            acquisition.assert_awaited_once_with()
            for owner in (manager, other.update_manager):
                observed = owner.versions["usda"]
                assert observed.version == baseline.version
                assert observed.checksum == baseline.checksum
                assert observed.last_updated == now.isoformat()
                assert observed.metadata == baseline.metadata
                assert not await owner._check_usda_updates()
            assert manager._load_versions() == manager.versions
        finally:
            await manager.close()
            await other.update_manager.close()

    asyncio.run(scenario())


def test_force_update_never_logs_an_arbitrary_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    import logging
    from core.food_apis import scheduler
    from core.food_apis.update_manager import DatabaseUpdateManager

    _use_local_lease(monkeypatch)

    def create_manager(*, update_interval_hours: int) -> DatabaseUpdateManager:
        return DatabaseUpdateManager(tmp_path, update_interval_hours=update_interval_hours)

    monkeypatch.setattr(scheduler, "DatabaseUpdateManager", create_manager)
    instance = scheduler.DatabaseUpdateScheduler(install_signal_handlers=False)
    marker = "private-operator-query"
    try:
        with caplog.at_level(logging.INFO):
            result = asyncio.run(instance.force_update(marker))
        assert not result[marker].success
        assert marker not in caplog.text
    finally:
        asyncio.run(instance.update_manager.close())
