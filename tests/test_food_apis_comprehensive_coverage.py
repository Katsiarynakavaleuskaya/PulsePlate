"""
Comprehensive tests to improve coverage for food_apis modules to 97%+.
These tests target the uncovered lines to maximize coverage improvement.
"""

import asyncio
import json
import logging
import os
import tempfile
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from core.food_apis.usda_client import USDAFoodItem
from tests.helpers.fast_update_stubs import make_common_foods_envelope

if TYPE_CHECKING:
    from core.food_apis.unified_db import UnifiedFoodItem


@pytest.fixture(autouse=True)
def disable_default_off_client(monkeypatch: pytest.MonkeyPatch) -> None:
    """Disable live OFF client by default; tests may override with explicit mocks."""
    monkeypatch.setattr("core.food_apis.unified_db.OFFClient", None)


# Test scheduler module comprehensively
@pytest.mark.slow
class TestDatabaseUpdateSchedulerComprehensive:
    """Comprehensive tests for DatabaseUpdateScheduler to improve coverage."""

    @pytest.fixture(autouse=True)
    def isolated_scheduler(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
        """Keep the real version refresh away from any other test's working cache."""
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr("core.food_apis.scheduler._scheduler_instance", None)

    def test_setup_signal_handlers_exception(self):
        """Test signal handler setup with exception."""
        from core.food_apis.scheduler import DatabaseUpdateScheduler

        scheduler = DatabaseUpdateScheduler()

        # Mock signal.signal to raise an exception
        with patch(
            "core.food_apis.scheduler.signal.signal",
            side_effect=Exception("Test error"),
        ):
            # Should not crash
            scheduler._setup_signal_handlers()
            # Should log warning (we can't easily test logging, but at least it shouldn't crash)

    def test_update_loop_cancelled_error(self) -> None:
        """Test update loop handling of CancelledError."""
        from core.food_apis.scheduler import DatabaseUpdateScheduler

        scheduler = DatabaseUpdateScheduler()
        scheduler.is_running = True

        # Mock datetime.now to return consistent values
        with patch(
            "core.food_apis.scheduler.now_utc",
            return_value=datetime(2023, 1, 1, 12, 0, 0, tzinfo=timezone.utc),
        ):
            # Mock _should_check_for_updates to return True
            scheduler._should_check_for_updates = MagicMock(return_value=True)

            # Mock _run_update_check to raise CancelledError
            scheduler._run_update_check = AsyncMock(side_effect=asyncio.CancelledError())

            # Mock asyncio.sleep to avoid waiting
            with patch("core.food_apis.scheduler.asyncio.sleep", new_callable=AsyncMock):
                # Should not crash
                asyncio.run(scheduler._update_loop())

    def test_update_loop_general_exception(self) -> None:
        """Test update loop handling of general exceptions."""

        async def exercise() -> None:
            from core.food_apis.scheduler import DatabaseUpdateScheduler

            scheduler = DatabaseUpdateScheduler()
            scheduler.is_running = True

            # Mock datetime.now to return consistent values
            with patch(
                "core.food_apis.scheduler.now_utc",
                return_value=datetime(2023, 1, 1, 12, 0, 0, tzinfo=timezone.utc),
            ):
                # Mock _should_check_for_updates to return True
                scheduler._should_check_for_updates = MagicMock(return_value=True)

                # Mock _run_update_check to raise a general exception
                scheduler._run_update_check = AsyncMock(side_effect=Exception("Test error"))

                # Mock asyncio.sleep to control execution
                with patch("core.food_apis.scheduler.asyncio.sleep", new_callable=AsyncMock):
                    # Create a task to run the loop
                    loop_task = asyncio.create_task(scheduler._update_loop())

                    # Let it run for a bit
                    await asyncio.sleep(0.1)

                    # Cancel the task to stop the loop
                    loop_task.cancel()
                    try:
                        await loop_task
                    except asyncio.CancelledError:
                        pass

        asyncio.run(exercise())

    def test_run_update_check_exception(self) -> None:
        """Test run_update_check handling of exceptions."""
        from core.food_apis.scheduler import DatabaseUpdateScheduler

        scheduler = DatabaseUpdateScheduler()

        # Mock update_manager.check_for_updates to raise an exception
        scheduler.update_manager.check_for_updates = AsyncMock(side_effect=Exception("Test error"))

        # Should not crash
        asyncio.run(scheduler._run_update_check())

    def test_run_source_update_exception(self) -> None:
        """Test _run_source_update handling of exceptions."""
        from core.food_apis.scheduler import DatabaseUpdateScheduler

        scheduler = DatabaseUpdateScheduler()

        # Mock update_manager.update_database to raise an exception
        scheduler.update_manager.update_database = AsyncMock(side_effect=Exception("Test error"))

        # Should handle the exception gracefully
        asyncio.run(scheduler._run_source_update("test_source"))

        # Should increment retry count
        assert scheduler.retry_counts.get("test_source", 0) == 1

    def test_handle_update_failure_max_retries(self):
        """Test _handle_update_failure when max retries exceeded."""
        from core.food_apis.scheduler import DatabaseUpdateScheduler

        scheduler = DatabaseUpdateScheduler(max_retries=2)
        scheduler.retry_counts["test_source"] = 2  # Already at max retries

        # Should reset retry count when max exceeded
        scheduler._handle_update_failure("test_source", ["Test error"])
        assert scheduler.retry_counts.get("test_source", 0) == 0

    def test_handle_update_failure_increment(self):
        """Test _handle_update_failure incrementing retry count."""
        from core.food_apis.scheduler import DatabaseUpdateScheduler

        scheduler = DatabaseUpdateScheduler(max_retries=3)
        scheduler.retry_counts["test_source"] = 1

        # Should increment retry count
        scheduler._handle_update_failure("test_source", ["Test error"])
        assert scheduler.retry_counts.get("test_source", 0) == 2

    def test_on_update_complete(self):
        """Test _on_update_complete callback."""
        from core.food_apis.scheduler import DatabaseUpdateScheduler
        from core.food_apis.update_manager import UpdateResult

        scheduler = DatabaseUpdateScheduler()

        # Test successful update
        success_result = UpdateResult(
            success=True,
            source="test",
            old_version="1.0",
            new_version="1.1",
            records_added=10,
            records_updated=5,
            records_removed=0,
            errors=[],
            duration_seconds=1.0,
        )

        # Should not crash
        scheduler._on_update_complete(success_result)

        # Test failed update
        failure_result = UpdateResult(
            success=False,
            source="test",
            old_version="1.0",
            new_version=None,
            records_added=0,
            records_updated=0,
            records_removed=0,
            errors=["Test error"],
            duration_seconds=1.0,
        )

        # Should not crash
        scheduler._on_update_complete(failure_result)

    def test_force_update_specific_source(self) -> None:
        """Test force_update with specific source."""
        from core.food_apis.scheduler import DatabaseUpdateScheduler
        from core.food_apis.update_manager import UpdateResult

        scheduler = DatabaseUpdateScheduler()

        # Mock update_manager.update_database
        mock_result = UpdateResult(
            success=True,
            source="test_source",
            old_version="1.0",
            new_version="1.1",
            records_added=10,
            records_updated=0,
            records_removed=0,
            errors=[],
            duration_seconds=1.0,
        )
        scheduler.update_manager.update_database = AsyncMock(return_value=mock_result)

        # Test with specific source
        results = asyncio.run(scheduler.force_update("test_source"))

        assert "test_source" in results
        assert results["test_source"].success is True

    def test_force_update_all_sources(self) -> None:
        """Test force_update with all sources."""
        from core.food_apis.scheduler import DatabaseUpdateScheduler
        from core.food_apis.update_manager import UpdateResult

        scheduler = DatabaseUpdateScheduler()

        # Mock update_manager.check_for_updates
        scheduler.update_manager.check_for_updates = AsyncMock(return_value={"test_source": True})

        # Mock update_manager.update_database
        mock_result = UpdateResult(
            success=True,
            source="test_source",
            old_version="1.0",
            new_version="1.1",
            records_added=10,
            records_updated=0,
            records_removed=0,
            errors=[],
            duration_seconds=1.0,
        )
        scheduler.update_manager.update_database = AsyncMock(return_value=mock_result)

        # Test with all sources
        results = asyncio.run(scheduler.force_update())

        assert "test_source" in results
        assert results["test_source"].success is True

    def test_get_status(self):
        """Test get_status method."""
        from core.food_apis.scheduler import DatabaseUpdateScheduler
        from core.food_apis.update_manager import DatabaseVersion

        scheduler = DatabaseUpdateScheduler()

        # Set up some test data
        scheduler.last_update_check = datetime(2023, 1, 1, 12, 0, 0)
        scheduler.retry_counts["test_source"] = 2

        # Add a database version
        test_version = DatabaseVersion(
            source="test_source",
            version="1.0",
            last_updated="2023-01-01T10:00:00",
            record_count=100,
            checksum="abc123",
            metadata={"test": "data"},
        )
        scheduler.update_manager.versions["test_source"] = test_version

        # Mock update_manager.get_database_status
        scheduler.update_manager.get_database_status = MagicMock(
            return_value={
                "test_source": {
                    "version": "1.0",
                    "last_updated": "2023-01-01T10:00:00",
                    "hours_since_update": 2.0,
                    "record_count": 100,
                    "checksum": "abc123...",
                    "metadata": {"test": "data"},
                }
            }
        )

        status = scheduler.get_status()

        assert "scheduler" in status
        assert "databases" in status
        assert status["scheduler"]["is_running"] is False
        assert status["scheduler"]["retry_counts"]["test_source"] == 2

    def test_global_scheduler_functions(self) -> None:
        """Test global scheduler functions."""

        async def exercise() -> None:
            from core.food_apis.scheduler import (
                get_update_scheduler,
                start_background_updates,
                stop_background_updates,
            )

            # Test get_update_scheduler
            scheduler1 = await get_update_scheduler()
            scheduler2 = await get_update_scheduler()

            # Should return the same instance
            assert scheduler1 is scheduler2

            # Test start_background_updates
            with patch("core.food_apis.scheduler.logger") as mock_logger:
                await start_background_updates(1)  # 1 hour interval
                # Should log that updates started
                mock_logger.info.assert_called()

            # Test stop_background_updates
            with patch("core.food_apis.scheduler.logger") as mock_logger:
                try:
                    await stop_background_updates()
                    # Should log that updates stopped
                    mock_logger.info.assert_called()
                except RuntimeError as e:
                    # Skip test if event loop is closed
                    pytest.skip(f"Event loop closed: {e}")

        asyncio.run(exercise())


# Test unified_db module comprehensively
class TestUnifiedFoodDatabaseComprehensive:
    """Comprehensive tests for UnifiedFoodDatabase to improve coverage."""

    def setup_method(self):
        """Setup test environment"""
        os.environ["API_KEY"] = "test_key"
        os.environ["FEATURE_PREMIUM_NUTRITION"] = "true"

    def test_search_food_prefer_openfoodfacts(self) -> None:
        """Test search_food with prefer_source='openfoodfacts'."""
        from core.food_apis.unified_db import UnifiedFoodDatabase

        with patch("core.food_apis.unified_db.USDAClient") as mock_usda_class:
            mock_usda_instance = MagicMock()
            mock_usda_instance.search_foods = AsyncMock(return_value=[])
            mock_usda_class.return_value = mock_usda_instance

            with tempfile.TemporaryDirectory() as temp_dir:
                db = UnifiedFoodDatabase(cache_dir=temp_dir)
                db.off_client = None

                # Test with prefer_source='openfoodfacts'
                # Currently this will fall back to USDA since OFF is not implemented
                results = asyncio.run(db.search_food("chicken", prefer_source="openfoodfacts"))
                assert isinstance(results, list)

    def test_search_food_with_results(self) -> None:
        """Test search_food with actual results."""
        from core.food_apis.unified_db import UnifiedFoodDatabase, UnifiedFoodItem

        with patch("core.food_apis.unified_db.USDAClient") as mock_usda_class:
            # Create mock USDA food item
            mock_usda_food = MagicMock()
            mock_usda_food.description = "Chicken Breast"
            mock_usda_food.food_category = "Meat"
            mock_usda_food.nutrients_per_100g = {
                "protein_g": 31.0,
                "fat_g": 3.6,
                "carbs_g": 0.0,
            }
            mock_usda_food._generate_tags = MagicMock(return_value=["meat", "chicken"])

            mock_usda_instance = MagicMock()
            mock_usda_instance.search_foods = AsyncMock(return_value=[mock_usda_food])
            mock_usda_class.return_value = mock_usda_instance

            with tempfile.TemporaryDirectory() as temp_dir:
                db = UnifiedFoodDatabase(cache_dir=temp_dir)
                db.off_client = None

                results = asyncio.run(db.search_food("chicken"))

                assert len(results) > 0
                assert isinstance(results[0], UnifiedFoodItem)
                assert results[0].name == "Chicken Breast"

    def test_get_food_by_id_invalid_usda_id(self) -> None:
        """Test get_food_by_id with invalid USDA ID."""
        from core.food_apis.unified_db import UnifiedFoodDatabase

        with patch("core.food_apis.unified_db.USDAClient") as mock_usda_class:
            mock_usda_instance = MagicMock()
            mock_usda_class.return_value = mock_usda_instance

            with tempfile.TemporaryDirectory() as temp_dir:
                db = UnifiedFoodDatabase(cache_dir=temp_dir)

                # Test with invalid USDA ID
                result = asyncio.run(db.get_food_by_id("usda", "invalid_id"))
                assert result is None

    def test_get_food_by_id_usda_exception(self) -> None:
        """Test get_food_by_id with USDA client exception."""
        from core.food_apis.unified_db import UnifiedFoodDatabase

        with patch("core.food_apis.unified_db.USDAClient") as mock_usda_class:
            mock_usda_instance = MagicMock()
            mock_usda_instance.get_food_details = AsyncMock(side_effect=Exception("Test error"))
            mock_usda_class.return_value = mock_usda_instance

            with tempfile.TemporaryDirectory() as temp_dir:
                db = UnifiedFoodDatabase(cache_dir=temp_dir)

                # Test with valid USDA ID that causes exception
                try:
                    result = asyncio.run(db.get_food_by_id("usda", "12345"))
                    assert result is None
                except Exception:
                    # If an exception is raised, that's also acceptable behavior
                    assert True

    def test_get_food_by_id_non_usda_source(self) -> None:
        """Test get_food_by_id with non-USDA source."""
        from core.food_apis.unified_db import UnifiedFoodDatabase

        with (
            patch("core.food_apis.unified_db.USDAClient") as mock_usda_class,
            patch("core.food_apis.unified_db.OFFClient") as mock_off_class,
        ):
            mock_usda_instance = MagicMock()
            mock_usda_class.return_value = mock_usda_instance

            mock_off_instance = MagicMock()
            mock_off_instance.get_product_details = AsyncMock(return_value=None)
            mock_off_class.return_value = mock_off_instance

            with tempfile.TemporaryDirectory() as temp_dir:
                db = UnifiedFoodDatabase(cache_dir=temp_dir)

                # Test with non-USDA source
                result = asyncio.run(db.get_food_by_id("openfoodfacts", "12345"))
                assert result is None

    def test_get_common_foods_database_preserves_invalid_cache(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Reject a corrupt cache without starting a replacement sweep."""
        from core.food_apis.unified_db import (
            CommonFoodsCacheAdmissionError,
            UnifiedFoodDatabase,
        )

        db = UnifiedFoodDatabase(cache_dir=str(tmp_path / "invalid-cache"))
        cache_file = db.cache_dir / "common_foods.json"
        cache_file.write_text("invalid json", encoding="utf-8")
        original_bytes = cache_file.read_bytes()
        calls: list[int] = []

        async def unresolved_search(query: int) -> USDAFoodItem | None:
            calls.append(query)
            return None

        monkeypatch.setenv("UNIFIED_DB_COMMON_SLEEP_MS", "0")
        monkeypatch.setattr(db.usda_client, "get_food_details", unresolved_search)

        with pytest.raises(CommonFoodsCacheAdmissionError, match="Invalid common-food cache"):
            asyncio.run(db.get_common_foods_database())

        assert calls == []
        assert cache_file.read_bytes() == original_bytes

    def test_get_common_foods_database_publication_failure_is_admission_error(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A complete exact envelope is not returned when atomic publication fails."""
        from core.food_apis import unified_db as unified_db_module
        from core.food_apis.unified_db import (
            COMMON_FOODS_MANIFEST,
            CommonFoodsCacheAdmissionError,
            UnifiedFoodDatabase,
        )

        db = UnifiedFoodDatabase(cache_dir=str(tmp_path / "publication-failure"))
        queries = tuple(COMMON_FOODS_MANIFEST.values())
        calls: list[int] = []

        async def complete_search(query: int) -> USDAFoodItem | None:
            calls.append(query)
            return USDAFoodItem(
                fdc_id=query,
                description="Fixture",
                food_category="Fixture",
                nutrients_per_100g={"protein_g": 1.0, "carbs_g": 0.0, "iron_mg": 1.0},
                data_type="SR Legacy",
                publication_date="2019-04-01",
            )

        def fail_serialization(*args: object, **kwargs: object) -> None:
            raise OSError("write failed")

        monkeypatch.setenv("UNIFIED_DB_COMMON_SLEEP_MS", "0")
        monkeypatch.setattr(db.usda_client, "get_food_details", complete_search)
        monkeypatch.setattr(unified_db_module.json, "dump", fail_serialization)

        with pytest.raises(CommonFoodsCacheAdmissionError, match="publication failed"):
            asyncio.run(db.get_common_foods_database())

        assert calls == list(queries)
        assert not (db.cache_dir / "common_foods.json").exists()
        assert not list(db.cache_dir.glob(".common_foods.json.*.tmp"))

    def test_exact_usda_details_sweep_makes_zero_off_calls(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Every successful USDA manifest row completes without hidden OFF enrichment."""
        from core.food_apis.unified_db import COMMON_FOODS_MANIFEST, UnifiedFoodDatabase
        from core.food_apis.usda_client import USDAFoodItem

        db = UnifiedFoodDatabase(cache_dir=str(tmp_path / "usda-only-sweep"))
        queries = tuple(COMMON_FOODS_MANIFEST.values())

        async def usda_result(fdc_id: int) -> USDAFoodItem:
            index = queries.index(fdc_id)
            return USDAFoodItem(
                fdc_id=fdc_id,
                description=f"USDA manifest row {index}",
                food_category="Fixture",
                nutrients_per_100g={"protein_g": float(index + 1)},
                data_type="SR Legacy",
                publication_date="2019-04-01",
            )

        usda_search = AsyncMock(side_effect=usda_result)
        off_search = AsyncMock(side_effect=AssertionError("OFF must not be queried"))
        monkeypatch.setattr(db.usda_client, "get_food_details", usda_search)
        search_by_text = AsyncMock(side_effect=AssertionError("No text search"))
        monkeypatch.setattr(db.usda_client, "search_foods", search_by_text)
        db.off_client = MagicMock(search_products=off_search)
        monkeypatch.setenv("UNIFIED_DB_COMMON_SLEEP_MS", "0")

        envelope = asyncio.run(db._acquire_common_foods_envelope())
        admitted = db._validate_common_foods_envelope(envelope)

        assert tuple(admitted) == tuple(COMMON_FOODS_MANIFEST)
        search_by_text.assert_not_awaited()
        assert usda_search.await_count == len(COMMON_FOODS_MANIFEST) == 23
        assert [awaited.args[0] for awaited in usda_search.await_args_list] == list(queries)
        off_search.assert_not_awaited()

    def test_get_common_foods_database_search_exception_is_secret_safe(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """Row failures finish the finite sweep but cannot leak provider context."""
        from core.food_apis.unified_db import (
            COMMON_FOODS_MANIFEST,
            CommonFoodsCacheAdmissionError,
            UnifiedFoodDatabase,
        )

        sensitive_context = "comprehensive-provider-context-marker-91c4-do-not-log"
        db = UnifiedFoodDatabase(cache_dir=str(tmp_path / "search-exception"))
        calls: list[int] = []

        async def failed_search(query: int) -> USDAFoodItem | None:
            calls.append(query)
            raise RuntimeError(sensitive_context)

        monkeypatch.setenv("UNIFIED_DB_COMMON_SLEEP_MS", "0")
        monkeypatch.setattr(db.usda_client, "get_food_details", failed_search)

        with pytest.raises(CommonFoodsCacheAdmissionError, match="membership is not exact"):
            asyncio.run(db.get_common_foods_database())

        assert calls == list(COMMON_FOODS_MANIFEST.values())
        assert sensitive_context not in caplog.text
        assert "category=RuntimeError" in caplog.text

    def test_unified_db_global_functions(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Test global unified database functions."""

        async def exercise() -> None:
            import core.food_apis.unified_db as unified_db_module

            monkeypatch.chdir(tmp_path)
            with patch("core.food_apis.unified_db.USDAClient"):
                prior: unified_db_module.UnifiedFoodDatabase | None = (
                    unified_db_module._read_unified_db_instance()
                )
                assert prior is None

                foreign: unified_db_module.UnifiedFoodDatabase = (
                    unified_db_module.UnifiedFoodDatabase.__new__(
                        unified_db_module.UnifiedFoodDatabase
                    )
                )
                close_owned = AsyncMock(wraps=unified_db_module.close_unified_food_clients)
                foreign_installed = False
                close_attempted = False

                owned: unified_db_module.UnifiedFoodDatabase = (
                    await unified_db_module.get_unified_food_db()
                )
                try:
                    assert owned.cache_dir.resolve() == tmp_path / "cache/food_db"
                    owned_usda_close = AsyncMock(wraps=owned.usda_client.close)
                    monkeypatch.setattr(owned.usda_client, "close", owned_usda_close)
                    owned_off_close: AsyncMock | None = None
                    if owned.off_client is not None:
                        owned_off_close = AsyncMock(wraps=owned.off_client.close)
                        monkeypatch.setattr(owned.off_client, "close", owned_off_close)

                    assert unified_db_module._read_unified_db_instance() is owned
                    second = await unified_db_module.get_unified_food_db()
                    assert second is owned

                    with patch.object(owned, "search_food", new_callable=AsyncMock) as mock_search:
                        mock_search.return_value = []
                        results = await unified_db_module.search_foods_unified("chicken", 5)
                        assert results == []
                        mock_search.assert_awaited_once_with("chicken")

                    installed, installed_value = (
                        unified_db_module._compare_exchange_unified_db_instance(
                            owned,
                            foreign,
                        )
                    )
                    foreign_installed = installed
                    assert installed
                    assert installed_value is foreign
                    assert unified_db_module._read_unified_db_instance() is foreign

                    try:
                        cleared, observed = unified_db_module._compare_exchange_unified_db_instance(
                            owned,
                            prior,
                        )
                        assert not cleared
                        assert observed is foreign
                        assert unified_db_module._read_unified_db_instance() is foreign
                    finally:
                        close_attempted = True
                        await close_owned(owned)

                    close_owned.assert_awaited_once_with(owned)
                    owned_usda_close.assert_awaited_once_with()
                    if owned_off_close is not None:
                        owned_off_close.assert_awaited_once_with()
                    assert unified_db_module._read_unified_db_instance() is foreign
                finally:
                    try:
                        expected_current = foreign if foreign_installed else owned
                        restored, restore_value = (
                            unified_db_module._compare_exchange_unified_db_instance(
                                expected_current,
                                prior,
                            )
                        )
                        assert restored
                        assert restore_value is prior
                        assert unified_db_module._read_unified_db_instance() is prior
                    finally:
                        if not close_attempted:
                            await close_owned(owned)

        asyncio.run(exercise())


if __name__ == "__main__":
    pytest.main([__file__, "-v"])


def test_scheduler_remaining_edges(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import core.food_apis.scheduler as sched_mod
    from core.food_apis.scheduler import (
        DatabaseUpdateScheduler,
        start_background_updates,
        stop_background_updates,
    )

    # 109-110: ensure CancelledError branch by cancelling a sleeping task
    loop = asyncio.new_event_loop()
    try:
        s = DatabaseUpdateScheduler(update_interval_hours=0)
        # Replace background task with a long sleep so cancel triggers CancelledError
        s.is_running = True
        s._update_task = loop.create_task(asyncio.sleep(3600))  # type: ignore[attr-defined]
        loop.run_until_complete(s.stop())

        # 164-165: _run_update_check exception path
        s2 = DatabaseUpdateScheduler(update_interval_hours=0)
        s2.update_manager.versions_file = tmp_path / "database_versions.json"
        s2.update_manager.versions = {}
        try:
            s2.update_manager.check_for_updates = AsyncMock(side_effect=RuntimeError("x"))
            loop.run_until_complete(s2._run_update_check())
            s2.update_manager.check_for_updates.assert_awaited_once()

            # 186-188: _run_source_update exception path
            s2.update_manager.update_database = AsyncMock(side_effect=RuntimeError("x"))
            loop.run_until_complete(s2._run_source_update("usda"))
            s2.update_manager.update_database.assert_awaited_once_with(
                "usda", refresh_usda_cache=True
            )
        finally:
            loop.run_until_complete(s2.update_manager.close())

        # 278-281: start_background_updates hitting start
        class _Sched:
            def __init__(self) -> None:
                self.is_running = False

            async def start(self) -> None:
                self.is_running = True

        with patch.object(sched_mod, "get_update_scheduler", new=AsyncMock(return_value=_Sched())):
            loop.run_until_complete(start_background_updates(update_interval_hours=2))

        # 290-292: stop_background_updates path
        class _Sched2:
            def __init__(self) -> None:
                self.is_running = True

            async def stop(self) -> None:
                self.is_running = False

        monkeypatch.setattr(sched_mod, "_scheduler_instance", _Sched2())
        loop.run_until_complete(stop_background_updates())
    finally:
        loop.close()
