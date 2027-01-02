"""Source-specific food snapshot persistence, backup, retention and rollback."""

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

from core.food_apis.openfoodfacts_client import OFFFoodItem
from core.food_apis.usda_client import USDAFoodItem
from tests.helpers.fast_update_stubs import make_common_food_item, make_common_foods_envelope

if TYPE_CHECKING:
    from core.food_apis.unified_db import UnifiedFoodItem
    from core.food_apis.update_manager import DatabaseUpdateManager, DatabaseVersion


@pytest.fixture(autouse=True)
def disable_default_off_client(monkeypatch: pytest.MonkeyPatch) -> None:
    """Disable live OFF client by default; tests may override with explicit mocks."""
    monkeypatch.setattr("core.food_apis.unified_db.OFFClient", None)


def _admissible_common_food_fixture(index: int) -> "UnifiedFoodItem":
    """Build one structurally complete offline common-food result."""
    from core.food_apis.unified_db import COMMON_FOODS_MANIFEST

    if index < len(COMMON_FOODS_MANIFEST):
        return make_common_food_item(index)
    # Negative controls outside the roster must never alias a real manifest ID.
    item = make_common_food_item(0)
    item.source_id = f"fixture-{index}"
    item.nutrition_inputs[0]["record_id"] = item.source_id
    return item


def _admissible_off_food_fixture(identity: str) -> OFFFoodItem:
    """Build one complete deterministic OFF result without provider access."""
    nutrients = {"protein_g": 7.0, "fat_g": 2.0, "carbs_g": 3.0}
    return OFFFoodItem(
        code=f"off-{identity}",
        product_name=f"OFF {identity}",
        categories=["fixture"],
        nutrients_per_100g=nutrients,
        ingredients_text=None,
        brands=None,
        labels=[],
        countries=["TEST"],
        packaging=[],
        image_url=None,
        last_modified_t=1,
        nutrition_inputs=[
            {
                "source": "off",
                "record_id": f"off-{identity}",
                "version_ref": "1",
                "nutrients": nutrients,
                "raw_payload": {},
            }
        ],
        nutrition_provenance={key: "estimate" for key in nutrients},
        nutrition_nutrient_confidence={key: 0.4 for key in nutrients},
        nutrition_confidence=0.4,
    )


def _off_backup_item(index: int) -> "UnifiedFoodItem":
    from core.food_apis.unified_db import UnifiedFoodItem

    return UnifiedFoodItem.from_off_item(_admissible_off_food_fixture(str(index)))


def _establish_version(manager: "DatabaseUpdateManager", source: str) -> "DatabaseVersion":
    """Install valid current bytes so a negative test actually reaches its requested target."""
    from core.food_apis.update_manager import DatabaseVersion

    if source == "usda":
        envelope = make_common_foods_envelope()
        (manager.unified_db.cache_dir / "common_foods.json").write_text(
            json.dumps(envelope), encoding="utf-8"
        )
        rows = envelope["items"]
    else:
        rows = {"entry": asdict(_off_backup_item(99))}
        manager._write_backup_snapshot(source, "v1", rows)
    version = DatabaseVersion(
        source, "v1", "2026-08-11T00:00:00+00:00", len(rows), manager._calculate_checksum(rows), {}
    )
    manager.versions[source] = version
    manager._save_versions()
    return version


class TestFoodSnapshotRecovery:
    """Verify persistence across retries, invalid evidence and interrupted publication."""

    def test_load_versions_file_not_exists(self) -> None:
        """Test _load_versions with non-existent file."""
        from core.food_apis.update_manager import DatabaseUpdateManager

        with tempfile.TemporaryDirectory() as temp_dir:
            # Use a subdirectory that doesn't exist yet
            manager = DatabaseUpdateManager(cache_dir=os.path.join(temp_dir, "nonexistent"))
            # Should handle gracefully
            assert isinstance(manager.versions, dict)

    def test_load_versions_invalid_json(self) -> None:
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

    def test_save_versions_exception(self) -> None:
        """Version publication failures are explicit and leave no partial target."""
        from core.food_apis.unified_db import CommonFoodsCacheAdmissionError
        from core.food_apis.update_manager import DatabaseUpdateManager

        with tempfile.TemporaryDirectory() as temp_dir:
            manager = DatabaseUpdateManager(cache_dir=temp_dir)

            # Mock json.dump to raise an exception
            with patch(
                "core.food_apis.update_manager.json.dump",
                side_effect=Exception("Test error"),
            ):
                with pytest.raises(
                    CommonFoodsCacheAdmissionError,
                    match="Database versions publication failed",
                ):
                    manager._save_versions()

            assert not manager.versions_file.exists()
            assert not list(Path(temp_dir).glob(".database_versions.json.*.tmp"))

    def test_save_versions_parent_fsync_failure_restores_exact_prior_bytes(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from core.food_apis import update_manager as update_manager_module
        from core.food_apis.unified_db import CommonFoodsCacheAdmissionError
        from core.food_apis.update_manager import DatabaseUpdateManager, DatabaseVersion

        manager = DatabaseUpdateManager(cache_dir=tmp_path)
        manager.versions["usda"] = DatabaseVersion(
            source="usda",
            version="established-v1",
            last_updated="2026-08-11T00:00:00+00:00",
            record_count=23,
            checksum="established",
            metadata={},
        )
        manager._save_versions()
        prior_bytes = manager.versions_file.read_bytes()
        manager.versions["usda"].version = "replacement-v2"
        real_fsync = os.fsync
        fsync_count = 0

        def fail_first_parent_fsync(descriptor: int) -> None:
            nonlocal fsync_count
            fsync_count += 1
            if fsync_count == 2:
                raise OSError("forced version parent fsync failure")
            real_fsync(descriptor)

        monkeypatch.setattr(update_manager_module.os, "fsync", fail_first_parent_fsync)

        with pytest.raises(
            CommonFoodsCacheAdmissionError,
            match="Database versions publication failed",
        ):
            manager._save_versions()

        assert manager.versions_file.read_bytes() == prior_bytes
        assert fsync_count == 4
        assert not list(tmp_path.glob(".database_versions.json.*.tmp"))

    def test_save_versions_restore_failure_is_distinct_and_logged(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        from core.food_apis import update_manager as update_manager_module
        from core.food_apis.unified_db import CommonFoodsCacheAdmissionError
        from core.food_apis.update_manager import DatabaseUpdateManager, DatabaseVersion

        manager = DatabaseUpdateManager(cache_dir=tmp_path)
        manager.versions["usda"] = DatabaseVersion(
            source="usda",
            version="established-v1",
            last_updated="2026-08-11T00:00:00+00:00",
            record_count=23,
            checksum="established",
            metadata={},
        )
        manager._save_versions()
        manager.versions["usda"].version = "replacement-v2"
        real_fsync = os.fsync
        fsync_count = 0

        def fail_parent_fsync(descriptor: int) -> None:
            nonlocal fsync_count
            fsync_count += 1
            if fsync_count == 2:
                raise OSError("forced version parent fsync failure")
            real_fsync(descriptor)

        restoration = MagicMock(side_effect=OSError("forced exact restoration failure"))
        monkeypatch.setattr(update_manager_module.os, "fsync", fail_parent_fsync)
        monkeypatch.setattr(update_manager_module, "_restore_exact_file_state", restoration)
        caplog.set_level(logging.ERROR, logger="core.food_apis.update_manager")

        with pytest.raises(
            CommonFoodsCacheAdmissionError,
            match="Database versions restore failed after publication",
        ):
            manager._save_versions()

        restoration.assert_called_once()
        assert [record.getMessage() for record in caplog.records] == [
            "Database versions restore failed after publication; category=OSError"
        ]
        assert not list(tmp_path.glob(".database_versions.json.*.tmp"))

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

    def test_check_usda_updates_no_current_version(self) -> None:
        """Test _check_usda_updates with no current version."""
        from core.food_apis.update_manager import DatabaseUpdateManager

        with tempfile.TemporaryDirectory() as temp_dir:
            manager = DatabaseUpdateManager(cache_dir=temp_dir)

            # Clear any existing versions
            manager.versions.clear()

            # Should return True when no current version
            result = asyncio.run(manager._check_usda_updates())
            assert result is True

    def test_check_usda_updates_interval_not_passed(self) -> None:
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
            def bad_callback(result: object) -> None:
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
        from core.food_apis.unified_db import COMMON_FOODS_MANIFEST
        from core.food_apis.update_manager import DatabaseUpdateManager, DatabaseVersion

        with tempfile.TemporaryDirectory() as temp_dir:
            manager = DatabaseUpdateManager(cache_dir=temp_dir)

            test_data = {
                name: _admissible_common_food_fixture(index)
                for index, name in enumerate(COMMON_FOODS_MANIFEST)
            }
            checksum_data = {name: asdict(food) for name, food in test_data.items()}
            checksum = manager._calculate_checksum(checksum_data)

            version = DatabaseVersion(
                source="usda",
                version="1.0",
                last_updated="2023-01-01T10:00:00",
                record_count=len(COMMON_FOODS_MANIFEST),
                checksum=checksum,
                metadata={},
            )
            manager.versions["usda"] = version
            (Path(temp_dir) / "common_foods.json").write_text(
                json.dumps(
                    make_common_foods_envelope(
                        **{name: asdict(food) for name, food in test_data.items()}
                    )
                ),
                encoding="utf-8",
            )

            with patch.object(
                manager.unified_db, "get_common_foods_database", new_callable=AsyncMock
            ) as mock_get_foods:
                mock_get_foods.return_value = test_data

                result = asyncio.run(manager._update_usda_database(force=False))
                assert result.success is True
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
                mock_food = make_common_food_item(0)
                mock_food.name = ""
                mock_food.source = ""
                mock_get_foods.return_value = {"invalid_food": mock_food}

                # Should detect validation errors
                result = asyncio.run(manager._update_usda_database())
                assert result.success is False
                assert result.errors == ["Food invalid_food missing required fields"]

    def test_usda_validation_and_compensation_failures_preserve_both_errors(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from core.food_apis import update_manager as update_manager_module
        from core.food_apis.update_manager import DatabaseUpdateManager

        manager = DatabaseUpdateManager(cache_dir=tmp_path)
        candidate = _admissible_common_food_fixture(106)
        monkeypatch.setattr(
            manager.unified_db,
            "get_common_foods_database",
            AsyncMock(return_value={"candidate": candidate}),
        )
        monkeypatch.setattr(
            manager,
            "_validate_food_data",
            AsyncMock(return_value=["candidate_failed_validation"]),
        )
        monkeypatch.setattr(
            update_manager_module,
            "_restore_exact_file_state",
            MagicMock(side_effect=OSError("forced compensation failure")),
        )

        result = asyncio.run(manager._update_usda_database(force=True))

        assert result.success is False
        assert result.errors == [
            "candidate_failed_validation",
            "common_food_cache_admission_failed",
        ]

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

    @pytest.mark.parametrize(
        ("source", "update_method_name"),
        [
            ("usda", "_update_usda_database"),
            ("openfoodfacts", "_update_off_database"),
        ],
    )
    @pytest.mark.parametrize("cache_failure", ["missing", "unreadable"])
    def test_established_version_backup_failure_stops_before_acquisition(
        self,
        source: str,
        update_method_name: str,
        cache_failure: str,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """An established version without readable disk truth fails before providers."""
        from core.food_apis.unified_db import COMMON_FOODS_MANIFEST
        from core.food_apis.update_manager import DatabaseUpdateManager, DatabaseVersion

        sensitive_marker = f"{source}-backup-sensitive-marker-cc51"

        with tempfile.TemporaryDirectory() as temp_dir:
            manager = DatabaseUpdateManager(cache_dir=temp_dir)
            established_version = DatabaseVersion(
                source=source,
                version="established-v1",
                last_updated="2026-08-10T00:00:00+00:00",
                record_count=len(COMMON_FOODS_MANIFEST),
                checksum="established-checksum",
                metadata={"state": "established"},
            )
            manager.versions[source] = established_version
            versions_before = dict(manager.versions)
            source_truth = (
                Path(temp_dir) / "common_foods.json"
                if source == "usda"
                else Path(temp_dir) / f"{source}_backup_{established_version.version}.json"
            )
            if cache_failure == "unreadable":
                source_truth.write_text(
                    f'{{"{sensitive_marker}":',
                    encoding="utf-8",
                )
                source_truth_bytes = source_truth.read_bytes()

            acquisition = AsyncMock()
            validation = AsyncMock(return_value=[])
            checksum = MagicMock(return_value="replacement-checksum")
            backup_load = AsyncMock(return_value={})
            version_save = MagicMock()
            cleanup = AsyncMock()
            off_search = AsyncMock(return_value=[])
            off_client = MagicMock()
            off_client.search_products = off_search

            monkeypatch.setattr(manager.unified_db, "get_common_foods_database", acquisition)
            monkeypatch.setattr(manager, "_validate_food_data", validation)
            monkeypatch.setattr(manager, "_calculate_checksum", checksum)
            monkeypatch.setattr(manager, "_load_backup", backup_load)
            monkeypatch.setattr(manager, "_save_versions", version_save)
            monkeypatch.setattr(manager, "_cleanup_old_backups", cleanup)
            monkeypatch.setattr(manager, "off_client", off_client)
            monkeypatch.setattr(
                "core.food_apis.update_manager.asyncio.sleep",
                AsyncMock(),
            )
            caplog.set_level(logging.ERROR, logger="core.food_apis.update_manager")

            update_method = getattr(manager, update_method_name)
            result = asyncio.run(update_method(force=False))

            assert result.success is False
            assert result.source == source
            assert result.old_version == "established-v1"
            assert result.new_version is None
            assert result.records_added == 0
            assert result.records_updated == 0
            assert result.records_removed == 0
            assert result.errors == ["common_food_cache_admission_failed"]
            acquisition.assert_not_awaited()
            validation.assert_not_awaited()
            checksum.assert_not_called()
            backup_load.assert_not_awaited()
            version_save.assert_not_called()
            cleanup.assert_not_awaited()
            if source == "openfoodfacts":
                off_search.assert_not_awaited()
            assert manager.versions == versions_before
            if cache_failure == "unreadable":
                assert source_truth.read_bytes() == source_truth_bytes
            else:
                assert not list(Path(temp_dir).glob(f"{source}_backup_*.json"))

            expected_log = (
                f"Database update stopped; source={source}; category=CommonFoodsCacheAdmissionError"
            )
            matching_records = [
                record
                for record in caplog.records
                if record.name == "core.food_apis.update_manager"
                and record.getMessage() == expected_log
            ]
            assert len(matching_records) == 1
            assert matching_records[0].exc_info is None
            assert sensitive_marker not in caplog.text
            assert sensitive_marker not in repr(matching_records[0].args)

    def test_validate_food_data_missing_fields(self) -> None:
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

    def test_validate_food_data_missing_nutrients(self) -> None:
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

    def test_validate_food_data_negative_values(self) -> None:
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

    def test_validate_food_data_unrealistic_values(self) -> None:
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

    def test_validate_food_data_optional_carbs(self) -> None:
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

    @pytest.mark.parametrize("cache_shape", ["legacy", "versioned"])
    def test_create_backup_uses_disk_truth_before_explicit_reacquisition(
        self,
        cache_shape: str,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Backup preserves established disk truth without repairing the live cache."""
        from core.food_apis.unified_db import (
            COMMON_FOODS_CACHE_SCHEMA_VERSION,
            COMMON_FOODS_MANIFEST,
            COMMON_FOODS_MANIFEST_VERSION,
        )
        from core.food_apis.update_manager import DatabaseUpdateManager, DatabaseVersion

        with tempfile.TemporaryDirectory() as temp_dir:
            manager = DatabaseUpdateManager(cache_dir=temp_dir)
            marker = f"established-{cache_shape}-marker"
            established_items = {
                name: asdict(_admissible_common_food_fixture(index))
                for index, name in enumerate(COMMON_FOODS_MANIFEST)
            }
            first_manifest_name = next(iter(COMMON_FOODS_MANIFEST))
            established_items[first_manifest_name]["name"] = marker
            assert set(established_items) == set(COMMON_FOODS_MANIFEST)
            assert len(established_items) == len(COMMON_FOODS_MANIFEST)
            assert established_items[first_manifest_name]["name"] == marker
            cache_payload: object = established_items
            if cache_shape == "versioned":
                cache_payload = {
                    "schema_version": COMMON_FOODS_CACHE_SCHEMA_VERSION,
                    "manifest_version": COMMON_FOODS_MANIFEST_VERSION,
                    "items": established_items,
                }
            cache_file = Path(temp_dir) / "common_foods.json"
            cache_file.write_text(json.dumps(cache_payload), encoding="utf-8")
            established_bytes = cache_file.read_bytes()
            replacement_envelope = {
                "schema_version": COMMON_FOODS_CACHE_SCHEMA_VERSION,
                "manifest_version": COMMON_FOODS_MANIFEST_VERSION,
                "items": {
                    name: asdict(_admissible_common_food_fixture(index))
                    for index, name in enumerate(COMMON_FOODS_MANIFEST)
                },
            }
            acquisition = AsyncMock(return_value=replacement_envelope)
            monkeypatch.setattr(
                manager.unified_db,
                "_acquire_common_foods_envelope",
                acquisition,
            )
            canonical_foods = manager.unified_db._validate_common_foods_envelope(
                {
                    "schema_version": COMMON_FOODS_CACHE_SCHEMA_VERSION,
                    "manifest_version": COMMON_FOODS_MANIFEST_VERSION,
                    "items": established_items,
                }
            )
            canonical_mapping = {name: asdict(food) for name, food in canonical_foods.items()}
            manager.versions["usda"] = DatabaseVersion(
                source="usda",
                version="1.0",
                last_updated="2026-08-11T00:00:00+00:00",
                record_count=len(canonical_mapping),
                checksum=manager._calculate_checksum(canonical_mapping),
                metadata={"state": "established"},
            )

            if cache_shape == "legacy":
                from core.food_apis.unified_db import CommonFoodsCacheAdmissionError

                with pytest.raises(CommonFoodsCacheAdmissionError):
                    asyncio.run(manager._create_backup("usda", "1.0"))
                assert cache_file.read_bytes() == established_bytes
                assert not (Path(temp_dir) / "usda_backup_1.0.json").exists()
                with pytest.raises(CommonFoodsCacheAdmissionError, match="envelope fields"):
                    asyncio.run(manager.unified_db.get_common_foods_database())
                assert cache_file.read_bytes() == established_bytes
                acquisition.assert_not_awaited()
                return
            asyncio.run(manager._create_backup("usda", "1.0"))

            acquisition.assert_not_awaited()
            assert cache_file.read_bytes() == established_bytes
            backup_file = Path(temp_dir) / "usda_backup_1.0.json"
            assert json.loads(backup_file.read_text(encoding="utf-8")) == cache_payload
            assert marker in backup_file.read_text(encoding="utf-8")

            asyncio.run(manager.unified_db.get_common_foods_database())

            acquisition.assert_not_awaited()

    @pytest.mark.parametrize(
        "invalid_envelope",
        ["stale_schema", "stale_manifest", "incomplete_manifest"],
    )
    def test_versioned_usda_backup_rejects_noncanonical_envelope_before_replacement(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        invalid_envelope: str,
    ) -> None:
        from core.food_apis.unified_db import (
            COMMON_FOODS_CACHE_SCHEMA_VERSION,
            COMMON_FOODS_MANIFEST,
            COMMON_FOODS_MANIFEST_VERSION,
            CommonFoodsCacheAdmissionError,
        )
        from core.food_apis.update_manager import DatabaseUpdateManager

        manager = DatabaseUpdateManager(cache_dir=tmp_path)
        envelope: dict[str, object] = {
            "schema_version": COMMON_FOODS_CACHE_SCHEMA_VERSION,
            "manifest_version": COMMON_FOODS_MANIFEST_VERSION,
            "items": {
                name: asdict(_admissible_common_food_fixture(index))
                for index, name in enumerate(COMMON_FOODS_MANIFEST)
            },
        }
        if invalid_envelope == "stale_schema":
            envelope["schema_version"] = "common-foods-cache.stale"
        elif invalid_envelope == "stale_manifest":
            envelope["manifest_version"] = "common-foods-manifest.stale"
        else:
            items = envelope["items"]
            assert isinstance(items, dict)
            items.pop(next(iter(COMMON_FOODS_MANIFEST)))

        cache_file = tmp_path / "common_foods.json"
        cache_file.write_text(json.dumps(envelope), encoding="utf-8")
        provider_acquisition = AsyncMock()
        monkeypatch.setattr(
            manager.unified_db,
            "_acquire_common_foods_envelope",
            provider_acquisition,
        )
        backup_file = tmp_path / "usda_backup_established.json"
        established_backup_bytes = b"established-usda-backup"
        backup_file.write_bytes(established_backup_bytes)

        with pytest.raises(CommonFoodsCacheAdmissionError):
            asyncio.run(manager._create_backup("usda", "established"))

        provider_acquisition.assert_not_awaited()
        assert backup_file.read_bytes() == established_backup_bytes

    def test_existing_identical_usda_backup_is_byte_preserving_noop(
        self,
        tmp_path: Path,
    ) -> None:
        from core.food_apis.unified_db import (
            COMMON_FOODS_CACHE_SCHEMA_VERSION,
            COMMON_FOODS_MANIFEST,
            COMMON_FOODS_MANIFEST_VERSION,
        )
        from core.food_apis.update_manager import DatabaseUpdateManager, DatabaseVersion

        manager = DatabaseUpdateManager(cache_dir=tmp_path)
        established_items = {
            name: asdict(_admissible_common_food_fixture(index))
            for index, name in enumerate(COMMON_FOODS_MANIFEST)
        }
        envelope = {
            "schema_version": COMMON_FOODS_CACHE_SCHEMA_VERSION,
            "manifest_version": COMMON_FOODS_MANIFEST_VERSION,
            "items": established_items,
        }
        (tmp_path / "common_foods.json").write_text(json.dumps(envelope), encoding="utf-8")
        canonical_foods = manager.unified_db._validate_common_foods_envelope(envelope)
        canonical_mapping = {name: asdict(food) for name, food in canonical_foods.items()}
        manager.versions["usda"] = DatabaseVersion(
            source="usda",
            version="established",
            last_updated="2026-08-11T00:00:00+00:00",
            record_count=23,
            checksum=manager._calculate_checksum(canonical_mapping),
            metadata={"state": "established"},
        )
        backup_file = tmp_path / "usda_backup_established.json"
        backup_bytes = json.dumps(
            envelope,
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
        backup_file.write_bytes(backup_bytes)

        asyncio.run(manager._create_backup("usda", "established"))

        assert backup_file.read_bytes() == backup_bytes

    @pytest.mark.parametrize("existing_shape", ["malformed", "conflicting", "number-type"])
    def test_existing_invalid_usda_backup_is_rejected_without_byte_change(
        self,
        tmp_path: Path,
        existing_shape: str,
    ) -> None:
        from core.food_apis.unified_db import (
            COMMON_FOODS_CACHE_SCHEMA_VERSION,
            COMMON_FOODS_MANIFEST,
            COMMON_FOODS_MANIFEST_VERSION,
            CommonFoodsCacheAdmissionError,
        )
        from core.food_apis.update_manager import DatabaseUpdateManager, DatabaseVersion

        manager = DatabaseUpdateManager(cache_dir=tmp_path)
        established_items = {
            name: asdict(_admissible_common_food_fixture(index))
            for index, name in enumerate(COMMON_FOODS_MANIFEST)
        }
        envelope = {
            "schema_version": COMMON_FOODS_CACHE_SCHEMA_VERSION,
            "manifest_version": COMMON_FOODS_MANIFEST_VERSION,
            "items": established_items,
        }
        (tmp_path / "common_foods.json").write_text(json.dumps(envelope), encoding="utf-8")
        canonical_foods = manager.unified_db._validate_common_foods_envelope(envelope)
        canonical_mapping = {name: asdict(food) for name, food in canonical_foods.items()}
        manager.versions["usda"] = DatabaseVersion(
            source="usda",
            version="established",
            last_updated="2026-08-11T00:00:00+00:00",
            record_count=23,
            checksum=manager._calculate_checksum(canonical_mapping),
            metadata={"state": "established"},
        )
        backup_file = tmp_path / "usda_backup_established.json"
        if existing_shape == "malformed":
            backup_bytes = b'{"malformed":'
        else:
            conflicting_items = json.loads(json.dumps(established_items))
            selected = conflicting_items[next(iter(COMMON_FOODS_MANIFEST))]
            if existing_shape == "number-type":
                selected["cost_per_100g"] = 1
                assert conflicting_items == established_items
                assert (
                    manager._calculate_checksum(conflicting_items)
                    != manager.versions["usda"].checksum
                )
            else:
                selected["name"] = "Conflicting USDA row"
            backup_bytes = json.dumps({**envelope, "items": conflicting_items}).encode()
        backup_file.write_bytes(backup_bytes)

        with pytest.raises(
            CommonFoodsCacheAdmissionError,
            match="Established source snapshot cannot be backed up",
        ):
            asyncio.run(manager._create_backup("usda", "established"))

        assert backup_file.read_bytes() == backup_bytes

    @pytest.mark.parametrize(
        "metadata_mismatch",
        ["source", "version", "record_count", "checksum"],
    )
    def test_usda_backup_requires_exact_established_version_metadata(
        self,
        tmp_path: Path,
        metadata_mismatch: str,
    ) -> None:
        from core.food_apis.unified_db import (
            COMMON_FOODS_CACHE_SCHEMA_VERSION,
            COMMON_FOODS_MANIFEST,
            COMMON_FOODS_MANIFEST_VERSION,
            CommonFoodsCacheAdmissionError,
        )
        from core.food_apis.update_manager import DatabaseUpdateManager, DatabaseVersion

        manager = DatabaseUpdateManager(cache_dir=tmp_path)
        established_items = {
            name: asdict(_admissible_common_food_fixture(index))
            for index, name in enumerate(COMMON_FOODS_MANIFEST)
        }
        envelope = {
            "schema_version": COMMON_FOODS_CACHE_SCHEMA_VERSION,
            "manifest_version": COMMON_FOODS_MANIFEST_VERSION,
            "items": established_items,
        }
        (tmp_path / "common_foods.json").write_text(json.dumps(envelope), encoding="utf-8")
        canonical_foods = manager.unified_db._validate_common_foods_envelope(envelope)
        canonical_mapping = {name: asdict(food) for name, food in canonical_foods.items()}
        metadata_source = "openfoodfacts" if metadata_mismatch == "source" else "usda"
        metadata_version = "different" if metadata_mismatch == "version" else "established"
        metadata_record_count = 22 if metadata_mismatch == "record_count" else 23
        metadata_checksum = (
            "different"
            if metadata_mismatch == "checksum"
            else manager._calculate_checksum(canonical_mapping)
        )
        manager.versions["usda"] = DatabaseVersion(
            source=metadata_source,
            version=metadata_version,
            last_updated="2026-08-11T00:00:00+00:00",
            record_count=metadata_record_count,
            checksum=metadata_checksum,
            metadata={"state": "established"},
        )
        backup_file = tmp_path / "usda_backup_established.json"
        prior_bytes = b"pre-existing-backup-bytes"
        backup_file.write_bytes(prior_bytes)

        with pytest.raises(
            CommonFoodsCacheAdmissionError,
            match="Established source snapshot cannot be backed up",
        ):
            asyncio.run(manager._create_backup("usda", "established"))

        assert backup_file.read_bytes() == prior_bytes

    @pytest.mark.parametrize("retention", [0, 1])
    def test_same_second_off_publications_preserve_the_active_snapshot(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, retention: int
    ) -> None:
        from core.food_apis.update_manager import DatabaseUpdateManager

        manager = DatabaseUpdateManager(cache_dir=tmp_path, max_rollback_versions=retention)
        monkeypatch.setattr("core.food_apis.update_manager.asyncio.sleep", AsyncMock())
        monkeypatch.setattr(
            "core.food_apis.update_manager.now_utc",
            lambda: datetime(2026, 8, 11, 12, 0, 0, tzinfo=timezone.utc),
        )
        search = AsyncMock(return_value=[_admissible_off_food_fixture("one")])
        manager.off_client = MagicMock(search_products=search)
        first = asyncio.run(manager._update_off_database(force=True))
        assert first.success and first.new_version
        old = tmp_path / f"openfoodfacts_backup_{first.new_version}.json"
        initial = old.read_bytes()
        search.return_value = [_admissible_off_food_fixture("two")]
        second = asyncio.run(manager._update_off_database(force=True))

        assert second.success and second.new_version
        assert first.new_version == second.old_version != second.new_version
        active = tmp_path / f"openfoodfacts_backup_{second.new_version}.json"
        assert active.read_bytes() != initial
        assert len(list(tmp_path.glob("openfoodfacts_backup_*.json"))) == retention + 1
        if retention:
            assert old.read_bytes() == initial
        else:
            assert not old.exists()
        asyncio.run(manager._create_backup("openfoodfacts", second.new_version))
        assert asyncio.run(manager._load_backup("openfoodfacts", second.new_version))

    @pytest.mark.parametrize("source", ["usda", "openfoodfacts"])
    def test_snapshot_provider_mismatch_rejects_write_read_and_rollback(
        self, tmp_path: Path, source: str
    ) -> None:
        from core.food_apis.unified_db import CommonFoodsCacheAdmissionError
        from core.food_apis.update_manager import DatabaseUpdateManager

        manager = DatabaseUpdateManager(cache_dir=tmp_path)
        usda = _admissible_common_food_fixture(91)
        off = _off_backup_item(91)
        right, wrong = (usda, off) if source == "usda" else (off, usda)
        mixed = (
            make_common_foods_envelope(spinach=asdict(wrong))
            if source == "usda"
            else {"first": asdict(right), "second": asdict(wrong)}
        )
        with pytest.raises(CommonFoodsCacheAdmissionError, match="source identity"):
            manager._write_backup_snapshot(source, "mixed", mixed)
        file = tmp_path / f"{source}_backup_mixed.json"
        assert not file.exists()
        file.write_text(json.dumps(mixed), encoding="utf-8")
        before = file.read_bytes()
        current = _establish_version(manager, source)
        version_bytes = manager.versions_file.read_bytes()
        with patch.object(manager, "_load_backup", wraps=manager._load_backup) as read:
            assert not asyncio.run(manager.rollback_database(source, "mixed"))
            read.assert_awaited_once_with(source, "mixed")
        assert manager.versions[source] is current
        assert file.read_bytes() == before
        assert manager.versions_file.read_bytes() == version_bytes

    def test_off_rollback_keeps_active_snapshot_outside_retention(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from core.food_apis.update_manager import DatabaseUpdateManager, DatabaseVersion

        source = "openfoodfacts"
        manager = DatabaseUpdateManager(cache_dir=tmp_path, max_rollback_versions=0)
        manager.versions[source] = DatabaseVersion(
            source,
            "v1",
            "2026-08-11T00:00:00+00:00",
            1,
            manager._calculate_checksum({"entry": asdict(_off_backup_item(99))}),
            {},
        )
        target = {"entry": _off_backup_item(55)}
        manager._write_backup_snapshot(source, "v1", {"entry": _off_backup_item(99)})
        manager._write_backup_snapshot(source, "v0", target)
        monkeypatch.setattr(
            "core.food_apis.update_manager.now_utc",
            lambda: datetime(2026, 8, 11, 12, 0, 0, tzinfo=timezone.utc),
        )
        manager._save_versions()
        version = "v0"
        for _ in range(3):
            assert asyncio.run(manager.rollback_database(source, version))
            current = manager.versions[source].version
            assert current != version
            assert list(tmp_path.glob("openfoodfacts_backup_*.json")) == [
                tmp_path / f"openfoodfacts_backup_{current}.json"
            ]
            assert asyncio.run(manager._load_backup(source, current)) == target
            version = current

    def test_snapshot_missing_directory_and_byte_limit_are_typed(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from core.food_apis.unified_db import CommonFoodsCacheAdmissionError
        from core.food_apis.update_manager import DatabaseUpdateManager

        manager = DatabaseUpdateManager(cache_dir=tmp_path)
        snapshot = {"entry": _off_backup_item(72)}
        manager._write_backup_snapshot("openfoodfacts", "v1", snapshot)
        file = tmp_path / "openfoodfacts_backup_v1.json"
        original = file.read_bytes()
        limit = "core.food_apis.update_manager._MAX_SNAPSHOT_BYTES"
        monkeypatch.setattr(limit, len(original))
        assert asyncio.run(manager._load_backup("openfoodfacts", "v1")) == snapshot
        monkeypatch.setattr(limit, len(original) - 1)
        assert asyncio.run(manager._load_backup("openfoodfacts", "v1")) == {}
        with pytest.raises(CommonFoodsCacheAdmissionError, match="byte limit"):
            manager._write_backup_snapshot("openfoodfacts", "v1", snapshot)
        assert file.read_bytes() == original
        missing_dir = tmp_path / "missing"
        other = DatabaseUpdateManager(cache_dir=missing_dir)
        missing_dir.rmdir()
        with pytest.raises(CommonFoodsCacheAdmissionError, match="path resolution failed"):
            other._write_backup_snapshot("openfoodfacts", "v1", snapshot)

    def test_first_and_second_off_updates_use_source_specific_backups(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """OFF establishes and revalidates its own snapshots without USDA cache truth."""
        from core.food_apis.openfoodfacts_client import OFFFoodItem
        from core.food_apis.update_manager import DatabaseUpdateManager

        manager = DatabaseUpdateManager(cache_dir=tmp_path)
        off_item = OFFFoodItem(
            code="off-source-snapshot-1",
            product_name="Source Snapshot Food",
            categories=["fixture"],
            nutrients_per_100g={"protein_g": 7.0, "fat_g": 2.0, "carbs_g": 3.0},
            ingredients_text=None,
            brands=None,
            labels=[],
            countries=["TEST"],
            packaging=[],
            image_url=None,
            last_modified_t=1,
            nutrition_inputs=[
                {
                    "source": "off",
                    "record_id": "off-source-snapshot-1",
                    "version_ref": "1",
                    "nutrients": {"protein_g": 7.0, "fat_g": 2.0, "carbs_g": 3.0},
                    "raw_payload": {},
                }
            ],
            nutrition_provenance={
                "protein_g": "estimate",
                "fat_g": "estimate",
                "carbs_g": "estimate",
            },
            nutrition_nutrient_confidence={
                "protein_g": 0.4,
                "fat_g": 0.4,
                "carbs_g": 0.4,
            },
            nutrition_confidence=0.4,
        )
        off_client = MagicMock()
        off_client.search_products = AsyncMock(return_value=[off_item])
        manager.off_client = off_client
        update_times = iter(
            [
                datetime(2026, 8, 11, 10, 0, 0, tzinfo=timezone.utc),
                datetime(2026, 8, 11, 10, 0, 1, tzinfo=timezone.utc),
            ]
        )
        monkeypatch.setattr("core.food_apis.update_manager.now_utc", lambda: next(update_times))
        monkeypatch.setattr("core.food_apis.update_manager.asyncio.sleep", AsyncMock())

        first = asyncio.run(manager._update_off_database(force=True))
        first_backup = tmp_path / f"openfoodfacts_backup_{first.new_version}.json"

        assert first.success is True
        assert first.old_version is None
        assert first.new_version and first.new_version.startswith("20260811_100000_")
        assert first_backup.exists()
        assert not (tmp_path / "common_foods.json").exists()
        first_backup_bytes = first_backup.read_bytes()
        first_snapshot = asyncio.run(manager._load_backup("openfoodfacts", first.new_version))
        assert tuple(first_snapshot) == ("source_snapshot_food",)

        second = asyncio.run(manager._update_off_database(force=True))
        second_backup = tmp_path / f"openfoodfacts_backup_{second.new_version}.json"

        assert second.success is True
        assert second.old_version == first.new_version
        assert second.new_version and second.new_version.startswith("20260811_100001_")
        assert first_backup.exists()
        assert first_backup.read_bytes() == first_backup_bytes
        assert second_backup.exists()
        assert not (tmp_path / "common_foods.json").exists()
        assert tuple(asyncio.run(manager._load_backup("openfoodfacts", second.new_version))) == (
            "source_snapshot_food",
        )

    def test_off_update_completes_seven_calls_then_versions_exact_persisted_mapping(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from core.food_apis.update_manager import DatabaseUpdateManager

        manager = DatabaseUpdateManager(cache_dir=tmp_path)
        calls: list[tuple[str, int]] = []
        conversions: list[str] = []
        searches = ("apple", "banana", "chicken", "bread", "milk", "cheese", "rice")

        async def search(search_term: str, page_size: int, *, strict: bool) -> list[OFFFoodItem]:
            assert strict is True
            calls.append((search_term, page_size))
            return [_admissible_off_food_fixture(search_term)]

        off_client = MagicMock()
        off_client.search_products = search
        manager.off_client = off_client
        from core.food_apis.unified_db import UnifiedFoodItem

        convert = UnifiedFoodItem.from_off_item

        def recording_conversion(off_item: OFFFoodItem) -> "UnifiedFoodItem":
            conversions.append(off_item.code)
            return convert(off_item)

        monkeypatch.setattr(UnifiedFoodItem, "from_off_item", recording_conversion)
        monkeypatch.setattr("core.food_apis.update_manager.asyncio.sleep", AsyncMock())
        monkeypatch.setattr(
            "core.food_apis.update_manager.now_utc",
            lambda: datetime(2026, 8, 11, 12, 0, 0, tzinfo=timezone.utc),
        )
        result = asyncio.run(manager._update_off_database(force=True))

        assert result.success is True
        assert calls == [(search, 5) for search in searches]
        assert conversions == [f"off-{search}" for search in searches]
        assert result.new_version and result.new_version.startswith("20260811_120000_")
        persisted = asyncio.run(manager._load_backup("openfoodfacts", result.new_version))
        persisted_mapping = {name: asdict(food) for name, food in persisted.items()}
        version = manager.versions["openfoodfacts"]
        assert version.record_count == len(persisted_mapping) == 7
        assert version.checksum == manager._calculate_checksum(persisted_mapping)

    @pytest.mark.parametrize("same_identity", [False, True], ids=["collision", "idempotent"])
    def test_off_update_normalized_key_collision_requires_stable_identity_parity(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        same_identity: bool,
    ) -> None:
        from core.food_apis.update_manager import DatabaseUpdateManager

        manager = DatabaseUpdateManager(cache_dir=tmp_path)
        first = _admissible_off_food_fixture("collision-a")
        second = _admissible_off_food_fixture("collision-a" if same_identity else "collision-b")
        first.product_name = "Normalized Collision!"
        second.product_name = "Normalized Collision"
        remaining = [
            _admissible_off_food_fixture(identity)
            for identity in ("chicken", "bread", "milk", "cheese", "rice")
        ]
        off_client = MagicMock()
        off_client.search_products = AsyncMock(
            side_effect=[[first], [second], *[[item] for item in remaining]]
        )
        manager.off_client = off_client
        monkeypatch.setattr("core.food_apis.update_manager.asyncio.sleep", AsyncMock())

        result = asyncio.run(manager._update_off_database(force=True))

        if same_identity:
            assert result.success is True
            assert result.new_version is not None
            persisted = asyncio.run(manager._load_backup("openfoodfacts", result.new_version))
            assert len(persisted) == 6
            assert persisted["normalized_collision"].source_id == "off-collision-a"
        else:
            assert result.success is False
            assert result.errors == ["common_food_cache_admission_failed"]
            assert "openfoodfacts" not in manager.versions
            assert not list(tmp_path.glob("openfoodfacts_backup_*.json"))

    @pytest.mark.parametrize("failure", ["empty", "conversion"])
    def test_off_update_refuses_partial_sweep_or_conversion_before_publication(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        failure: str,
    ) -> None:
        from core.food_apis.unified_db import UnifiedFoodItem
        from core.food_apis.update_manager import DatabaseUpdateManager

        manager = DatabaseUpdateManager(cache_dir=tmp_path)
        calls: list[str] = []
        searches = ("apple", "banana", "chicken", "bread", "milk", "cheese", "rice")

        async def search(search_term: str, page_size: int, *, strict: bool) -> list[OFFFoodItem]:
            assert strict is True
            assert page_size == 5
            calls.append(search_term)
            if failure == "empty" and search_term == "bread":
                return []
            return [_admissible_off_food_fixture(search_term)]

        off_client = MagicMock()
        off_client.search_products = search
        manager.off_client = off_client
        monkeypatch.setattr("core.food_apis.update_manager.asyncio.sleep", AsyncMock())
        if failure == "conversion":
            conversion = UnifiedFoodItem.from_off_item

            def fail_one_conversion(off_item: OFFFoodItem) -> "UnifiedFoodItem":
                if off_item.code == "off-chicken":
                    raise ValueError("forced conversion failure")
                return conversion(off_item)

            monkeypatch.setattr(UnifiedFoodItem, "from_off_item", fail_one_conversion)

        result = asyncio.run(manager._update_off_database(force=True))

        assert result.success is False
        assert calls == list(searches[:4] if failure == "empty" else searches)
        assert "openfoodfacts" not in manager.versions
        assert not list(tmp_path.glob("openfoodfacts_backup_*.json"))

    def test_off_update_cancellation_propagates_without_publication(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from core.food_apis.update_manager import DatabaseUpdateManager

        manager = DatabaseUpdateManager(cache_dir=tmp_path)
        off_client = MagicMock()
        off_client.search_products = AsyncMock(side_effect=asyncio.CancelledError)
        manager.off_client = off_client
        monkeypatch.setattr("core.food_apis.update_manager.asyncio.sleep", AsyncMock())

        with pytest.raises(asyncio.CancelledError):
            asyncio.run(manager._update_off_database(force=True))

        assert "openfoodfacts" not in manager.versions
        assert not list(tmp_path.glob("openfoodfacts_backup_*.json"))

    def test_off_update_version_failure_compensates_new_snapshot_and_memory_state(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from core.food_apis.unified_db import CommonFoodsCacheAdmissionError
        from core.food_apis.update_manager import DatabaseUpdateManager

        manager = DatabaseUpdateManager(cache_dir=tmp_path)
        off_client = MagicMock()
        off_client.search_products = AsyncMock(
            side_effect=[
                [_admissible_off_food_fixture(search)]
                for search in (
                    "apple",
                    "banana",
                    "chicken",
                    "bread",
                    "milk",
                    "cheese",
                    "rice",
                )
            ]
        )
        manager.off_client = off_client
        monkeypatch.setattr("core.food_apis.update_manager.asyncio.sleep", AsyncMock())
        monkeypatch.setattr(
            "core.food_apis.update_manager.now_utc",
            lambda: datetime(2026, 8, 11, 12, 30, 0, tzinfo=timezone.utc),
        )
        monkeypatch.setattr(
            manager,
            "_save_versions",
            MagicMock(
                side_effect=CommonFoodsCacheAdmissionError("forced version publication failure")
            ),
        )

        result = asyncio.run(manager._update_off_database(force=True))

        assert result.success is False
        assert result.errors == ["common_food_cache_admission_failed"]
        assert "openfoodfacts" not in manager.versions
        assert not list(tmp_path.glob("openfoodfacts_backup_*.json"))

    @pytest.mark.parametrize("snapshot_shape", ["empty", "malformed", "mixed"])
    def test_backup_snapshot_rejects_whole_invalid_payload_before_write(
        self,
        tmp_path: Path,
        snapshot_shape: str,
    ) -> None:
        from core.food_apis.unified_db import CommonFoodsCacheAdmissionError
        from core.food_apis.update_manager import DatabaseUpdateManager

        manager = DatabaseUpdateManager(cache_dir=tmp_path)
        valid_item = asdict(_off_backup_item(92))
        invalid_item = {"name": "Missing required reconstruction fields"}
        snapshots: dict[str, object] = {
            "empty": {},
            "malformed": {"invalid": invalid_item},
            "mixed": {"valid": valid_item, "invalid": invalid_item},
        }
        backup_file = tmp_path / f"openfoodfacts_backup_{snapshot_shape}.json"
        established_bytes = b"established-source-snapshot"
        backup_file.write_bytes(established_bytes)

        with pytest.raises(CommonFoodsCacheAdmissionError):
            manager._write_backup_snapshot(
                "openfoodfacts",
                snapshot_shape,
                snapshots[snapshot_shape],
            )

        assert backup_file.read_bytes() == established_bytes

    @pytest.mark.parametrize("failure", ["fsync", "replace"])
    def test_backup_snapshot_publication_failure_preserves_established_target(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        failure: str,
    ) -> None:
        from core.food_apis.unified_db import CommonFoodsCacheAdmissionError
        from core.food_apis.update_manager import DatabaseUpdateManager

        manager = DatabaseUpdateManager(cache_dir=tmp_path)
        backup_file = tmp_path / "openfoodfacts_backup_established.json"
        established_bytes = b"established-source-snapshot"
        backup_file.write_bytes(established_bytes)

        def fail_publication(*args: object) -> None:
            raise OSError(f"forced {failure} failure")

        monkeypatch.setattr(
            f"core.food_apis.update_manager.os.{failure}",
            fail_publication,
        )

        with pytest.raises(
            CommonFoodsCacheAdmissionError,
            match="Backup snapshot write failed",
        ):
            manager._write_backup_snapshot(
                "openfoodfacts",
                "established",
                {"valid": asdict(_off_backup_item(94))},
            )

        assert backup_file.read_bytes() == established_bytes
        assert not list(tmp_path.glob(f".{backup_file.name}.*.tmp"))

    def test_backup_snapshot_fsyncs_parent_and_closes_descriptor(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from core.food_apis import update_manager as update_manager_module
        from core.food_apis.update_manager import DatabaseUpdateManager

        manager = DatabaseUpdateManager(cache_dir=tmp_path)
        backup_file = tmp_path / "openfoodfacts_backup_parent-fsync.json"
        events: list[tuple[str, int | None]] = []
        real_fsync = os.fsync
        real_close = os.close
        real_replace = os.replace

        def recording_fsync(descriptor: int) -> None:
            events.append(("fsync", descriptor))
            real_fsync(descriptor)

        def recording_replace(source: str | Path, target: str | Path) -> None:
            real_replace(source, target)
            events.append(("replace", None))

        def recording_close(descriptor: int) -> None:
            events.append(("close", descriptor))
            real_close(descriptor)

        monkeypatch.setattr(update_manager_module.os, "fsync", recording_fsync)
        monkeypatch.setattr(update_manager_module.os, "replace", recording_replace)
        monkeypatch.setattr(update_manager_module.os, "close", recording_close)

        manager._write_backup_snapshot(
            "openfoodfacts",
            "parent-fsync",
            {"valid": _off_backup_item(96)},
        )

        fsync_events = [event for event in events if event[0] == "fsync"]
        assert len(fsync_events) == 2
        parent_descriptor = fsync_events[-1][1]
        assert parent_descriptor is not None
        # Descriptor-bound reads close their parent directories before publication.
        assert [event[0] for event in events] == [
            "fsync",
            "close",
            "close",
            "replace",
            "fsync",
            "close",
        ]
        assert events[-2:] == [
            ("fsync", parent_descriptor),
            ("close", parent_descriptor),
        ]

    @pytest.mark.parametrize(
        "prior_target_bytes",
        [b"exact-prior-backup", None],
        ids=["existing-target", "no-prior-target"],
    )
    def test_backup_parent_fsync_failure_restores_prior_state_and_closes_descriptors(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        prior_target_bytes: bytes | None,
    ) -> None:
        from core.food_apis import update_manager as update_manager_module
        from core.food_apis.unified_db import CommonFoodsCacheAdmissionError
        from core.food_apis.update_manager import DatabaseUpdateManager

        manager = DatabaseUpdateManager(cache_dir=tmp_path)
        backup_file = tmp_path / "openfoodfacts_backup_parent-fsync-failure.json"
        if prior_target_bytes is not None:
            backup_file.write_bytes(prior_target_bytes)
        fsync_descriptors: list[int] = []
        closed_descriptors: list[int] = []
        real_fsync = os.fsync
        real_close = os.close

        def fail_first_parent_fsync(descriptor: int) -> None:
            fsync_descriptors.append(descriptor)
            if len(fsync_descriptors) == 2:
                raise OSError("forced backup parent fsync failure")
            real_fsync(descriptor)

        def recording_close(descriptor: int) -> None:
            closed_descriptors.append(descriptor)
            real_close(descriptor)

        monkeypatch.setattr(update_manager_module.os, "fsync", fail_first_parent_fsync)
        monkeypatch.setattr(update_manager_module.os, "close", recording_close)

        with pytest.raises(CommonFoodsCacheAdmissionError, match="Backup snapshot write failed"):
            manager._write_backup_snapshot(
                "openfoodfacts",
                "parent-fsync-failure",
                {"valid": _off_backup_item(97)},
            )

        expected_fsync_count = 4 if prior_target_bytes is not None else 3
        assert len(fsync_descriptors) == expected_fsync_count
        assert fsync_descriptors[1] in closed_descriptors
        assert fsync_descriptors[-1] in closed_descriptors
        if prior_target_bytes is None:
            assert not backup_file.exists()
        else:
            assert backup_file.read_bytes() == prior_target_bytes
        assert not list(tmp_path.glob(f".{backup_file.name}.*.tmp"))

    @pytest.mark.parametrize(
        ("source", "version"),
        [
            ("usda", "../escape"),
            ("usda", "/absolute/path"),
            ("USDA", "valid-version"),
            ("openfoodfacts", "v" * 129),
        ],
    )
    def test_backup_path_resolver_rejects_unsafe_source_or_version(
        self,
        tmp_path: Path,
        source: str,
        version: str,
    ) -> None:
        from core.food_apis.unified_db import CommonFoodsCacheAdmissionError
        from core.food_apis.update_manager import DatabaseUpdateManager

        manager = DatabaseUpdateManager(cache_dir=tmp_path)

        with pytest.raises(CommonFoodsCacheAdmissionError):
            manager._write_backup_snapshot(
                source,
                version,
                {"valid": _admissible_common_food_fixture(98)},
            )

        assert not list(tmp_path.glob("*_backup_*.json"))

    def test_backup_path_resolver_rejects_symlink_input_and_target(
        self,
        tmp_path: Path,
    ) -> None:
        from core.food_apis.unified_db import CommonFoodsCacheAdmissionError
        from core.food_apis.update_manager import DatabaseUpdateManager

        cache_dir = tmp_path / "cache"
        manager = DatabaseUpdateManager(cache_dir=cache_dir)
        outside_file = tmp_path / "outside-backup.json"
        outside_bytes = json.dumps({"valid": asdict(_off_backup_item(99))}).encode()
        outside_file.write_bytes(outside_bytes)
        symlink = cache_dir / "openfoodfacts_backup_link.json"
        symlink.symlink_to(outside_file)

        assert asyncio.run(manager._load_backup("openfoodfacts", "link")) == {}
        with pytest.raises(CommonFoodsCacheAdmissionError):
            manager._write_backup_snapshot(
                "openfoodfacts",
                "link",
                {"replacement": _off_backup_item(100)},
            )
        with pytest.raises(CommonFoodsCacheAdmissionError):
            asyncio.run(manager._create_backup("openfoodfacts", "link"))

        assert symlink.is_symlink()
        assert outside_file.read_bytes() == outside_bytes

    @pytest.mark.parametrize(
        "invalid_shape",
        ["nonfinite", "confidence", "evidence", "provenance"],
    )
    def test_generic_backup_rejects_invalid_nutrition_evidence_as_a_whole(
        self,
        tmp_path: Path,
        invalid_shape: str,
    ) -> None:
        from core.food_apis.unified_db import CommonFoodsCacheAdmissionError
        from core.food_apis.update_manager import DatabaseUpdateManager

        manager = DatabaseUpdateManager(cache_dir=tmp_path)
        candidate = asdict(_admissible_common_food_fixture(0))
        nutrient = "nutrient_0"
        if invalid_shape == "nonfinite":
            candidate["nutrients_per_100g"][nutrient] = float("inf")
        elif invalid_shape == "confidence":
            candidate["nutrition_confidence"] = 1.1
        elif invalid_shape == "evidence":
            candidate["nutrition_inputs"][0]["record_id"] = ""
        else:
            candidate["nutrition_provenance"][nutrient] = "estimate"

        backup_file = tmp_path / f"usda_backup_{invalid_shape}.json"
        established_bytes = b"established-valid-backup"
        backup_file.write_bytes(established_bytes)

        with pytest.raises(CommonFoodsCacheAdmissionError):
            manager._write_backup_snapshot(
                "usda",
                invalid_shape,
                make_common_foods_envelope(chicken_breast=candidate),
            )

        assert backup_file.read_bytes() == established_bytes

    def test_generic_backup_loader_rejects_json_exponent_overflow(self, tmp_path: Path) -> None:
        from core.food_apis.update_manager import DatabaseUpdateManager

        manager = DatabaseUpdateManager(cache_dir=tmp_path)
        payload = json.dumps(make_common_foods_envelope())
        payload = payload.replace('"protein_g": 1.0', '"protein_g": 1e400', 1)
        assert "1e400" in payload
        (tmp_path / "usda_backup_overflow.json").write_text(
            payload,
            encoding="utf-8",
        )

        assert asyncio.run(manager._load_backup("usda", "overflow")) == {}

    def test_load_backup_rejects_mixed_snapshot_as_a_whole(
        self,
        tmp_path: Path,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        from core.food_apis.update_manager import DatabaseUpdateManager

        manager = DatabaseUpdateManager(cache_dir=tmp_path)
        backup_file = tmp_path / "openfoodfacts_backup_mixed.json"
        backup_file.write_text(
            json.dumps(
                {
                    "valid": asdict(_off_backup_item(93)),
                    "invalid": {"name": "Missing required reconstruction fields"},
                }
            ),
            encoding="utf-8",
        )
        caplog.set_level(logging.WARNING, logger="core.food_apis.update_manager")

        assert asyncio.run(manager._load_backup("openfoodfacts", "mixed")) == {}
        assert [record.getMessage() for record in caplog.records] == [
            "Backup snapshot rejected; "
            "source=openfoodfacts; category=CommonFoodsCacheAdmissionError"
        ]

    def test_rollback_refuses_empty_backup_without_mutating_version(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from core.food_apis.update_manager import DatabaseUpdateManager

        manager = DatabaseUpdateManager(cache_dir=tmp_path)
        established = _establish_version(manager, "openfoodfacts")
        (tmp_path / "openfoodfacts_backup_empty.json").write_text("{}", encoding="utf-8")
        save_versions = MagicMock()
        monkeypatch.setattr(manager, "_save_versions", save_versions)

        with patch.object(manager, "_load_backup", wraps=manager._load_backup) as read:
            success = asyncio.run(manager.rollback_database("openfoodfacts", "empty"))
            read.assert_awaited_once_with("openfoodfacts", "empty")

        assert success is False
        assert manager.versions["openfoodfacts"] is established
        save_versions.assert_not_called()

    def test_rollback_refuses_valid_backup_without_established_version(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        from core.food_apis.update_manager import DatabaseUpdateManager

        manager = DatabaseUpdateManager(cache_dir=tmp_path)
        manager._write_backup_snapshot(
            "openfoodfacts",
            "target-v1",
            {"target_food": _off_backup_item(107)},
        )
        backup_publication = MagicMock()
        version_publication = MagicMock()
        monkeypatch.setattr(manager, "_write_backup_snapshot", backup_publication)
        monkeypatch.setattr(manager, "_save_versions", version_publication)
        caplog.set_level(logging.WARNING, logger="core.food_apis.update_manager")

        success = asyncio.run(manager.rollback_database("openfoodfacts", "target-v1"))

        assert success is False
        assert manager.versions == {}
        backup_publication.assert_not_called()
        version_publication.assert_not_called()
        assert [record.getMessage() for record in caplog.records] == [
            "Rollback refused; source=openfoodfacts; no established version entry"
        ]

    def test_successful_off_rollback_persists_refreshable_version_snapshot(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from core.food_apis.openfoodfacts_client import OFFFoodItem
        from core.food_apis.update_manager import DatabaseUpdateManager, DatabaseVersion

        manager = DatabaseUpdateManager(cache_dir=tmp_path)
        manager.versions["openfoodfacts"] = DatabaseVersion(
            source="openfoodfacts",
            version="current-v2",
            last_updated="2026-08-11T09:00:00+00:00",
            record_count=1,
            checksum=manager._calculate_checksum({"current": asdict(_off_backup_item(96))}),
            metadata={},
        )
        manager._write_backup_snapshot(
            "openfoodfacts", "current-v2", {"current": _off_backup_item(96)}
        )
        manager._write_backup_snapshot(
            "openfoodfacts",
            "target-v1",
            {"target_food": _off_backup_item(95)},
        )
        update_times = iter(
            [
                datetime(2026, 8, 11, 10, 0, 0, tzinfo=timezone.utc),
                datetime(2026, 8, 11, 10, 0, 1, tzinfo=timezone.utc),
            ]
        )
        monkeypatch.setattr("core.food_apis.update_manager.now_utc", lambda: next(update_times))

        manager._save_versions()
        rolled_back = asyncio.run(manager.rollback_database("openfoodfacts", "target-v1"))
        rollback_version = manager.versions["openfoodfacts"].version
        assert rollback_version.startswith("rollback_20260811_100000_")
        rollback_backup = tmp_path / f"openfoodfacts_backup_{rollback_version}.json"

        assert rolled_back is True
        assert manager.versions["openfoodfacts"].version == rollback_version
        assert rollback_backup.exists()
        assert tuple(asyncio.run(manager._load_backup("openfoodfacts", rollback_version))) == (
            "target_food",
        )

        off_item = OFFFoodItem(
            code="off-after-rollback",
            product_name="OFF After Rollback",
            categories=["fixture"],
            nutrients_per_100g={"protein_g": 6.0, "fat_g": 2.0, "carbs_g": 4.0},
            ingredients_text=None,
            brands=None,
            labels=[],
            countries=["TEST"],
            packaging=[],
            image_url=None,
            last_modified_t=2,
            nutrition_inputs=[
                {
                    "source": "off",
                    "record_id": "off-after-rollback",
                    "version_ref": "2",
                    "nutrients": {"protein_g": 6.0, "fat_g": 2.0, "carbs_g": 4.0},
                    "raw_payload": {},
                }
            ],
            nutrition_provenance={
                "protein_g": "estimate",
                "fat_g": "estimate",
                "carbs_g": "estimate",
            },
            nutrition_nutrient_confidence={
                "protein_g": 0.4,
                "fat_g": 0.4,
                "carbs_g": 0.4,
            },
            nutrition_confidence=0.4,
        )
        off_client = MagicMock()
        off_client.search_products = AsyncMock(return_value=[off_item])
        manager.off_client = off_client
        monkeypatch.setattr("core.food_apis.update_manager.asyncio.sleep", AsyncMock())

        refresh = asyncio.run(manager._update_off_database(force=True))

        assert refresh.success is True
        assert refresh.old_version == rollback_version
        assert refresh.new_version and refresh.new_version.startswith("20260811_100001_")
        assert rollback_backup.exists()

    def test_usda_update_version_failure_restores_exact_prior_active_bytes(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from core.food_apis.unified_db import (
            COMMON_FOODS_CACHE_SCHEMA_VERSION,
            COMMON_FOODS_MANIFEST,
            COMMON_FOODS_MANIFEST_VERSION,
            CommonFoodsCacheAdmissionError,
        )
        from core.food_apis.update_manager import DatabaseUpdateManager

        manager = DatabaseUpdateManager(cache_dir=tmp_path)
        old_items = {
            name: asdict(_admissible_common_food_fixture(index))
            for index, name in enumerate(COMMON_FOODS_MANIFEST)
        }
        old_envelope: dict[str, object] = {
            "schema_version": COMMON_FOODS_CACHE_SCHEMA_VERSION,
            "manifest_version": COMMON_FOODS_MANIFEST_VERSION,
            "items": old_items,
        }
        active_cache = tmp_path / "common_foods.json"
        active_cache.write_text(json.dumps(old_envelope, separators=(",", ":")), encoding="utf-8")
        prior_bytes = active_cache.read_bytes()
        new_envelope = json.loads(json.dumps(old_envelope))
        new_items = new_envelope["items"]
        assert isinstance(new_items, dict)
        first_item = new_items[next(iter(COMMON_FOODS_MANIFEST))]
        assert isinstance(first_item, dict)
        first_item["name"] = "New authoritative candidate"
        new_foods = manager.unified_db._validate_common_foods_envelope(new_envelope)

        async def publish_candidate(*, force_refresh: bool) -> dict[str, "UnifiedFoodItem"]:
            assert force_refresh is True
            manager.unified_db._publish_common_foods_envelope(active_cache, new_envelope)
            return new_foods

        monkeypatch.setattr(manager.unified_db, "get_common_foods_database", publish_candidate)
        monkeypatch.setattr(
            manager,
            "_save_versions",
            MagicMock(
                side_effect=CommonFoodsCacheAdmissionError("forced version publication failure")
            ),
        )

        result = asyncio.run(manager.update_database("usda", force=True, refresh_usda_cache=True))

        assert result.success is False
        assert result.errors == ["common_food_cache_admission_failed"]
        assert active_cache.read_bytes() == prior_bytes
        assert "usda" not in manager.versions
        assert not list(tmp_path.glob(".common_foods.json.restore.*.tmp"))

    @pytest.mark.parametrize(
        "mismatch",
        ["missing", "flat", "v1", "invalid_v2", "checksum", "source", "count", "version"],
    )
    def test_usda_rollback_preserves_incompatible_active_state_despite_valid_target(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mismatch: str
    ) -> None:
        from core.food_apis.update_manager import DatabaseUpdateManager, DatabaseVersion

        manager = DatabaseUpdateManager(cache_dir=tmp_path)
        target = make_common_foods_envelope()
        manager._write_backup_snapshot("usda", "target", target)
        current = make_common_foods_envelope()
        current["items"]["spinach"]["name"] = "Current spinach"
        items = current["items"]
        if mismatch == "flat":
            current = items
        elif mismatch == "v1":
            current["schema_version"] = "common-foods-cache.v1"
            current["manifest_version"] = "common-foods-manifest.v1"
        elif mismatch == "invalid_v2":
            items.pop("spinach")
        active = tmp_path / "common_foods.json"
        if mismatch != "missing":
            active.write_text(json.dumps(current), encoding="utf-8")
        established = DatabaseVersion(
            source="openfoodfacts" if mismatch == "source" else "usda",
            version="../invalid" if mismatch == "version" else "current",
            last_updated="2026-08-11T09:00:00+00:00",
            record_count=len(items) + (1 if mismatch == "count" else 0),
            checksum="different" if mismatch == "checksum" else manager._calculate_checksum(items),
            metadata={},
        )
        manager.versions["usda"] = established
        manager._save_versions()
        before = {f.name: f.read_bytes() for f in tmp_path.iterdir()}
        publish = MagicMock(side_effect=AssertionError("unexpected publication"))
        monkeypatch.setattr(manager.unified_db, "_publish_common_foods_envelope", publish)
        try:
            assert asyncio.run(manager._load_backup("usda", "target"))
            assert not asyncio.run(manager.rollback_database("usda", "target"))
            publish.assert_not_called()
            assert manager.versions["usda"] is established
            assert {f.name: f.read_bytes() for f in tmp_path.iterdir()} == before
        finally:
            asyncio.run(manager.close())

    def test_usda_rollback_stops_if_active_bytes_change_after_backup(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from core.food_apis.update_manager import DatabaseUpdateManager, DatabaseVersion

        manager = DatabaseUpdateManager(cache_dir=tmp_path)
        target = make_common_foods_envelope()
        manager._write_backup_snapshot("usda", "target", target)
        current = make_common_foods_envelope()
        current["items"]["spinach"]["name"] = "Current spinach"
        active = tmp_path / "common_foods.json"
        active.write_text(json.dumps(current), encoding="utf-8")
        established = DatabaseVersion(
            "usda",
            "current",
            "2026-08-11T09:00:00+00:00",
            len(current["items"]),
            manager._calculate_checksum(current["items"]),
            {},
        )
        manager.versions["usda"] = established
        manager._save_versions()
        before = manager.versions_file.read_bytes()
        create_backup = manager._create_backup

        async def change_after_backup(source: str, version: str) -> None:
            await create_backup(source, version)
            active.write_bytes(b"changed by another writer")

        monkeypatch.setattr(manager, "_create_backup", change_after_backup)
        try:
            assert not asyncio.run(manager.rollback_database("usda", "target"))
            assert active.read_bytes() == b"changed by another writer"
            assert manager.versions_file.read_bytes() == before
            assert manager.versions["usda"] is established
            assert not list(tmp_path.glob("usda_backup_rollback_*.json"))
            saved = asyncio.run(manager._load_backup("usda", "current"))
            assert {name: asdict(food) for name, food in saved.items()} == current["items"]
        finally:
            asyncio.run(manager.close())

    def test_usda_rollback_restores_active_cache_snapshot_and_supports_next_update(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from core.food_apis.unified_db import (
            COMMON_FOODS_CACHE_SCHEMA_VERSION,
            COMMON_FOODS_MANIFEST,
            COMMON_FOODS_MANIFEST_VERSION,
        )
        from core.food_apis.update_manager import DatabaseUpdateManager, DatabaseVersion

        manager = DatabaseUpdateManager(cache_dir=tmp_path)
        target_items: dict[str, dict[str, object]] = {}
        for index, standard_name in enumerate(COMMON_FOODS_MANIFEST):
            food = _admissible_common_food_fixture(index)
            protein = float(index + 1)
            food.nutrients_per_100g = {
                "protein_g": protein,
            }
            food.nutrition_inputs = [
                {
                    "source": "usda",
                    "record_id": food.source_id,
                    "version_ref": "2019-04-01",
                    "nutrients": {"protein_g": protein},
                    "raw_payload": {"data_type": "SR Legacy"},
                }
            ]
            food.nutrition_provenance = {"protein_g": "usda"}
            food.nutrition_nutrient_confidence = {"protein_g": 0.7}
            food.nutrition_confidence = 0.7
            target_items[standard_name] = asdict(food)

        target_envelope: dict[str, object] = {
            "schema_version": COMMON_FOODS_CACHE_SCHEMA_VERSION,
            "manifest_version": COMMON_FOODS_MANIFEST_VERSION,
            "items": target_items,
        }
        old_envelope = json.loads(json.dumps(target_envelope))
        old_items = old_envelope["items"]
        assert isinstance(old_items, dict)
        for item in old_items.values():
            assert isinstance(item, dict)
            item["name"] = f"Old {item['name']}"

        active_cache = tmp_path / "common_foods.json"
        manager.unified_db._publish_common_foods_envelope(active_cache, old_envelope)
        old_active_bytes = active_cache.read_bytes()
        manager._write_backup_snapshot("usda", "target-v1", target_envelope)
        manager.versions["usda"] = DatabaseVersion(
            source="usda",
            version="current-v2",
            last_updated="2026-08-11T09:00:00+00:00",
            record_count=len(target_items),
            checksum=manager._calculate_checksum(old_items),
            metadata={},
        )
        update_times = iter(
            [
                datetime(2026, 8, 11, 10, 0, 0, tzinfo=timezone.utc),
                datetime(2026, 8, 11, 10, 0, 1, tzinfo=timezone.utc),
                datetime(2026, 8, 11, 10, 0, 2, tzinfo=timezone.utc),
                datetime(2026, 8, 11, 10, 0, 3, tzinfo=timezone.utc),
            ]
        )
        monkeypatch.setattr("core.food_apis.update_manager.now_utc", lambda: next(update_times))
        provider_acquisition = AsyncMock(return_value=target_envelope)
        monkeypatch.setattr(
            manager.unified_db,
            "_acquire_common_foods_envelope",
            provider_acquisition,
        )

        manager._save_versions()
        rolled_back = asyncio.run(manager.rollback_database("usda", "target-v1"))
        rollback_version = manager.versions["usda"].version
        assert rollback_version.startswith("rollback_20260811_100000_")

        assert rolled_back is True
        assert active_cache.read_bytes() != old_active_bytes
        prior = asyncio.run(manager._load_backup("usda", "current-v2"))
        assert {key: asdict(item) for key, item in prior.items()} == old_items
        assert json.loads(active_cache.read_text(encoding="utf-8")) == target_envelope
        assert manager.versions["usda"].version == rollback_version
        assert tuple(asyncio.run(manager._load_backup("usda", rollback_version))) == tuple(
            COMMON_FOODS_MANIFEST
        )

        update_result = asyncio.run(
            manager.update_database("usda", force=True, refresh_usda_cache=True)
        )

        assert update_result.success is True
        assert update_result.old_version == rollback_version
        assert update_result.new_version == rollback_version
        assert manager.versions["usda"].last_updated == "2026-08-11T10:00:02+00:00"
        provider_acquisition.assert_awaited_once_with()

    def test_usda_rollback_publication_failure_preserves_active_bytes_and_metadata(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from core.food_apis.unified_db import (
            COMMON_FOODS_CACHE_SCHEMA_VERSION,
            COMMON_FOODS_MANIFEST,
            COMMON_FOODS_MANIFEST_VERSION,
            CommonFoodsCacheAdmissionError,
        )
        from core.food_apis.update_manager import DatabaseUpdateManager, DatabaseVersion

        manager = DatabaseUpdateManager(cache_dir=tmp_path)
        items = {
            name: asdict(_admissible_common_food_fixture(index))
            for index, name in enumerate(COMMON_FOODS_MANIFEST)
        }
        envelope: dict[str, object] = {
            "schema_version": COMMON_FOODS_CACHE_SCHEMA_VERSION,
            "manifest_version": COMMON_FOODS_MANIFEST_VERSION,
            "items": items,
        }
        active_cache = tmp_path / "common_foods.json"
        manager.unified_db._publish_common_foods_envelope(active_cache, envelope)
        active_bytes = active_cache.read_bytes()
        manager._write_backup_snapshot("usda", "target-v1", envelope)
        established = DatabaseVersion(
            source="usda",
            version="current-v2",
            last_updated="2026-08-11T09:00:00+00:00",
            record_count=len(items),
            checksum=manager._calculate_checksum(items),
            metadata={},
        )
        manager.versions["usda"] = established
        manager._save_versions()
        publish = MagicMock(
            side_effect=CommonFoodsCacheAdmissionError("forced publication failure")
        )
        monkeypatch.setattr(manager.unified_db, "_publish_common_foods_envelope", publish)

        rolled_back = asyncio.run(manager.rollback_database("usda", "target-v1"))

        assert rolled_back is False
        publish.assert_called_once()
        assert active_cache.read_bytes() == active_bytes
        assert manager.versions["usda"] is established

    def test_usda_rollback_version_failure_compensates_active_and_new_backup(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from core.food_apis.unified_db import (
            COMMON_FOODS_CACHE_SCHEMA_VERSION,
            COMMON_FOODS_MANIFEST,
            COMMON_FOODS_MANIFEST_VERSION,
            CommonFoodsCacheAdmissionError,
        )
        from core.food_apis.update_manager import DatabaseUpdateManager, DatabaseVersion

        manager = DatabaseUpdateManager(cache_dir=tmp_path)
        target_items = {
            name: asdict(_admissible_common_food_fixture(index))
            for index, name in enumerate(COMMON_FOODS_MANIFEST)
        }
        target_envelope: dict[str, object] = {
            "schema_version": COMMON_FOODS_CACHE_SCHEMA_VERSION,
            "manifest_version": COMMON_FOODS_MANIFEST_VERSION,
            "items": target_items,
        }
        established_envelope = json.loads(json.dumps(target_envelope))
        established_items = established_envelope["items"]
        assert isinstance(established_items, dict)
        established_first = established_items[next(iter(COMMON_FOODS_MANIFEST))]
        assert isinstance(established_first, dict)
        established_first["name"] = "Established active bytes"
        active_cache = tmp_path / "common_foods.json"
        active_cache.write_text(
            json.dumps(established_envelope, separators=(",", ":")),
            encoding="utf-8",
        )
        active_bytes = active_cache.read_bytes()
        manager._write_backup_snapshot("usda", "target-v1", target_envelope)
        established = DatabaseVersion(
            source="usda",
            version="current-v2",
            last_updated="2026-08-11T09:00:00+00:00",
            record_count=len(target_items),
            checksum=manager._calculate_checksum(established_items),
            metadata={},
        )
        manager.versions["usda"] = established
        manager._save_versions()
        monkeypatch.setattr(
            "core.food_apis.update_manager.now_utc",
            lambda: datetime(2026, 8, 11, 13, 0, 0, tzinfo=timezone.utc),
        )
        save = MagicMock(
            side_effect=CommonFoodsCacheAdmissionError("forced version publication failure")
        )
        monkeypatch.setattr(manager, "_save_versions", save)

        rolled_back = asyncio.run(manager.rollback_database("usda", "target-v1"))

        assert rolled_back is False
        save.assert_called_once()
        assert manager.versions["usda"] is established
        assert active_cache.read_bytes() == active_bytes
        assert not list(tmp_path.glob("usda_backup_rollback_*.json"))

    def test_load_backup(self) -> None:
        """Test _load_backup method."""
        from core.food_apis.unified_db import UnifiedFoodItem
        from core.food_apis.update_manager import DatabaseUpdateManager

        with tempfile.TemporaryDirectory() as temp_dir:
            manager = DatabaseUpdateManager(cache_dir=temp_dir)

            backup_data = make_common_foods_envelope()

            backup_file = manager.cache_dir / "usda_backup_1.0.json"
            with open(backup_file, "w") as f:
                json.dump(backup_data, f)

            # Should load the backup successfully
            foods = asyncio.run(manager._load_backup("usda", "1.0"))
            assert isinstance(foods, dict)
            assert set(foods) == set(backup_data["items"])
            assert isinstance(foods["chicken_breast"], UnifiedFoodItem)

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

    def test_cleanup_old_backups_ignores_invalid_candidate_and_continues(
        self,
        tmp_path: Path,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        from core.food_apis.update_manager import DatabaseUpdateManager

        cache_dir = tmp_path / "cache"
        manager = DatabaseUpdateManager(cache_dir=cache_dir, max_rollback_versions=2)
        valid_backups = [cache_dir / f"usda_backup_{index}.json" for index in range(4)]
        for index, backup_file in enumerate(valid_backups, start=1):
            backup_file.write_text("{}", encoding="utf-8")
            os.utime(backup_file, (index, index))

        outside_file = tmp_path / "outside-backup.json"
        outside_bytes = b"outside-backup-must-remain-unchanged"
        outside_file.write_bytes(outside_bytes)
        stray_symlink = cache_dir / "usda_backup_stray.json"
        stray_symlink.symlink_to(outside_file)
        invalid_backup = cache_dir / "usda_backup_.json"
        invalid_backup.write_text("invalid-name-must-be-ignored", encoding="utf-8")
        caplog.set_level(logging.WARNING, logger="core.food_apis.update_manager")

        asyncio.run(manager._cleanup_old_backups("usda"))

        assert [backup.exists() for backup in valid_backups] == [False, False, True, True]
        assert stray_symlink.is_symlink()
        assert invalid_backup.read_text(encoding="utf-8") == "invalid-name-must-be-ignored"
        assert outside_file.read_bytes() == outside_bytes
        cleanup_warnings = [
            record.getMessage()
            for record in caplog.records
            if record.name == "core.food_apis.update_manager"
        ]
        assert cleanup_warnings == 2 * [
            "Ignoring invalid backup candidate during cleanup; "
            "source=usda; category=CommonFoodsCacheAdmissionError"
        ]
        assert "stray" not in caplog.text
        assert str(outside_file) not in caplog.text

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

    def test_add_update_callback(self) -> None:
        """Test add_update_callback method."""
        from core.food_apis.update_manager import DatabaseUpdateManager

        manager = DatabaseUpdateManager()

        def test_callback(result: object) -> None:
            pass

        # Should add the callback
        manager.add_update_callback(test_callback)
        assert len(manager.update_callbacks) == 1
        assert manager.update_callbacks[0] is test_callback

    def test_get_database_status(self) -> None:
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
                record_count=23,
                checksum=manager._calculate_checksum({"status": "sample"}),
                metadata={"test": "data"},
            )
            manager.versions["usda"] = version

            status = manager.get_database_status()

            assert "usda" in status
            db_status = status["usda"]
            assert db_status["version"] == "1.0"
            assert db_status["record_count"] == 23
            assert db_status["checksum"] == version.checksum[:8] + "..."
            assert db_status["metadata"]["test"] == "data"

    def test_close(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Test close method."""
        from core.food_apis.update_manager import DatabaseUpdateManager

        with tempfile.TemporaryDirectory() as temp_dir:
            manager = DatabaseUpdateManager(cache_dir=temp_dir)

            # Mock clients to track close calls
            close_usda = AsyncMock()
            close_unified = AsyncMock()
            monkeypatch.setattr(manager.usda_client, "close", close_usda)
            monkeypatch.setattr(manager.unified_db, "close", close_unified)

            # Should close both clients
            asyncio.run(manager.close())
            close_usda.assert_awaited_once()
            close_unified.assert_awaited_once()

    def test_run_scheduled_update(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Test run_scheduled_update convenience function."""
        from core.food_apis.update_manager import DatabaseUpdateManager, run_scheduled_update

        with tempfile.TemporaryDirectory() as temp_dir:
            manager = DatabaseUpdateManager(cache_dir=temp_dir)

            # Mock check_for_updates to return available updates
            due = AsyncMock(return_value={"usda": True})
            monkeypatch.setattr(manager, "check_for_updates", due)

            # Mock update_database to return a result
            mock_result = MagicMock()
            mock_result.success = True
            refresh = AsyncMock(return_value=mock_result)
            monkeypatch.setattr(manager, "update_database", refresh)

            # Should run updates for available sources
            results = asyncio.run(run_scheduled_update(manager))

            assert "usda" in results
            assert results["usda"].success is True
            due.assert_awaited_once_with()
            refresh.assert_awaited_once_with("usda", force=True, refresh_usda_cache=True)

    def test_standalone_scheduler_reloads_versions_before_due_check(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from core.food_apis.scheduler_runtime import VersionStateRefreshError
        from core.food_apis.update_manager import DatabaseUpdateManager, run_scheduled_update

        manager = DatabaseUpdateManager(cache_dir=tmp_path)
        manager.versions_file.write_text("{invalid", encoding="utf-8")
        due = AsyncMock(return_value={"openfoodfacts": True, "usda": False})
        update = AsyncMock()
        monkeypatch.setattr(manager, "check_for_updates", due)
        monkeypatch.setattr(manager, "update_database", update)
        try:
            with pytest.raises(VersionStateRefreshError):
                asyncio.run(run_scheduled_update(manager))
            due.assert_not_awaited()
            update.assert_not_awaited()
            manager.versions_file.write_text("{}", encoding="utf-8")
            results = asyncio.run(run_scheduled_update(manager))
            assert set(results) == {"openfoodfacts"}
            due.assert_awaited_once()
            update.assert_awaited_once_with("openfoodfacts", force=True)
        finally:
            asyncio.run(manager.close())

    def test_manual_force_does_not_authorize_an_external_usda_sweep(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from core.food_apis.unified_db import (
            COMMON_FOODS_CACHE_SCHEMA_VERSION,
            COMMON_FOODS_MANIFEST,
            COMMON_FOODS_MANIFEST_VERSION,
        )
        from core.food_apis.update_manager import DatabaseUpdateManager

        manager = DatabaseUpdateManager(cache_dir=tmp_path)
        envelope = {
            "schema_version": COMMON_FOODS_CACHE_SCHEMA_VERSION,
            "manifest_version": COMMON_FOODS_MANIFEST_VERSION,
            "items": {
                name: asdict(_admissible_common_food_fixture(index))
                for index, name in enumerate(COMMON_FOODS_MANIFEST)
            },
        }
        (tmp_path / "common_foods.json").write_text(json.dumps(envelope), encoding="utf-8")
        acquisition = AsyncMock(side_effect=AssertionError("unexpected provider request"))
        monkeypatch.setattr(manager.unified_db, "_acquire_common_foods_envelope", acquisition)

        result = asyncio.run(manager.update_database("usda", force=True))

        acquisition.assert_not_awaited()
        assert result.success
        assert result.new_version is None
        assert "usda" not in manager.versions
        assert not manager.versions_file.exists()

    @pytest.mark.parametrize(
        "payload", [None, "{", "{}", '{"schema_version":"common-foods-cache.v1"}']
    )
    def test_manual_force_cannot_fill_missing_or_incompatible_cache(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, payload: str | None
    ) -> None:
        from core.food_apis.update_manager import DatabaseUpdateManager

        manager = DatabaseUpdateManager(cache_dir=tmp_path)
        cache = tmp_path / "common_foods.json"
        if payload is not None:
            cache.write_text(payload, encoding="utf-8")
        acquire = AsyncMock(side_effect=AssertionError("unexpected cold acquisition"))
        monkeypatch.setattr(manager.unified_db, "get_common_foods_database", acquire)
        try:
            result = asyncio.run(manager.update_database("usda", force=True))
            assert not result.success
            assert result.errors == ["common_food_cache_admission_failed"]
            acquire.assert_not_awaited()
            assert not manager.versions_file.exists()
            if payload is None:
                assert not cache.exists()
            else:
                assert cache.read_text(encoding="utf-8") == payload
        finally:
            asyncio.run(manager.close())

    @pytest.mark.parametrize("shape", ["flat", "v1", "invalid_v2"])
    @pytest.mark.parametrize("has_metadata", [False, True])
    def test_scheduled_refresh_preserves_incompatible_cache_for_explicit_recovery(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, shape: str, has_metadata: bool
    ) -> None:
        from core.food_apis.update_manager import DatabaseUpdateManager, DatabaseVersion

        manager = DatabaseUpdateManager(cache_dir=tmp_path)
        snapshot = make_common_foods_envelope()
        if shape == "flat":
            snapshot = snapshot["items"]
        elif shape == "v1":
            snapshot["schema_version"] = "common-foods-cache.v1"
            snapshot["manifest_version"] = "common-foods-manifest.v1"
        else:
            snapshot["items"].pop("spinach")
        active = tmp_path / "common_foods.json"
        active.write_text(json.dumps(snapshot), encoding="utf-8")
        before = active.read_bytes()
        if has_metadata:
            manager.versions["usda"] = DatabaseVersion(
                "usda", "legacy", "2026-01-01T00:00:00+00:00", 20, "old", {}
            )
        manager._save_versions()
        original_versions = manager.versions_file.read_bytes()
        acquire = AsyncMock(side_effect=AssertionError("unexpected replacement"))
        monkeypatch.setattr(manager.unified_db, "_acquire_common_foods_envelope", acquire)
        try:
            result = asyncio.run(manager.update_database("usda", refresh_usda_cache=True))
            assert not result.success
            assert result.errors == ["common_food_cache_admission_failed"]
            assert active.read_bytes() == before
            assert manager.versions_file.read_bytes() == original_versions
            assert not list(tmp_path.glob("usda_backup_*.json"))
            acquire.assert_not_awaited()
        finally:
            asyncio.run(manager.close())

    def test_usda_updates_in_same_second_get_distinct_restorable_versions(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from core.food_apis.update_manager import DatabaseUpdateManager

        manager = DatabaseUpdateManager(cache_dir=tmp_path)
        now = datetime(2026, 12, 27, 13, 0, tzinfo=timezone.utc)
        monkeypatch.setattr("core.food_apis.update_manager.now_utc", lambda: now)
        first = make_common_foods_envelope()
        second = make_common_foods_envelope()
        spinach = second["items"]["spinach"]
        spinach["nutrients_per_100g"]["protein_g"] = 2.0
        spinach["nutrition_inputs"][0]["nutrients"]["protein_g"] = 2.0
        acquisition = AsyncMock(side_effect=[first, second])
        monkeypatch.setattr(manager.unified_db, "_acquire_common_foods_envelope", acquisition)
        try:
            previous = asyncio.run(manager.update_database("usda", refresh_usda_cache=True))
            current = asyncio.run(manager.update_database("usda", refresh_usda_cache=True))
            assert previous.success and current.success
            assert previous.new_version and current.new_version
            assert previous.new_version == current.old_version != current.new_version
            assert previous.new_version.startswith("20261227_130000_")
            assert current.new_version.startswith("20261227_130000_")
            backup = asyncio.run(manager._load_backup("usda", previous.new_version))
            assert backup["spinach"].nutrients_per_100g["protein_g"] == 1.0
            assert manager.versions["usda"].checksum == manager._calculate_checksum(second["items"])
            assert acquisition.await_count == 2
        finally:
            asyncio.run(manager.close())

    def test_unchanged_refresh_save_failure_restores_prior_snapshot_and_timestamp(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from core.food_apis.unified_db import CommonFoodsCacheAdmissionError
        from core.food_apis.update_manager import DatabaseUpdateManager, DatabaseVersion

        manager = DatabaseUpdateManager(cache_dir=tmp_path)
        snapshot = make_common_foods_envelope()
        active = tmp_path / "common_foods.json"
        active.write_text(json.dumps(snapshot, separators=(",", ":")), encoding="utf-8")
        before = active.read_bytes()
        established = DatabaseVersion(
            "usda",
            "established",
            "2026-01-01T00:00:00+00:00",
            len(snapshot["items"]),
            manager._calculate_checksum(snapshot["items"]),
            {},
        )
        manager.versions["usda"] = established
        manager._save_versions()
        before_versions = manager.versions_file.read_bytes()
        acquire = AsyncMock(return_value=snapshot)
        monkeypatch.setattr(manager.unified_db, "_acquire_common_foods_envelope", acquire)
        save = MagicMock(side_effect=CommonFoodsCacheAdmissionError("write failed"))
        monkeypatch.setattr(manager, "_save_versions", save)
        try:
            result = asyncio.run(manager.update_database("usda", refresh_usda_cache=True))
            assert not result.success
            acquire.assert_awaited_once_with()
            save.assert_called_once()
            assert manager.versions["usda"] is established
            assert manager.versions_file.read_bytes() == before_versions
            assert active.read_bytes() == before
        finally:
            asyncio.run(manager.close())

    def test_scheduled_usda_update_forces_acquisition_past_prewarmed_cache(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from core.food_apis.unified_db import (
            COMMON_FOODS_CACHE_SCHEMA_VERSION,
            COMMON_FOODS_MANIFEST,
            COMMON_FOODS_MANIFEST_VERSION,
        )
        from core.food_apis.update_manager import DatabaseUpdateManager, run_scheduled_update

        manager = DatabaseUpdateManager(cache_dir=tmp_path)
        envelope = {
            "schema_version": COMMON_FOODS_CACHE_SCHEMA_VERSION,
            "manifest_version": COMMON_FOODS_MANIFEST_VERSION,
            "items": {
                name: asdict(_admissible_common_food_fixture(index))
                for index, name in enumerate(COMMON_FOODS_MANIFEST)
            },
        }
        (tmp_path / "common_foods.json").write_text(json.dumps(envelope), encoding="utf-8")
        acquisition = AsyncMock(return_value=envelope)
        monkeypatch.setattr(manager.unified_db, "_acquire_common_foods_envelope", acquisition)
        check_for_updates = AsyncMock(return_value={"usda": True})
        monkeypatch.setattr(manager, "check_for_updates", check_for_updates)

        results = asyncio.run(run_scheduled_update(manager))

        acquisition.assert_awaited_once_with()
        assert results["usda"].success is True
        assert manager.versions["usda"].metadata["update_type"] == "forced"

    @pytest.mark.parametrize("legacy_shape", ["missing", "extra", "wrong_member"])
    def test_legacy_usda_backup_requires_exact_manifest_before_replacement(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        legacy_shape: str,
    ) -> None:
        from core.food_apis.unified_db import (
            COMMON_FOODS_MANIFEST,
            CommonFoodsCacheAdmissionError,
        )
        from core.food_apis.update_manager import DatabaseUpdateManager

        manager = DatabaseUpdateManager(cache_dir=tmp_path)
        established_items = {
            name: asdict(_admissible_common_food_fixture(index))
            for index, name in enumerate(COMMON_FOODS_MANIFEST)
        }
        if legacy_shape == "missing":
            established_items.pop(next(iter(COMMON_FOODS_MANIFEST)))
        elif legacy_shape == "extra":
            established_items["extra"] = asdict(_admissible_common_food_fixture(90))
        else:
            established_items["wrong_member"] = established_items.pop(
                next(iter(COMMON_FOODS_MANIFEST))
            )
        cache_file = tmp_path / "common_foods.json"
        cache_file.write_text(json.dumps(established_items), encoding="utf-8")
        provider_acquisition = AsyncMock()
        monkeypatch.setattr(
            manager.unified_db,
            "_acquire_common_foods_envelope",
            provider_acquisition,
        )
        backup_file = tmp_path / "usda_backup_established.json"
        established_backup_bytes = b"established-usda-backup"
        backup_file.write_bytes(established_backup_bytes)

        with pytest.raises(
            CommonFoodsCacheAdmissionError,
            match="Established source snapshot cannot be backed up",
        ):
            asyncio.run(manager._create_backup("usda", "established"))

        provider_acquisition.assert_not_awaited()
        assert backup_file.read_bytes() == established_backup_bytes

    def test_legacy_usda_backup_requires_exact_envelope_identity_parity(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from core.food_apis.unified_db import (
            COMMON_FOODS_MANIFEST,
            CommonFoodsCacheAdmissionError,
        )
        from core.food_apis.update_manager import DatabaseUpdateManager, DatabaseVersion

        manager = DatabaseUpdateManager(cache_dir=tmp_path)
        established_items = {
            name: asdict(_admissible_common_food_fixture(index))
            for index, name in enumerate(COMMON_FOODS_MANIFEST)
        }
        first_name, second_name = tuple(COMMON_FOODS_MANIFEST)[:2]
        shared_source_id = established_items[first_name]["source_id"]
        for name, evidence_source, evidence_confidence in (
            (first_name, "usda", 0.7),
            (second_name, "producer", 0.9),
        ):
            item = established_items[name]
            item["source"] = "Shared display source"
            item["source_id"] = shared_source_id
            nutrition_input = item["nutrition_inputs"][0]
            nutrition_input["source"] = evidence_source
            nutrition_input["record_id"] = shared_source_id
            item["nutrition_provenance"] = {
                nutrient: evidence_source for nutrient in item["nutrition_provenance"]
            }
            item["nutrition_nutrient_confidence"] = {
                nutrient: evidence_confidence for nutrient in item["nutrition_nutrient_confidence"]
            }
            item["nutrition_confidence"] = evidence_confidence

        with pytest.raises(
            CommonFoodsCacheAdmissionError,
            match="source identity is not bound to evidence",
        ):
            manager._reconstruct_backup_snapshot(established_items, source="usda")

        cache_file = tmp_path / "common_foods.json"
        cache_file.write_text(json.dumps(established_items), encoding="utf-8")
        provider_acquisition = AsyncMock()
        monkeypatch.setattr(
            manager.unified_db,
            "_acquire_common_foods_envelope",
            provider_acquisition,
        )
        established_version = DatabaseVersion(
            source="usda",
            version="established",
            last_updated="2026-08-11T00:00:00+00:00",
            record_count=len(COMMON_FOODS_MANIFEST),
            checksum="established-checksum",
            metadata={"state": "established"},
        )
        manager.versions["usda"] = established_version
        manager._save_versions()
        versions_before = dict(manager.versions)
        versions_bytes_before = manager.versions_file.read_bytes()
        backup_file = tmp_path / "usda_backup_established.json"
        established_backup_bytes = b"established-usda-backup"
        backup_file.write_bytes(established_backup_bytes)

        with pytest.raises(
            CommonFoodsCacheAdmissionError,
            match="Established source snapshot cannot be backed up",
        ):
            asyncio.run(manager._create_backup("usda", "established"))

        provider_acquisition.assert_not_awaited()
        assert backup_file.read_bytes() == established_backup_bytes
        assert manager.versions == versions_before
        assert manager.versions_file.read_bytes() == versions_bytes_before

    @pytest.mark.parametrize(
        ("violation", "expected_error"),
        [
            ("blank_name", "invalid identity"),
            ("blank_source", "invalid identity"),
            ("blank_source_id", "invalid identity"),
            ("blank_input_source", "invalid evidence identity"),
            ("duplicate_within_item", "duplicate nutrition evidence"),
            ("duplicate_across_items", "reuses nutrition evidence across items"),
            ("unbound_source_id", "source identity is not bound to evidence"),
            ("wrong_provider", "source identity is not bound to evidence"),
        ],
    )
    def test_backup_evidence_identity_is_nonblank_unique_and_bound(
        self,
        tmp_path: Path,
        violation: str,
        expected_error: str,
    ) -> None:
        from core.food_apis.unified_db import CommonFoodsCacheAdmissionError
        from core.food_apis.update_manager import DatabaseUpdateManager

        manager = DatabaseUpdateManager(cache_dir=tmp_path)
        first = asdict(_admissible_common_food_fixture(103))
        second = asdict(_admissible_common_food_fixture(104))
        snapshot = {"first": first, "second": second}
        first_input = first["nutrition_inputs"][0]
        second_input = second["nutrition_inputs"][0]

        if violation.startswith("blank_"):
            carrier = violation.removeprefix("blank_")
            if carrier == "input_source":
                first_input["source"] = "   "
            else:
                first[carrier] = "   "
        elif violation == "duplicate_within_item":
            duplicate = dict(first_input)
            duplicate["source"] = f" {str(first_input['source']).upper()} "
            duplicate["record_id"] = f" {first_input['record_id']} "
            first["nutrition_inputs"].append(duplicate)
        elif violation == "duplicate_across_items":
            second["source"] = "Independent display source"
            second["source_id"] = first["source_id"]
            second_input["source"] = f" {str(first_input['source']).upper()} "
            second_input["record_id"] = f" {first_input['record_id']} "
        elif violation == "unbound_source_id":
            first["source_id"] = "unbound-source-record"
        else:
            first_input["source"] = "off"

        with pytest.raises(CommonFoodsCacheAdmissionError, match=expected_error):
            manager._reconstruct_backup_snapshot(snapshot, source="usda")

    def test_backup_display_source_must_map_to_exact_evidence_provider(
        self, tmp_path: Path
    ) -> None:
        from core.food_apis.unified_db import CommonFoodsCacheAdmissionError
        from core.food_apis.update_manager import DatabaseUpdateManager

        manager = DatabaseUpdateManager(cache_dir=tmp_path)
        candidate = asdict(_admissible_common_food_fixture(105))
        candidate["source"] = "Merged provider display label"

        with pytest.raises(
            CommonFoodsCacheAdmissionError,
            match="source identity is not bound to evidence",
        ):
            manager._reconstruct_backup_snapshot({"candidate": candidate}, source="usda")

    @pytest.mark.parametrize(
        ("blank_carrier", "expected_error"),
        [
            ("top_level_nutrient_key", "Backup snapshot contains invalid nutrition"),
            (
                "input_nutrient_key",
                "Backup snapshot contains invalid nutrition evidence",
            ),
            ("raw_payload_key", "Backup snapshot contains invalid nutrition evidence"),
            (
                "provenance_key",
                "Backup snapshot contains invalid provenance evidence",
            ),
            (
                "provenance_value",
                "Backup snapshot contains invalid provenance evidence",
            ),
        ],
    )
    def test_generic_backup_rejects_whitespace_only_nutrition_mapping_strings(
        self,
        tmp_path: Path,
        blank_carrier: str,
        expected_error: str,
    ) -> None:
        from core.food_apis.unified_db import CommonFoodsCacheAdmissionError
        from core.food_apis.update_manager import DatabaseUpdateManager

        manager = DatabaseUpdateManager(cache_dir=tmp_path)
        candidate = asdict(_admissible_common_food_fixture(102))
        nutrient = "nutrient_0"
        nutrition_input = candidate["nutrition_inputs"][0]

        if blank_carrier == "top_level_nutrient_key":
            candidate["nutrients_per_100g"]["   "] = 1.0
        elif blank_carrier == "input_nutrient_key":
            nutrition_input["nutrients"]["   "] = 1.0
        elif blank_carrier == "raw_payload_key":
            nutrition_input["raw_payload"]["   "] = "evidence"
        elif blank_carrier == "provenance_key":
            candidate["nutrition_provenance"]["   "] = "usda"
            candidate["nutrition_nutrient_confidence"]["   "] = 0.7
        else:
            candidate["nutrition_provenance"][nutrient] = "   "

        with pytest.raises(CommonFoodsCacheAdmissionError) as error:
            manager._reconstruct_backup_snapshot({"invalid": candidate}, source="usda")

        assert str(error.value) == expected_error


def test_multiple_owners_cannot_interleave_snapshot_and_version(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from core.food_apis.update_manager import DatabaseUpdateManager
    from core.food_apis.unified_db import CommonFoodsCacheAdmissionError

    first = DatabaseUpdateManager(tmp_path)
    stale = DatabaseUpdateManager(tmp_path)
    started, release = asyncio.Event(), asyncio.Event()
    snapshot: dict[str, object] = make_common_foods_envelope()

    async def fetch() -> dict[str, object]:
        started.set()
        await release.wait()
        return snapshot

    monkeypatch.setattr(first.unified_db, "_acquire_common_foods_envelope", fetch)
    forbidden = AsyncMock(side_effect=AssertionError("unexpected provider call"))
    monkeypatch.setattr(stale.unified_db, "_acquire_common_foods_envelope", forbidden)

    async def scenario() -> None:
        owner = asyncio.create_task(first.update_database("usda", refresh_usda_cache=True))
        await asyncio.wait_for(started.wait(), 2)
        try:
            assert not (await stale.update_database("usda", refresh_usda_cache=True)).success
            assert not await stale.rollback_database("usda", "other")
            waiter = asyncio.create_task(
                stale.unified_db.get_common_foods_database(force_refresh=True)
            )
            await asyncio.sleep(0)
            assert not waiter.done()
        finally:
            release.set()
        assert (await owner).success
        with pytest.raises(CommonFoodsCacheAdmissionError, match="managed refresh"):
            await waiter
        assert not (await stale.update_database("usda", refresh_usda_cache=True)).success
        forbidden.assert_not_awaited()
        assert first._load_versions() == first.versions
        active = json.loads((tmp_path / "common_foods.json").read_bytes())
        assert first.versions["usda"].checksum == first._calculate_checksum(active["items"])
        await first.close()
        await stale.close()

    asyncio.run(scenario())


@pytest.mark.parametrize("stage", ["cancel", "error", "after-commit", "cleanup-error"])
@pytest.mark.parametrize("source", ["usda", "openfoodfacts"])
def test_failure_boundary_preserves_exact_committed_generation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, source: str, stage: str
) -> None:
    from core.food_apis.update_manager import DatabaseUpdateManager

    manager = DatabaseUpdateManager(tmp_path)
    monkeypatch.setattr(
        manager.unified_db,
        "_acquire_common_foods_envelope",
        AsyncMock(return_value=make_common_foods_envelope()),
    )
    monkeypatch.setattr("core.food_apis.update_manager.OFF_AVAILABLE", True)
    manager.off_client = AsyncMock()
    manager.off_client.search_products.return_value = [_admissible_off_food_fixture("one")]
    monkeypatch.setattr("core.food_apis.update_manager.asyncio.sleep", AsyncMock())
    committed = stage in ("after-commit", "cleanup-error")
    cancelled = stage in ("cancel", "after-commit")
    fault = asyncio.CancelledError() if cancelled else RuntimeError("not for diagnostics")
    if committed:
        monkeypatch.setattr(manager, "_cleanup_old_backups", AsyncMock(side_effect=fault))
    else:
        monkeypatch.setattr(manager, "_save_versions", MagicMock(side_effect=fault))

    async def scenario() -> None:
        operation = manager.update_database(source, refresh_usda_cache=source == "usda")
        try:
            if cancelled:
                with pytest.raises(asyncio.CancelledError):
                    await operation
            else:
                assert (await operation).success is committed
            assert manager._load_versions() == manager.versions
            assert (source in manager.versions) is committed
            assert manager.versions_file.exists() is committed
            assert (tmp_path / "common_foods.json").exists() is (committed and source == "usda")
            assert bool(list(tmp_path.glob("openfoodfacts_backup_*.json"))) is (
                committed and source == "openfoodfacts"
            )
        finally:
            await manager.close()

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "fault", ["symlink", "fifo", "directory", "duplicate", "legacy", "bool", "malformed"]
)
def test_unsafe_metadata_rejected_before_provider_or_backup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fault: str
) -> None:
    from core.food_apis.update_manager import DatabaseUpdateManager

    manager = DatabaseUpdateManager(tmp_path)
    path = manager.versions_file
    if fault == "symlink":
        path.symlink_to(tmp_path / "absent")
    elif fault == "fifo":
        os.mkfifo(path)
    elif fault == "directory":
        path.mkdir()
    elif fault == "duplicate":
        path.write_bytes(b'{"usda":{},"usda":{}}')
    elif fault == "malformed":
        path.write_bytes(b"[]")
    else:
        path.write_text(
            json.dumps(
                {
                    "usda": {
                        "source": "usda",
                        "version": "v0",
                        "checksum": "f" * 64,
                        "last_updated": "2026-02-01T00:00:00Z",
                        "metadata": {},
                        "record_count": 20 if fault == "legacy" else True,
                    }
                }
            ),
            encoding="utf-8",
        )
    assert manager._load_versions() == {}
    forbidden = AsyncMock(side_effect=AssertionError("unexpected acquisition"))
    monkeypatch.setattr(manager.unified_db, "_acquire_common_foods_envelope", forbidden)
    try:
        assert not asyncio.run(manager.update_database("usda", refresh_usda_cache=True)).success
        forbidden.assert_not_awaited()
        assert manager.versions == {}
        assert list(tmp_path.iterdir()) == [path]
    finally:
        asyncio.run(manager.close())


@pytest.mark.parametrize("retention", [-1, True, 1.0])
def test_retention_cannot_be_negative_or_coerced(tmp_path: Path, retention: int) -> None:
    from core.food_apis.update_manager import DatabaseUpdateManager

    with pytest.raises(ValueError, match="retention"):
        DatabaseUpdateManager(tmp_path, max_rollback_versions=retention)


@pytest.mark.parametrize("defect", ["key", "item", "category", "tags", "inputs", "replay"])
def test_no_off_snapshot_for_malformed_or_unreplayable_row(tmp_path: Path, defect: str) -> None:
    from core.food_apis.update_manager import DatabaseUpdateManager
    from core.food_apis.unified_db import CommonFoodsCacheAdmissionError

    manager = DatabaseUpdateManager(tmp_path)
    row = asdict(_off_backup_item(7))
    if defect == "category":
        row["category"] = 0
    elif defect == "tags":
        row["tags"] = [None]
    elif defect == "inputs":
        row["nutrition_inputs"] = []
    elif defect == "replay":
        row["nutrients_per_100g"]["protein_g"] += 1
    snapshot = {" " if defect == "key" else "item": None if defect == "item" else row}
    try:
        with pytest.raises(CommonFoodsCacheAdmissionError):
            manager._write_backup_snapshot("openfoodfacts", "v1", snapshot)
        assert not list(tmp_path.iterdir())
    finally:
        asyncio.run(manager.close())


@pytest.mark.parametrize("kind", ["missing", "changed", "api", "identity", "restore"])
def test_off_rejects_unverified_publication_and_never_advances_version(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, kind: str
) -> None:
    from core.food_apis import update_manager
    from core.food_apis.update_manager import DatabaseUpdateManager

    manager = DatabaseUpdateManager(tmp_path)
    monkeypatch.setattr(update_manager, "OFF_AVAILABLE", True)
    monkeypatch.setattr(update_manager.asyncio, "sleep", AsyncMock())
    manager.off_client = AsyncMock()
    first = _admissible_off_food_fixture("conflict")
    lookup = AsyncMock(return_value=[first])
    manager.off_client.search_products = lookup
    if kind == "identity":
        second = _admissible_off_food_fixture("conflict")
        second.last_modified_t = 500
        second.nutrition_inputs[0]["version_ref"] = "500"
        lookup.side_effect = [[first], [second]] + [[first]] * 5
    elif kind == "api":
        lookup.side_effect = OSError("private-provider-body")
    else:
        reloaded = {} if kind == "missing" else {"changed": _off_backup_item(7)}
        monkeypatch.setattr(manager, "_load_backup", AsyncMock(return_value=reloaded))
    if kind == "restore":
        monkeypatch.setattr(
            update_manager,
            "_restore_exact_file_state",
            MagicMock(side_effect=OSError("private-restore")),
        )
    try:
        result = asyncio.run(manager.update_database("openfoodfacts"))
        assert not result.success
        assert manager.versions == {} and not manager.versions_file.exists()
        assert "private-" not in caplog.text
        if kind == "restore":
            assert "Publication compensation failed" in caplog.text
        else:
            assert not list(tmp_path.iterdir())
    finally:
        asyncio.run(manager.close())


def test_stale_off_metadata_blocks_refresh_and_rollback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from core.food_apis import update_manager
    from core.food_apis.update_manager import DatabaseUpdateManager, DatabaseVersion

    manager = DatabaseUpdateManager(tmp_path)
    monkeypatch.setattr(update_manager, "OFF_AVAILABLE", True)
    manager.off_client = AsyncMock()
    source = "openfoodfacts"
    manager._write_backup_snapshot(source, "v1", {"entry": _off_backup_item(1)})
    manager._write_backup_snapshot(source, "v2", {"entry": _off_backup_item(2)})
    manager.versions[source] = DatabaseVersion(
        source, "v2", "2026-01-01T00:00:00+00:00", 1, "0" * 64, {}
    )
    manager._save_versions()
    before = {p.name: p.read_bytes() for p in tmp_path.iterdir()}
    try:
        assert not asyncio.run(manager.update_database(source)).success
        manager.off_client.search_products.assert_not_awaited()
        assert not asyncio.run(manager.rollback_database(source, "v1"))
        assert not asyncio.run(manager.rollback_database("unknown", "v1"))
        assert not asyncio.run(manager.rollback_database(source, "missing"))
        assert before == {p.name: p.read_bytes() for p in tmp_path.iterdir()}
    finally:
        asyncio.run(manager.close())


@pytest.mark.parametrize("fail_at", ["active", "backup", "cancel"])
def test_rollback_attempts_both_restorations_after_metadata_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fail_at: str
) -> None:
    from core.food_apis import update_manager
    from core.food_apis.update_manager import DatabaseUpdateManager, DatabaseVersion

    manager = DatabaseUpdateManager(tmp_path)
    current = make_common_foods_envelope()
    active = tmp_path / "common_foods.json"
    active.write_text(json.dumps(current), encoding="utf-8")
    target = make_common_foods_envelope()
    target["items"]["spinach"]["name"] = "Different spinach"
    manager._write_backup_snapshot("usda", "v1", target)
    manager.versions["usda"] = DatabaseVersion(
        "usda",
        "v2",
        "2026-01-01T00:00:00+00:00",
        23,
        manager._calculate_checksum(current["items"]),
        {},
    )
    manager._save_versions()
    before = manager.versions_file.read_bytes()
    restore = update_manager._restore_exact_file_state
    calls: list[Path] = []

    def intercept(path: Path, existed: bool, content: bytes) -> None:
        calls.append(path)
        if (existed and fail_at == "active") or (not existed and fail_at == "backup"):
            raise OSError("restore failed")
        restore(path, existed, content)

    monkeypatch.setattr(update_manager, "_restore_exact_file_state", intercept)
    fault = asyncio.CancelledError() if fail_at == "cancel" else OSError("metadata")
    monkeypatch.setattr(manager, "_save_versions", MagicMock(side_effect=fault))
    try:
        if fail_at == "cancel":
            with pytest.raises(asyncio.CancelledError):
                asyncio.run(manager.rollback_database("usda", "v1"))
        else:
            assert not asyncio.run(manager.rollback_database("usda", "v1"))
        assert (
            len(calls) == 2
            and calls[0] == active
            and calls[1].name.startswith("usda_backup_rollback_")
        )
        assert manager.versions["usda"].version == "v2"
        assert manager.versions_file.read_bytes() == before
        if fail_at != "active":
            assert json.loads(active.read_bytes()) == current
        if fail_at != "backup":
            assert not calls[1].exists()
    finally:
        asyncio.run(manager.close())


@pytest.mark.parametrize("kind", ["versions", "backup", "usda"])
def test_reject_valid_but_substituted_staged_snapshot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    from core.food_apis import update_manager, unified_db
    from core.food_apis.unified_db import CommonFoodsCacheAdmissionError

    manager = update_manager.DatabaseUpdateManager(tmp_path)
    try:
        with pytest.raises(CommonFoodsCacheAdmissionError):
            if kind == "versions":
                monkeypatch.setattr(update_manager, "_read_snapshot", lambda path: {"other": {}})
                manager._save_versions()
            elif kind == "backup":
                monkeypatch.setattr(
                    update_manager, "_read_snapshot", lambda path: {"other": _off_backup_item(2)}
                )
                manager._write_backup_snapshot(
                    "openfoodfacts", "v1", {"entry": _off_backup_item(1)}
                )
            else:
                changed = make_common_foods_envelope()
                changed["items"]["spinach"]["name"] = "Substituted"
                monkeypatch.setattr(unified_db, "_read_cache_document", lambda path: changed)
                manager.unified_db._publish_common_foods_envelope(
                    tmp_path / "common_foods.json", make_common_foods_envelope()
                )
        assert not list(tmp_path.iterdir())
    finally:
        asyncio.run(manager.close())


@pytest.mark.parametrize("kind", ["versions", "backup", "compensation"])
def test_temporary_cleanup_failures_preserve_the_original_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, kind: str
) -> None:
    from core.food_apis import update_manager
    from core.food_apis.unified_db import CommonFoodsCacheAdmissionError

    manager = update_manager.DatabaseUpdateManager(tmp_path)
    try:
        with monkeypatch.context() as faults:
            faults.setattr(os, "replace", MagicMock(side_effect=OSError("private-replace")))
            faults.setattr(Path, "unlink", MagicMock(side_effect=PermissionError("private-delete")))
            if kind == "compensation":
                with pytest.raises(OSError, match="private-replace"):
                    update_manager._restore_exact_file_state(
                        tmp_path / "common_foods.json", True, b"previous"
                    )
            else:
                with pytest.raises(CommonFoodsCacheAdmissionError) as error:
                    if kind == "versions":
                        manager._save_versions()
                    else:
                        manager._write_backup_snapshot(
                            "openfoodfacts", "v1", {"entry": _off_backup_item(1)}
                        )
                assert isinstance(error.value.__cause__, OSError)
        assert "category=PermissionError" in caplog.text
        assert "private-" not in caplog.text
        (residual,) = tmp_path.iterdir()
        assert residual.suffix == ".tmp"
        residual.unlink()
    finally:
        asyncio.run(manager.close())


def test_no_publication_or_backup_through_unsafe_paths(tmp_path: Path) -> None:
    from core.food_apis.update_manager import DatabaseUpdateManager
    from core.food_apis.unified_db import CommonFoodsCacheAdmissionError

    directory = tmp_path / "real"
    alias = tmp_path / "alias"
    directory.mkdir()
    alias.symlink_to(directory, target_is_directory=True)
    manager = DatabaseUpdateManager(alias)
    try:
        with pytest.raises(CommonFoodsCacheAdmissionError):
            manager._write_backup_snapshot("openfoodfacts", "v1", {"a": _off_backup_item(1)})
        assert not asyncio.run(manager.update_database("usda", refresh_usda_cache=True)).success
        assert not list(directory.iterdir())
    finally:
        asyncio.run(manager.close())
    manager = DatabaseUpdateManager(directory)
    try:
        manager.versions_file.symlink_to(tmp_path / "other")
        with pytest.raises(CommonFoodsCacheAdmissionError):
            manager._save_versions()
        active = directory / "common_foods.json"
        active.mkdir()
        with pytest.raises(CommonFoodsCacheAdmissionError):
            manager.unified_db._publish_common_foods_envelope(active, make_common_foods_envelope())
        with pytest.raises(CommonFoodsCacheAdmissionError):
            asyncio.run(manager._create_backup("usda", "v1"))
        assert not asyncio.run(manager._update_usda_database()).success
        assert not (tmp_path / "other").exists()
    finally:
        asyncio.run(manager.close())


def test_manual_inspection_rejects_mismatched_usda_metadata_without_mutation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from core.food_apis.update_manager import DatabaseUpdateManager, DatabaseVersion

    manager = DatabaseUpdateManager(tmp_path)
    active = tmp_path / "common_foods.json"
    active.write_text(json.dumps(make_common_foods_envelope()), encoding="utf-8")
    manager.versions["usda"] = DatabaseVersion(
        "usda", "v1", "2026-01-01T00:00:00+00:00", 23, "0" * 64, {}
    )
    manager._save_versions()
    before = {p.name: p.read_bytes() for p in tmp_path.iterdir()}
    lookup = AsyncMock(side_effect=AssertionError("manual inspection used the provider"))
    monkeypatch.setattr(manager.unified_db.usda_client, "get_food_details", lookup)
    try:
        assert not asyncio.run(manager.update_database("usda", force=True)).success
        lookup.assert_not_awaited()
        assert before == {p.name: p.read_bytes() for p in tmp_path.iterdir()}
    finally:
        asyncio.run(manager.close())


@pytest.mark.parametrize("source", ["usda", "openfoodfacts"])
def test_random_version_collision_preserves_existing_backup_and_active_state(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, source: str
) -> None:
    from core.food_apis import update_manager

    manager = update_manager.DatabaseUpdateManager(tmp_path)
    stamp = datetime(2026, 9, 6, 12, 0, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(update_manager, "now_utc", lambda: stamp)
    monkeypatch.setattr(update_manager, "uuid4", MagicMock(return_value=MagicMock(hex="a" * 32)))
    backup = tmp_path / f"{source}_backup_20260906_120000_{'a'*32}.json"
    backup.write_bytes(b"retained")
    monkeypatch.setattr(
        manager.unified_db,
        "_acquire_common_foods_envelope",
        AsyncMock(return_value=make_common_foods_envelope()),
    )
    monkeypatch.setattr(update_manager, "OFF_AVAILABLE", True)
    monkeypatch.setattr(update_manager.asyncio, "sleep", AsyncMock())
    manager.off_client = AsyncMock()
    manager.off_client.search_products.return_value = [_admissible_off_food_fixture("item")]
    try:
        result = asyncio.run(manager.update_database(source, refresh_usda_cache=source == "usda"))
        assert not result.success and manager.versions == {}
        assert backup.read_bytes() == b"retained"
        assert list(tmp_path.iterdir()) == [backup]
    finally:
        asyncio.run(manager.close())


def test_off_failure_diagnostics_never_include_provider_details(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    from core.food_apis import update_manager
    from core.food_apis.scheduler import DatabaseUpdateScheduler

    monkeypatch.setattr(update_manager, "OFF_AVAILABLE", True)
    manager = update_manager.DatabaseUpdateManager(tmp_path)
    scheduler = DatabaseUpdateScheduler(install_signal_handlers=False)
    try:
        manager.off_client = AsyncMock()
        monkeypatch.setattr(
            manager, "_check_off_updates", AsyncMock(side_effect=OSError("private-token"))
        )
        assert asyncio.run(manager.check_for_updates())["openfoodfacts"] is False
        manager.off_client = None
        assert not asyncio.run(manager._update_off_database()).success
        scheduler.max_retries = 1
        scheduler._handle_update_failure("openfoodfacts", ["private-token"])
        result = update_manager.UpdateResult(
            False, "usda", None, None, 0, 0, 0, ["private-token"], 0.0
        )
        scheduler._on_update_complete(result)
        assert "private-token" not in caplog.text
        assert "category=OSError" in caplog.text and "Error count: 1" in caplog.text
    finally:
        asyncio.run(manager.close())
        asyncio.run(scheduler.update_manager.close())


def test_off_reconfirmation_only_updates_freshness_after_full_sweep(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from core.food_apis import update_manager

    manager = update_manager.DatabaseUpdateManager(tmp_path)
    monkeypatch.setattr(update_manager, "OFF_AVAILABLE", True)
    monkeypatch.setattr(update_manager.asyncio, "sleep", AsyncMock())
    manager.off_client = AsyncMock()
    lookup = AsyncMock(return_value=[_admissible_off_food_fixture("replay")])
    manager.off_client.search_products = lookup
    source = "openfoodfacts"
    try:
        assert asyncio.run(manager.update_database(source)).success
        original = manager.versions[source]
        backup = tmp_path / f"{source}_backup_{original.version}.json"
        before = backup.read_bytes()
        later = datetime.fromisoformat(original.last_updated) + timedelta(days=1)
        monkeypatch.setattr(update_manager, "now_utc", lambda: later)
        result = asyncio.run(manager.update_database(source))
        assert result.success and lookup.await_count == 14
        assert result.new_version == original.version
        stored = manager._load_versions()[source]
        assert stored.last_updated == later.isoformat()
        assert stored.checksum == original.checksum
        assert list(tmp_path.glob("*_backup_*")) == [backup]
        assert backup.read_bytes() == before
    finally:
        asyncio.run(manager.close())


def test_reconstructed_off_snapshot_owns_nested_evidence(tmp_path: Path) -> None:
    from core.food_apis.update_manager import DatabaseUpdateManager

    manager = DatabaseUpdateManager(tmp_path)
    try:
        data = asdict(_off_backup_item(3))
        snapshot = manager._validate_backup_payload("openfoodfacts", {"item": data})
        data["nutrition_inputs"][0]["nutrients"].clear()
        evidence = snapshot["item"].nutrition_inputs[0]["nutrients"]
        assert isinstance(evidence, dict) and evidence["protein_g"] == 7.0
    finally:
        asyncio.run(manager.close())


def test_usda_rollback_and_reversal_keep_one_recovery_point(tmp_path: Path) -> None:
    from core.food_apis.update_manager import DatabaseUpdateManager

    manager = DatabaseUpdateManager(tmp_path, max_rollback_versions=1)
    _establish_version(manager, "usda")
    active = tmp_path / "common_foods.json"
    original = json.loads(active.read_bytes())
    target = make_common_foods_envelope()
    target["items"]["spinach"]["name"] = "Earlier spinach"
    try:
        asyncio.run(manager._create_backup("usda", "v1"))
        previous = tmp_path / "usda_backup_v1.json"
        os.utime(previous, (1, 1))
        manager._write_backup_snapshot("usda", "earlier", target)
        assert asyncio.run(manager.rollback_database("usda", "earlier"))
        committed = manager.versions["usda"]
        assert json.loads(active.read_bytes()) == target
        assert {p.name for p in tmp_path.glob("usda_backup_*.json")} == {
            previous.name,
            f"usda_backup_{committed.version}.json",
        }
        assert asyncio.run(manager.rollback_database("usda", "v1"))
        assert json.loads(active.read_bytes()) == original
        assert manager._load_versions()["usda"].checksum == manager._calculate_checksum(
            original["items"]
        )
    finally:
        asyncio.run(manager.close())


@pytest.mark.parametrize("fault", ["malformed", "stale"])
def test_direct_inspection_fails_closed_without_changing_state(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fault: str
) -> None:
    from core.food_apis.update_manager import DatabaseUpdateManager

    path = tmp_path / "database_versions.json"
    if fault == "malformed":
        path.write_bytes(b"invalid")
    manager = DatabaseUpdateManager(tmp_path)
    if fault == "stale":
        _establish_version(manager, "usda")
        path.write_bytes(b"{}")
    else:
        (tmp_path / "common_foods.json").write_text(
            json.dumps(make_common_foods_envelope()), encoding="utf-8"
        )
    before = {p.name: p.read_bytes() for p in tmp_path.iterdir()}
    lookup = AsyncMock()
    monkeypatch.setattr(manager.unified_db.usda_client, "get_food_details", lookup)
    try:
        assert not asyncio.run(manager.update_database("usda", force=True)).success
        lookup.assert_not_awaited()
        assert before == {p.name: p.read_bytes() for p in tmp_path.iterdir()}
    finally:
        asyncio.run(manager.close())


def test_backup_denies_dangling_link_created_during_staging(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from core.food_apis import update_manager
    from core.food_apis.unified_db import CommonFoodsCacheAdmissionError

    manager = update_manager.DatabaseUpdateManager(tmp_path)
    _establish_version(manager, "openfoodfacts")
    before = manager.versions_file.read_bytes()
    backup = tmp_path / "openfoodfacts_backup_v2.json"
    missing = tmp_path / "missing"
    read = update_manager._read_snapshot

    def swap(path: Path) -> object:
        staged = read(path)
        assert path.suffix == ".tmp"
        backup.symlink_to(missing)
        return staged

    monkeypatch.setattr(update_manager, "_read_snapshot", swap)
    try:
        with pytest.raises(CommonFoodsCacheAdmissionError):
            manager._write_backup_snapshot("openfoodfacts", "v2", {"entry": _off_backup_item(44)})
        assert backup.is_symlink() and backup.readlink() == missing
        assert not missing.exists() and not list(tmp_path.glob(".*.tmp"))
        assert manager.versions_file.read_bytes() == before
    finally:
        asyncio.run(manager.close())


def test_menu_never_observes_a_version_that_fails_to_commit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from concurrent.futures import ThreadPoolExecutor
    from core.food_apis import unified_db
    from core.food_apis.update_manager import DatabaseUpdateManager

    manager = DatabaseUpdateManager(tmp_path)
    _establish_version(manager, "usda")
    reader = unified_db.UnifiedFoodDatabase(str(tmp_path))
    monkeypatch.setattr(unified_db, "_unified_db_instance", reader)
    original = unified_db.get_cached_common_foods_snapshot()
    assert len(original) == 23
    changed = make_common_foods_envelope()
    changed["items"]["spinach"]["name"] = "Provisional spinach"
    monkeypatch.setattr(
        manager.unified_db, "_acquire_common_foods_envelope", AsyncMock(return_value=changed)
    )
    provider = AsyncMock()
    monkeypatch.setattr(reader.usda_client, "get_food_details", provider)
    reads: list[dict[str, UnifiedFoodItem]] = []
    with ThreadPoolExecutor(max_workers=1) as worker:

        def fail_before_commit() -> None:
            assert json.loads((tmp_path / "common_foods.json").read_bytes()) == changed
            reads.append(
                worker.submit(unified_db.get_cached_common_foods_snapshot).result(timeout=2)
            )
            raise OSError("metadata failed")

        monkeypatch.setattr(manager, "_save_versions", fail_before_commit)
        try:
            result = asyncio.run(manager.update_database("usda", refresh_usda_cache=True))
            assert not result.success
            assert reads == [{}]
            assert unified_db.get_cached_common_foods_snapshot() == original
            assert manager.versions == manager._load_versions()
            provider.assert_not_awaited()
        finally:
            asyncio.run(reader.close())
            asyncio.run(manager.close())
