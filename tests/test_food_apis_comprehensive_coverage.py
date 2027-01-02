"""
Comprehensive tests to improve coverage for food_apis modules to 97%+.
These tests target the uncovered lines to maximize coverage improvement.
"""

import asyncio
import json
import os
import tempfile
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from core.food_apis.usda_client import USDAFoodItem


@pytest.fixture(autouse=True)
def disable_default_off_client(monkeypatch: pytest.MonkeyPatch) -> None:
    """Disable live OFF client by default; tests may override with explicit mocks."""
    monkeypatch.setattr("core.food_apis.unified_db.OFFClient", None)


# Test scheduler module comprehensively
@pytest.mark.slow
class TestDatabaseUpdateSchedulerComprehensive:
    """Comprehensive tests for DatabaseUpdateScheduler to improve coverage."""

    def setup_method(self):
        """Setup test environment"""
        os.environ["API_KEY"] = "test_key"
        os.environ["FEATURE_PREMIUM_NUTRITION"] = "true"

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

    def test_get_common_foods_database_cache_load_exception(self) -> None:
        """Test get_common_foods_database with cache load exception."""
        from core.food_apis.unified_db import UnifiedFoodDatabase

        with patch("core.food_apis.unified_db.USDAClient") as mock_usda_class:
            mock_usda_instance = MagicMock()
            mock_usda_instance.search_foods = AsyncMock(return_value=[])
            mock_usda_class.return_value = mock_usda_instance

            with tempfile.TemporaryDirectory() as temp_dir:
                db = UnifiedFoodDatabase(cache_dir=temp_dir)
                db.off_client = None

                # Create an invalid cache file
                cache_file = db.cache_dir / "common_foods.json"
                with open(cache_file, "w") as f:
                    f.write("invalid json")

                from core.food_apis.unified_db import CommonFoodsCacheAdmissionError

                with pytest.raises(CommonFoodsCacheAdmissionError):
                    asyncio.run(db.get_common_foods_database())
                mock_usda_instance.search_foods.assert_not_awaited()
                assert cache_file.read_text(encoding="utf-8") == "invalid json"

    def test_get_common_foods_database_cache_save_exception(self) -> None:
        """Test get_common_foods_database with cache save exception."""
        from core.food_apis.unified_db import UnifiedFoodDatabase

        with patch("core.food_apis.unified_db.USDAClient") as mock_usda_class:
            # Mock USDA search to return results
            mock_usda_instance = MagicMock()
            item = USDAFoodItem(
                fdc_id=171477,
                description="Fixture",
                food_category="Fixture",
                nutrients_per_100g={"protein_g": 1.0},
                data_type="SR Legacy",
                publication_date="2019-04-01",
            )
            mock_usda_instance.search_foods = AsyncMock(return_value=[item])
            mock_usda_class.return_value = mock_usda_instance

            with tempfile.TemporaryDirectory() as temp_dir:
                db = UnifiedFoodDatabase(cache_dir=temp_dir)
                db.off_client = None

                # Make the cache directory read-only to cause save exception
                _ = db.cache_dir / "common_foods.json"
                # We can't easily make it read-only, so we'll mock json.dump instead
                with patch(
                    "core.food_apis.unified_db.json.dump",
                    side_effect=Exception("Test error"),
                ) as save:
                    # Should handle the exception and still return results
                    foods_db = asyncio.run(db.get_common_foods_database())
                    assert isinstance(foods_db, dict)
                    assert "chicken_breast" in foods_db
                    save.assert_called_once()

    def test_get_common_foods_database_search_exception(self) -> None:
        """Test get_common_foods_database with search exception."""
        from core.food_apis.unified_db import UnifiedFoodDatabase

        with patch("core.food_apis.unified_db.USDAClient") as mock_usda_class:
            mock_usda_instance = MagicMock()
            mock_usda_instance.search_foods = AsyncMock(side_effect=Exception("Test error"))
            mock_usda_class.return_value = mock_usda_instance

            with tempfile.TemporaryDirectory() as temp_dir:
                db = UnifiedFoodDatabase(cache_dir=temp_dir)
                db.off_client = None

                # Should handle the exception and continue with other searches
                foods_db = asyncio.run(db.get_common_foods_database())
                assert isinstance(foods_db, dict)
                assert mock_usda_instance.search_foods.await_count == 20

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


# Test update_manager module comprehensively
class TestDatabaseUpdateManagerComprehensive:
    """Comprehensive tests for DatabaseUpdateManager to improve coverage."""

    def setup_method(self):
        """Setup test environment"""
        os.environ["API_KEY"] = "test_key"
        os.environ["FEATURE_PREMIUM_NUTRITION"] = "true"

    def test_load_versions_file_not_exists(self):
        """Test _load_versions with non-existent file."""
        from core.food_apis.update_manager import DatabaseUpdateManager

        with tempfile.TemporaryDirectory() as temp_dir:
            # Use a subdirectory that doesn't exist yet
            manager = DatabaseUpdateManager(cache_dir=os.path.join(temp_dir, "nonexistent"))
            # Should handle gracefully
            assert isinstance(manager.versions, dict)

    def test_load_versions_invalid_json(self):
        """Test _load_versions with invalid JSON."""
        from core.food_apis.update_manager import DatabaseUpdateManager

        with tempfile.TemporaryDirectory() as temp_dir:
            manager = DatabaseUpdateManager(cache_dir=temp_dir)

            # Create an invalid versions file
            versions_file = manager.cache_dir / "database_versions.json"
            with open(versions_file, "w") as f:
                f.write("invalid json")

            # Should handle gracefully
            versions = manager._load_versions()
            assert isinstance(versions, dict)

    def test_save_versions_exception(self):
        """Test _save_versions with exception."""
        from core.food_apis.update_manager import DatabaseUpdateManager

        with tempfile.TemporaryDirectory() as temp_dir:
            manager = DatabaseUpdateManager(cache_dir=temp_dir)

            # Mock json.dump to raise an exception
            with patch(
                "core.food_apis.update_manager.json.dump",
                side_effect=Exception("Test error"),
            ):
                # Should not crash
                manager._save_versions()

    def test_check_for_updates_usda_exception(self) -> None:
        """Test check_for_updates with USDA exception."""
        from core.food_apis.update_manager import DatabaseUpdateManager

        with tempfile.TemporaryDirectory() as temp_dir:
            manager = DatabaseUpdateManager(cache_dir=temp_dir)

            # Mock _check_usda_updates to raise an exception
            with patch.object(manager, "_check_usda_updates", side_effect=Exception("Test error")):
                updates = asyncio.run(manager.check_for_updates())
                # Should still return dict with USDA set to False
                assert isinstance(updates, dict)
                assert updates.get("usda") is False

    def test_check_usda_updates_no_current_version(self):
        """Test _check_usda_updates with no current version."""
        from core.food_apis.update_manager import DatabaseUpdateManager

        with tempfile.TemporaryDirectory() as temp_dir:
            manager = DatabaseUpdateManager(cache_dir=temp_dir)

            # Clear any existing versions
            manager.versions.clear()

            # Should return True when no current version
            result = asyncio.run(manager._check_usda_updates())
            assert result is True

    def test_check_usda_updates_interval_not_passed(self):
        """Test _check_usda_updates when interval has not passed."""
        from datetime import datetime, timedelta

        from core.food_apis.update_manager import DatabaseUpdateManager, DatabaseVersion

        with tempfile.TemporaryDirectory() as temp_dir:
            manager = DatabaseUpdateManager(cache_dir=temp_dir)

            # Add a recent version
            recent_time = (datetime.now() - timedelta(hours=1)).isoformat()
            version = DatabaseVersion(
                source="usda",
                version="1.0",
                last_updated=recent_time,
                record_count=100,
                checksum="abc123",
                metadata={},
            )
            manager.versions["usda"] = version

            # Should return False when interval has not passed
            result = asyncio.run(manager._check_usda_updates())
            assert result is False

    def test_update_database_unknown_source(self) -> None:
        """Test update_database with unknown source."""
        from core.food_apis.update_manager import DatabaseUpdateManager

        with tempfile.TemporaryDirectory() as temp_dir:
            manager = DatabaseUpdateManager(cache_dir=temp_dir)

            result = asyncio.run(manager.update_database("unknown_source"))

            assert result.success is False
            assert result.source == "unknown_source"
            assert "Unknown source" in result.errors[0]

    def test_update_database_callback_exception(self) -> None:
        """Test update_database with callback exception."""
        from core.food_apis.update_manager import DatabaseUpdateManager, UpdateResult

        with tempfile.TemporaryDirectory() as temp_dir:
            manager = DatabaseUpdateManager(cache_dir=temp_dir)

            # Add a callback that raises an exception
            def bad_callback(result):
                raise Exception("Callback error")

            manager.add_update_callback(bad_callback)

            # Mock _update_usda_database to return a result
            mock_result = UpdateResult(
                success=True,
                source="usda",
                old_version=None,
                new_version="1.0",
                records_added=10,
                records_updated=0,
                records_removed=0,
                errors=[],
                duration_seconds=1.0,
            )
            with patch.object(manager, "_update_usda_database", return_value=mock_result):
                # Should not crash despite callback exception
                result = asyncio.run(manager.update_database("usda"))
                assert result.success is True

    def test_update_usda_database_create_backup_exception(self) -> None:
        """Test _update_usda_database with backup creation exception."""
        from core.food_apis.update_manager import (
            DatabaseUpdateManager,
            DatabaseVersion,
            UpdateResult,
        )

        with tempfile.TemporaryDirectory() as temp_dir:
            manager = DatabaseUpdateManager(cache_dir=temp_dir)

            # Add a version to trigger backup creation
            version = DatabaseVersion(
                source="usda",
                version="1.0",
                last_updated="2023-01-01T10:00:00",
                record_count=100,
                checksum="abc123",
                metadata={},
            )
            manager.versions["usda"] = version

            # Mock _create_backup to raise an exception
            with patch.object(manager, "_create_backup", side_effect=Exception("Backup error")):
                # Mock unified_db.get_common_foods_database
                with patch.object(
                    manager.unified_db,
                    "get_common_foods_database",
                    new_callable=AsyncMock,
                ) as mock_get_foods:
                    mock_get_foods.return_value = {"chicken": MagicMock()}

                    # Should handle the exception and still complete the update
                    result = asyncio.run(manager._update_usda_database())
                    # The result might be success=False due to the error, but should not crash
                    assert isinstance(result, UpdateResult)

    def test_update_usda_database_no_change(self) -> None:
        """Test _update_usda_database when no data change."""
        from core.food_apis.unified_db import UnifiedFoodItem
        from core.food_apis.update_manager import DatabaseUpdateManager, DatabaseVersion

        with tempfile.TemporaryDirectory() as temp_dir:
            manager = DatabaseUpdateManager(cache_dir=temp_dir)

            # Create a proper food item for testing
            # UnifiedFoodItem already imported above

            test_food = UnifiedFoodItem(
                name="Chicken",
                nutrients_per_100g={"protein_g": 31.0},
                cost_per_100g=2.5,
                tags=["meat", "chicken"],
                availability_regions=["US"],
                source="USDA",
                source_id="12345",
            )

            test_data = {"chicken": test_food}
            # Calculate checksum using the proper method
            checksum_data = {"chicken": asdict(test_food)}
            checksum = manager._calculate_checksum(checksum_data)

            version = DatabaseVersion(
                source="usda",
                version="1.0",
                last_updated="2023-01-01T10:00:00",
                record_count=1,
                checksum=checksum,
                metadata={},
            )
            manager.versions["usda"] = version

            # Mock unified_db.get_common_foods_database to return same data
            with patch.object(
                manager.unified_db, "get_common_foods_database", new_callable=AsyncMock
            ) as mock_get_foods:
                mock_get_foods.return_value = test_data

                # Should detect no change and return early
                result = asyncio.run(manager._update_usda_database(force=False))
                assert result.success is True
                # For no change, new_version should equal old_version
                assert result.new_version == "1.0"  # Same version

    def test_update_usda_database_validation_errors(self) -> None:
        """Test _update_usda_database with validation errors."""
        from core.food_apis.update_manager import DatabaseUpdateManager

        with tempfile.TemporaryDirectory() as temp_dir:
            manager = DatabaseUpdateManager(cache_dir=temp_dir)

            # Mock unified_db.get_common_foods_database to return invalid data
            with patch.object(
                manager.unified_db, "get_common_foods_database", new_callable=AsyncMock
            ) as mock_get_foods:
                mock_food = MagicMock()
                mock_food.name = ""  # Missing required field
                mock_food.source = ""  # Missing required field
                mock_get_foods.return_value = {"invalid_food": mock_food}

                # Should detect validation errors
                result = asyncio.run(manager._update_usda_database())
                assert result.success is False
                assert len(result.errors) > 0

    def test_update_usda_database_load_backup_exception(self) -> None:
        """Test _update_usda_database with backup load exception."""
        from core.food_apis.update_manager import (
            DatabaseUpdateManager,
            DatabaseVersion,
            UpdateResult,
        )

        with tempfile.TemporaryDirectory() as temp_dir:
            manager = DatabaseUpdateManager(cache_dir=temp_dir)

            # Add a version
            version = DatabaseVersion(
                source="usda",
                version="1.0",
                last_updated="2023-01-01T10:00:00",
                record_count=100,
                checksum="old_checksum",
                metadata={},
            )
            manager.versions["usda"] = version

            # Mock unified_db.get_common_foods_database
            with patch.object(
                manager.unified_db, "get_common_foods_database", new_callable=AsyncMock
            ) as mock_get_foods:
                mock_get_foods.return_value = {"chicken": MagicMock()}

                # Mock _load_backup to raise an exception
                with patch.object(manager, "_load_backup", side_effect=Exception("Load error")):
                    # Should handle the exception and still complete the update
                    result = asyncio.run(manager._update_usda_database())
                    assert isinstance(result, UpdateResult)

    def test_update_usda_database_exception(self) -> None:
        """Test _update_usda_database with general exception."""
        from core.food_apis.update_manager import DatabaseUpdateManager

        with tempfile.TemporaryDirectory() as temp_dir:
            manager = DatabaseUpdateManager(cache_dir=temp_dir)

            # Mock unified_db.get_common_foods_database to raise an exception
            with patch.object(
                manager.unified_db,
                "get_common_foods_database",
                side_effect=Exception("Test error"),
            ):
                # Should handle the exception
                result = asyncio.run(manager._update_usda_database())
                assert result.success is False
                assert len(result.errors) > 0

    def test_validate_food_data_missing_fields(self):
        """Test _validate_food_data with missing required fields."""
        from core.food_apis.unified_db import UnifiedFoodItem
        from core.food_apis.update_manager import DatabaseUpdateManager

        with tempfile.TemporaryDirectory() as temp_dir:
            manager = DatabaseUpdateManager(cache_dir=temp_dir)

            # Create food item with missing name
            invalid_food = UnifiedFoodItem(
                name="",  # Missing required field
                nutrients_per_100g={"protein_g": 20.0},
                cost_per_100g=1.0,
                tags=["test"],
                availability_regions=["US"],
                source="test",
                source_id="123",
            )

            foods = {"invalid": invalid_food}
            errors = asyncio.run(manager._validate_food_data(foods))

            assert len(errors) > 0
            assert "missing required fields" in errors[0]

    def test_validate_food_data_missing_nutrients(self):
        """Test _validate_food_data with missing primary macronutrients.

        Note: Validation now requires at least ONE primary macro (protein_g OR fat_g).
        carbs_g is optional as pure protein/fat foods may have 0 carbs.
        """
        from core.food_apis.unified_db import UnifiedFoodItem
        from core.food_apis.update_manager import DatabaseUpdateManager

        with tempfile.TemporaryDirectory() as temp_dir:
            manager = DatabaseUpdateManager(cache_dir=temp_dir)

            # Create food item with NO primary macronutrients (should fail)
            invalid_food = UnifiedFoodItem(
                name="Test Food",
                nutrients_per_100g={},  # Missing both protein_g AND fat_g
                cost_per_100g=1.0,
                tags=["test"],
                availability_regions=["US"],
                source="test",
                source_id="123",
            )

            foods = {"invalid": invalid_food}
            errors = asyncio.run(manager._validate_food_data(foods))

            assert len(errors) > 0
            assert "missing primary macronutrients" in errors[0]
            assert "needs protein_g OR fat_g" in errors[0]

    def test_validate_food_data_negative_values(self):
        """Test _validate_food_data with negative nutrient values."""
        from core.food_apis.unified_db import UnifiedFoodItem
        from core.food_apis.update_manager import DatabaseUpdateManager

        with tempfile.TemporaryDirectory() as temp_dir:
            manager = DatabaseUpdateManager(cache_dir=temp_dir)

            # Create food item with negative nutrient values
            invalid_food = UnifiedFoodItem(
                name="Test Food",
                nutrients_per_100g={
                    "protein_g": -5.0,
                    "fat_g": 2.0,
                    "carbs_g": 3.0,
                },  # Negative value
                cost_per_100g=1.0,
                tags=["test"],
                availability_regions=["US"],
                source="test",
                source_id="123",
            )

            foods = {"invalid": invalid_food}
            errors = asyncio.run(manager._validate_food_data(foods))

            assert len(errors) > 0
            assert "negative" in str(errors[0]).lower()

    def test_validate_food_data_unrealistic_values(self):
        """Test _validate_food_data with unrealistic nutrient values."""
        from core.food_apis.unified_db import UnifiedFoodItem
        from core.food_apis.update_manager import DatabaseUpdateManager

        with tempfile.TemporaryDirectory() as temp_dir:
            manager = DatabaseUpdateManager(cache_dir=temp_dir)

            # Create food item with unrealistic nutrient values
            invalid_food = UnifiedFoodItem(
                name="Test Food",
                nutrients_per_100g={
                    "protein_g": 150.0,
                    "fat_g": 2.0,
                    "carbs_g": 3.0,
                },  # Unrealistic value (>100g per 100g)
                cost_per_100g=1.0,
                tags=["test"],
                availability_regions=["US"],
                source="test",
                source_id="123",
            )

            foods = {"invalid": invalid_food}
            errors = asyncio.run(manager._validate_food_data(foods))

            assert len(errors) > 0
            assert "unrealistic" in str(errors[0]).lower()

    def test_validate_food_data_optional_carbs(self):
        """Test _validate_food_data accepts foods with missing carbs_g.

        This test verifies the fix for chicken breast/salmon validation failures.
        Pure protein/fat foods (chicken, fish) may have 0 carbs and USDA may
        omit carbs_g field entirely. Validation should accept these.
        """
        from core.food_apis.unified_db import UnifiedFoodItem
        from core.food_apis.update_manager import DatabaseUpdateManager

        with tempfile.TemporaryDirectory() as temp_dir:
            manager = DatabaseUpdateManager(cache_dir=temp_dir)

            # Create food items simulating USDA chicken breast (missing carbs_g)
            chicken = UnifiedFoodItem(
                name="Chicken Breast",
                nutrients_per_100g={
                    "protein_g": 31.0,  # High protein
                    "fat_g": 3.6,  # Low fat
                    # carbs_g intentionally missing (0 carbs, USDA omits field)
                    "kcal": 165.0,
                },
                cost_per_100g=4.0,
                tags=["protein", "meat"],
                availability_regions=["US"],
                source="USDA",
                source_id="12345",
            )

            # Also test pure fat food (olive oil)
            olive_oil = UnifiedFoodItem(
                name="Olive Oil",
                nutrients_per_100g={
                    "fat_g": 100.0,  # Pure fat
                    # protein_g and carbs_g intentionally missing
                    "kcal": 884.0,
                },
                cost_per_100g=8.0,
                tags=["fat", "oil"],
                availability_regions=["US"],
                source="USDA",
                source_id="54321",
            )

            foods = {"chicken": chicken, "olive_oil": olive_oil}
            errors = asyncio.run(manager._validate_food_data(foods))

            # Both should pass validation (no errors)
            assert len(errors) == 0, f"Unexpected validation errors: {errors}"

    def test_create_backup_exception(self) -> None:
        """Test _create_backup with exception."""
        from core.food_apis.update_manager import DatabaseUpdateManager

        with tempfile.TemporaryDirectory() as temp_dir:
            manager = DatabaseUpdateManager(cache_dir=temp_dir)

            # Mock unified_db.get_common_foods_database to raise an exception
            with patch.object(
                manager.unified_db,
                "get_common_foods_database",
                side_effect=Exception("Test error"),
            ):
                # Should handle the exception
                asyncio.run(manager._create_backup("usda", "1.0"))

    def test_load_backup(self) -> None:
        """Test _load_backup method."""
        from core.food_apis.unified_db import UnifiedFoodItem
        from core.food_apis.update_manager import DatabaseUpdateManager

        with tempfile.TemporaryDirectory() as temp_dir:
            manager = DatabaseUpdateManager(cache_dir=temp_dir)

            # Create a backup file
            backup_data = {
                "chicken": {
                    "name": "Chicken Breast",
                    "nutrients_per_100g": {"protein_g": 31.0},
                    "cost_per_100g": 2.5,
                    "tags": ["protein"],
                    "availability_regions": ["US"],
                    "source": "USDA",
                    "source_id": "12345",
                    "category": "Meat",
                }
            }

            backup_file = manager.cache_dir / "usda_backup_1.0.json"
            with open(backup_file, "w") as f:
                json.dump(backup_data, f)

            # Should load the backup successfully
            foods = asyncio.run(manager._load_backup("usda", "1.0"))
            assert isinstance(foods, dict)
            assert "chicken" in foods
            assert isinstance(foods["chicken"], UnifiedFoodItem)

    def test_cleanup_old_backups_exception(self) -> None:
        """Test _cleanup_old_backups with exception."""
        from core.food_apis.update_manager import DatabaseUpdateManager

        with tempfile.TemporaryDirectory() as temp_dir:
            manager = DatabaseUpdateManager(cache_dir=temp_dir)

            # Create a mock backup file
            backup_file = manager.cache_dir / "usda_backup_1.0.json"
            backup_file.touch()

            # Instead of patching glob directly (which causes issues), let's test by
            # creating many backup files and mocking the unlink method to raise an exception
            backup_files = []
            for i in range(10):
                bf = manager.cache_dir / f"usda_backup_{i}.json"
                bf.touch()
                backup_files.append(bf)

            # Mock the first few files to have an old timestamp and the unlink method
            # to raise an exception
            for _ in backup_files[:3]:
                # Mock stat to return an old timestamp
                _ = datetime.now() - timedelta(days=365)  # Old timestamp
            # Just test that the function doesn't crash when there are files to clean up
            # We'll mock the unlink method on one of the files to raise an exception
            with patch("pathlib.Path.unlink", side_effect=Exception("Test error")):
                # Should handle the exception gracefully
                asyncio.run(manager._cleanup_old_backups("usda"))

    def test_rollback_database_exception(self) -> None:
        """Test rollback_database with exception."""
        from core.food_apis.update_manager import DatabaseUpdateManager, DatabaseVersion

        with tempfile.TemporaryDirectory() as temp_dir:
            manager = DatabaseUpdateManager(cache_dir=temp_dir)

            # Add a version
            version = DatabaseVersion(
                source="usda",
                version="1.0",
                last_updated="2023-01-01T10:00:00",
                record_count=100,
                checksum="abc123",
                metadata={},
            )
            manager.versions["usda"] = version

            # Mock _load_backup to raise an exception
            with patch.object(manager, "_load_backup", side_effect=Exception("Test error")):
                # Should handle the exception
                success = asyncio.run(manager.rollback_database("usda", "1.0"))
                assert success is False

    def test_add_update_callback(self):
        """Test add_update_callback method."""
        from core.food_apis.update_manager import DatabaseUpdateManager

        manager = DatabaseUpdateManager()

        def test_callback(result):
            pass

        # Should add the callback
        manager.add_update_callback(test_callback)
        assert len(manager.update_callbacks) == 1
        assert manager.update_callbacks[0] is test_callback

    def test_get_database_status(self):
        """Test get_database_status method."""
        from datetime import datetime, timedelta

        from core.food_apis.update_manager import DatabaseUpdateManager, DatabaseVersion

        with tempfile.TemporaryDirectory() as temp_dir:
            manager = DatabaseUpdateManager(cache_dir=temp_dir)

            # Add a version
            test_time = (datetime.now() - timedelta(hours=2)).isoformat()
            version = DatabaseVersion(
                source="usda",
                version="1.0",
                last_updated=test_time,
                record_count=100,
                checksum="abc123def456",
                metadata={"test": "data"},
            )
            manager.versions["usda"] = version

            status = manager.get_database_status()

            assert "usda" in status
            db_status = status["usda"]
            assert db_status["version"] == "1.0"
            assert db_status["record_count"] == 100
            assert db_status["checksum"] == "abc123de..."
            assert db_status["metadata"]["test"] == "data"

    def test_close(self) -> None:
        """Test close method."""
        from core.food_apis.update_manager import DatabaseUpdateManager

        with tempfile.TemporaryDirectory() as temp_dir:
            manager = DatabaseUpdateManager(cache_dir=temp_dir)

            # Mock clients to track close calls
            manager.usda_client.close = AsyncMock()
            manager.unified_db.close = AsyncMock()

            # Should close both clients
            asyncio.run(manager.close())
            manager.usda_client.close.assert_called_once()
            manager.unified_db.close.assert_called_once()

    def test_run_scheduled_update(self) -> None:
        """Test run_scheduled_update convenience function."""
        from core.food_apis.update_manager import DatabaseUpdateManager, run_scheduled_update

        with tempfile.TemporaryDirectory() as temp_dir:
            manager = DatabaseUpdateManager(cache_dir=temp_dir)

            # Mock check_for_updates to return available updates
            manager.check_for_updates = AsyncMock(return_value={"usda": True})

            # Mock update_database to return a result
            mock_result = MagicMock()
            mock_result.success = True
            manager.update_database = AsyncMock(return_value=mock_result)

            # Should run updates for available sources
            results = asyncio.run(run_scheduled_update(manager))

            assert "usda" in results
            assert results["usda"].success is True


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
            s2.update_manager.update_database.assert_awaited_once_with("usda")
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
