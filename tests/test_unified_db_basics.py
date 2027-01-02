"""
Tests for core.food_apis.unified_db module - unified food database

RU: Тесты для модуля унифицированной базы данных продуктов.
EN: Tests for unified food database module.
"""

import asyncio
from collections.abc import Iterator
from dataclasses import asdict
import json
import logging
import os
import tempfile
import threading
from pathlib import Path
from types import SimpleNamespace
from typing import cast
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

import core.food_apis.unified_db as unified_db_module
from core.food_apis.openfoodfacts_client import OFFFoodItem
from core.food_apis.unified_db import (
    CommonFoodsCacheAdmissionError,
    UnifiedFoodDatabase,
    UnifiedFoodItem,
    get_unified_food_db,
    search_foods_unified,
)
from core.food_apis.usda_client import USDAFoodItem
from core.off_nutrition.bridge import (
    merge_wire_nutrition_sources,
    nutrition_inputs_from_unified_wire,
)
from tests.helpers.fast_update_stubs import make_common_food_item, make_common_foods_envelope


def _replace_registered_unified_food(
    replacement: UnifiedFoodDatabase | None,
) -> UnifiedFoodDatabase | None:
    observed = unified_db_module._read_unified_db_instance()
    replaced, current = unified_db_module._compare_exchange_unified_db_instance(
        observed,
        replacement,
    )
    assert replaced
    assert current is replacement
    return observed


@pytest.fixture(autouse=True)
def _restore_unified_food_register() -> Iterator[None]:
    read_register = unified_db_module._read_unified_db_instance
    compare_exchange = unified_db_module._compare_exchange_unified_db_instance
    original = read_register()
    yield
    current = read_register()
    restored, observed = compare_exchange(
        current,
        original,
    )
    assert restored
    assert observed is original


class TestUnifiedFoodItemDataClass:
    """Test UnifiedFoodItem dataclass."""

    def test_unified_food_item_creation(self):
        """Test UnifiedFoodItem creation."""
        item = UnifiedFoodItem(
            name="Chicken Breast",
            nutrients_per_100g={"protein": 25.0, "calories": 150.0},
            cost_per_100g=3.50,
            tags=["protein", "meat"],
            availability_regions=["US", "EU"],
            source="USDA",
            source_id="12345",
            category="Poultry",
        )

        assert item.name == "Chicken Breast"
        assert item.nutrients_per_100g["protein"] == 25.0
        assert item.cost_per_100g == 3.50
        assert item.tags == ["protein", "meat"]
        assert item.availability_regions == ["US", "EU"]
        assert item.source == "USDA"
        assert item.source_id == "12345"
        assert item.category == "Poultry"

    def test_unified_food_item_optional_category(self):
        """Test UnifiedFoodItem with optional category."""
        item = UnifiedFoodItem(
            name="Unknown Food",
            nutrients_per_100g={"calories": 100.0},
            cost_per_100g=1.0,
            tags=[],
            availability_regions=["US"],
            source="Test",
            source_id="test",
        )

        assert item.category is None


class TestUnifiedFoodItemConversions:
    """Test UnifiedFoodItem conversion methods."""

    def test_from_usda_item(self):
        """USDA conversion preserves only supplied resolver-backed nutrients."""
        # Create mock USDA item with partial nutrients (missing carbs_g)
        usda_item = USDAFoodItem(
            fdc_id=12345,
            description="Chicken, broilers or fryers, breast, meat only, cooked, roasted",
            food_category="Poultry Products",
            nutrients_per_100g={"protein_g": 31.0, "kcal": 165.0, "fat_g": 3.6},
            data_type="Foundation",
            publication_date="2019-04-01",
        )

        # Mock the _generate_tags method
        with patch.object(usda_item, "_generate_tags", return_value=["protein", "meat"]):
            unified_item = UnifiedFoodItem.from_usda_item(usda_item, estimated_cost=4.0)

        assert (
            unified_item.name == "Chicken, broilers or fryers, breast, meat only, cooked, roasted"
        )
        assert unified_item.nutrients_per_100g["protein_g"] == 31.0
        assert unified_item.nutrients_per_100g["fat_g"] == 3.6
        assert "carbs_g" not in unified_item.nutrients_per_100g
        assert unified_item.nutrients_per_100g["kcal"] == 165.0
        assert unified_item.cost_per_100g == 4.0
        assert unified_item.tags == ["protein", "meat"]
        assert unified_item.availability_regions == ["US", "BY", "RU"]
        assert unified_item.source == "USDA FoodData Central"
        assert unified_item.source_id == "12345"
        assert unified_item.category == "Poultry Products"
        assert "carbs_g" not in unified_item.nutrition_provenance
        assert "carbs_g" not in unified_item.nutrition_nutrient_confidence
        assert unified_item.nutrition_provenance.get("protein_g") == "usda"
        assert unified_item.nutrition_confidence == 0.7
        reconstructed_inputs = nutrition_inputs_from_unified_wire(
            nutrition_inputs_wire=unified_item.nutrition_inputs,
            nutrients_per_100g=unified_item.nutrients_per_100g,
            fallback_source="usda",
            record_id=unified_item.source_id,
        )
        reconstructed = merge_wire_nutrition_sources(
            primary_inputs=reconstructed_inputs,
            secondary_inputs=[],
            nutrient_keys=sorted(unified_item.nutrients_per_100g),
        )
        assert dict(reconstructed.nutrients) == unified_item.nutrients_per_100g
        assert dict(reconstructed.provenance) == unified_item.nutrition_provenance
        assert dict(reconstructed.nutrient_confidence) == unified_item.nutrition_nutrient_confidence
        assert reconstructed.confidence == unified_item.nutrition_confidence

    @patch("core.food_apis.unified_db.OFF_AVAILABLE", True)
    def test_from_off_item(self):
        """Legacy flat OFF conversion preserves only explicit estimate nutrients."""
        # Create mock OFF item with partial nutrients (missing fat_g and carbs_g)
        mock_off_item = MagicMock()
        mock_off_item.product_name = "Greek Yogurt"
        mock_off_item.nutrients_per_100g = {"protein_g": 10.0, "kcal": 59.0}
        mock_off_item._generate_tags.return_value = ["dairy", "protein"]
        mock_off_item.countries = ["US", "Canada"]
        mock_off_item.code = "1234567890123"
        mock_off_item.categories = ["Dairy products", "Fermented dairy products"]

        unified_item = UnifiedFoodItem.from_off_item(mock_off_item, estimated_cost=2.5)

        assert unified_item.name == "Greek Yogurt"
        assert unified_item.nutrients_per_100g["protein_g"] == 10.0
        assert "fat_g" not in unified_item.nutrients_per_100g
        assert "carbs_g" not in unified_item.nutrients_per_100g
        assert "fat_g" not in unified_item.nutrition_provenance
        assert "carbs_g" not in unified_item.nutrition_provenance
        assert "fat_g" not in unified_item.nutrition_nutrient_confidence
        assert "carbs_g" not in unified_item.nutrition_nutrient_confidence
        assert unified_item.nutrients_per_100g["kcal"] == 59.0
        assert unified_item.cost_per_100g == 2.5
        assert unified_item.tags == ["dairy", "protein"]
        assert unified_item.availability_regions == ["US", "Canada"]
        assert unified_item.source == "Open Food Facts"
        assert unified_item.source_id == "1234567890123"
        assert unified_item.category == "Dairy products"
        reconstructed_inputs = nutrition_inputs_from_unified_wire(
            nutrition_inputs_wire=unified_item.nutrition_inputs,
            nutrients_per_100g=unified_item.nutrients_per_100g,
            fallback_source="estimate",
            record_id=unified_item.source_id,
        )
        reconstructed = merge_wire_nutrition_sources(
            primary_inputs=reconstructed_inputs,
            secondary_inputs=[],
            nutrient_keys=sorted(unified_item.nutrients_per_100g),
        )
        assert dict(reconstructed.nutrients) == unified_item.nutrients_per_100g
        assert dict(reconstructed.provenance) == unified_item.nutrition_provenance
        assert dict(reconstructed.nutrient_confidence) == unified_item.nutrition_nutrient_confidence
        assert reconstructed.confidence == unified_item.nutrition_confidence

    @patch("core.food_apis.unified_db.OFF_AVAILABLE", True)
    def test_from_off_item_no_categories(self):
        """Test conversion from OFF item with no categories."""
        mock_off_item = MagicMock()
        mock_off_item.product_name = "Unknown Product"
        mock_off_item.nutrients_per_100g = {"calories": 100.0}
        mock_off_item._generate_tags.return_value = []
        mock_off_item.countries = ["US"]
        mock_off_item.code = "123"
        mock_off_item.categories = []  # Empty categories

        unified_item = UnifiedFoodItem.from_off_item(mock_off_item)

        assert unified_item.category is None

    def test_to_menu_engine_format(self):
        """Test conversion to menu engine format."""
        item = UnifiedFoodItem(
            name="Test Food",
            nutrients_per_100g={"protein": 20.0},
            cost_per_100g=1.5,
            tags=["test"],
            availability_regions=["US"],
            source="Test Source",
            source_id="test123",
            category="Test Category",
        )

        result = item.to_menu_engine_format()

        expected = {
            "name": "Test Food",
            "nutrients_per_100g": {"protein": 20.0},
            "cost_per_100g": 1.5,
            "tags": ["test"],
            "availability_regions": ["US"],
            "source": "Test Source",
            "source_id": "test123",
            "category": "Test Category",
        }

        assert result == expected

    def test_from_usda_and_off_merge_usda_wins_on_shared_macro(self) -> None:
        """USDA protein_g should beat OFF estimate when both provide the same key."""
        usda_item = USDAFoodItem(
            fdc_id=9001,
            description="Chicken merge row",
            food_category="Poultry",
            nutrients_per_100g={"protein_g": 31.0, "kcal": 165.0},
            data_type="Foundation",
            publication_date="2019-04-01",
        )
        with patch.object(usda_item, "_generate_tags", return_value=["meat"]):
            usda_u = UnifiedFoodItem.from_usda_item(usda_item)

        mock_off = MagicMock()
        mock_off.product_name = "Branded chicken"
        mock_off.nutrients_per_100g = {"protein_g": 10.0, "fiber_g": 3.0}
        mock_off._generate_tags.return_value = ["branded"]
        mock_off.countries = ["US"]
        mock_off.code = "9998887776665"
        mock_off.categories = ["Meat"]
        off_u = UnifiedFoodItem.from_off_item(mock_off)

        merged = UnifiedFoodItem.from_usda_and_off_merge(usda_u, off_u)
        assert merged.nutrients_per_100g["protein_g"] == 31.0
        assert merged.nutrients_per_100g.get("fiber_g") == 3.0
        assert "merged" in merged.source.lower()
        assert merged.nutrition_provenance.get("protein_g") == "usda"
        assert merged.nutrition_provenance.get("fiber_g") == "estimate"


class TestUnifiedFoodDatabaseBasics:
    """Test basic UnifiedFoodDatabase functionality."""

    @pytest.fixture
    def temp_cache_dir(self):
        """Create temporary cache directory."""
        with tempfile.TemporaryDirectory() as temp_dir:
            yield temp_dir

    @patch("core.food_apis.unified_db.OFFClient")
    def test_database_initialization(self, mock_off_client, temp_cache_dir):
        """Test database initialization."""
        # Mock OFF client constructor
        mock_off_instance = MagicMock()
        mock_off_client.return_value = mock_off_instance

        db = UnifiedFoodDatabase(cache_dir=temp_cache_dir)

        assert db.usda_client is not None
        assert db.cache_dir == Path(temp_cache_dir)
        assert db.cache_dir.exists()
        assert isinstance(db._memory_cache, dict)

    def test_database_initialization_no_cache_dir(self):
        """Test database initialization without cache directory."""
        db = UnifiedFoodDatabase()

        assert db.cache_dir == Path("cache/food_db")
        assert isinstance(db._memory_cache, dict)

    def test_get_cache_file(self, temp_cache_dir):
        """Test cache file path generation."""
        db = UnifiedFoodDatabase(cache_dir=temp_cache_dir)

        cache_file = db._get_cache_file()

        assert cache_file == Path(temp_cache_dir) / "unified_food_cache.json"

    def test_save_and_load_cache(self, temp_cache_dir):
        """Test cache save and load functionality."""
        db = UnifiedFoodDatabase(cache_dir=temp_cache_dir)

        # Add item to memory cache
        test_item = UnifiedFoodItem(
            name="Test Food",
            nutrients_per_100g={"calories": 100.0},
            cost_per_100g=1.0,
            tags=["test"],
            availability_regions=["US"],
            source="Test",
            source_id="test123",
        )

        db._memory_cache["test_key"] = test_item

        # Save cache
        db._save_cache()

        # Check cache file exists
        cache_file = db._get_cache_file()
        assert cache_file.exists()

        # Create new database instance and load cache
        db2 = UnifiedFoodDatabase(cache_dir=temp_cache_dir)

        # Check item was loaded
        assert "test_key" in db2._memory_cache
        loaded_item = db2._memory_cache["test_key"]
        assert loaded_item.name == "Test Food"
        assert loaded_item.nutrients_per_100g == {"calories": 100.0}

    def test_load_cache_invalid_file(self, temp_cache_dir):
        """Test loading cache with invalid JSON file."""
        db = UnifiedFoodDatabase(cache_dir=temp_cache_dir)

        # Create invalid JSON file
        cache_file = db._get_cache_file()
        with open(cache_file, "w") as f:
            f.write("invalid json content")

        # Should not crash, should handle gracefully
        db._load_cache()

        assert isinstance(db._memory_cache, dict)

    def test_load_cache_nonexistent_file(self, temp_cache_dir):
        """Test loading cache when file doesn't exist."""
        db = UnifiedFoodDatabase(cache_dir=temp_cache_dir)

        # Should not crash when cache file doesn't exist
        db._load_cache()

        assert isinstance(db._memory_cache, dict)


def _off_enrichment_response() -> httpx.Response:
    row = {"code": "456", "product_name": "Test", "nutriments": {"fiber_100g": 2.0}}
    return httpx.Response(200, json={"products": [row]})


class TestUnifiedCacheAdmission:
    @pytest.mark.parametrize(
        "raw",
        [
            b"{broken",
            b"null",
            b'{"a": {}, "a": {}}',
            b'{"a": null}',
            b'{"a": {"name": "incomplete"}}',
            b'{"a": NaN}',
            b"\xff",
        ],
    )
    def test_get_common_foods_database_cache_error(self, tmp_path: Path, raw: bytes) -> None:
        cache = tmp_path / "common_foods.json"
        cache.write_bytes(raw)
        db = UnifiedFoodDatabase(cache_dir=str(tmp_path))
        with (
            patch.object(db, "search_food", new_callable=AsyncMock) as search,
            patch.object(db.usda_client, "get_food_details", return_value=None) as details,
        ):
            with pytest.raises(CommonFoodsCacheAdmissionError):
                asyncio.run(db.get_common_foods_database())
            search.assert_not_awaited()
            details.assert_not_awaited()
        assert cache.read_bytes() == raw
        asyncio.run(db.close())

    @pytest.mark.parametrize("kind", ["fifo", "directory", "dangling", "parent", "unreadable"])
    def test_existing_unsafe_paths_never_trigger_acquisition(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str
    ) -> None:
        directory = tmp_path / "cache"
        directory.mkdir()
        path = directory / "common_foods.json"
        if kind == "fifo":
            os.mkfifo(path)
        elif kind == "directory":
            path.mkdir()
        elif kind == "dangling":
            path.symlink_to(tmp_path / "missing")
        else:
            path.write_text(json.dumps(make_common_foods_envelope()), encoding="utf-8")
            if kind == "parent":
                alias = tmp_path / "alias"
                alias.symlink_to(directory, target_is_directory=True)
                directory = alias
        db = UnifiedFoodDatabase(cache_dir=str(directory))
        monkeypatch.setattr(unified_db_module, "_unified_db_instance", db)
        with (
            patch.object(db, "search_food", new_callable=AsyncMock) as search,
            patch.object(db.usda_client, "get_food_details", return_value=None) as details,
        ):
            if kind == "unreadable":
                native_open = os.open

                def fail_read(name: str | Path, flags: int, *, dir_fd: int | None = None) -> int:
                    if name == path.name:
                        raise PermissionError("private path")
                    return native_open(name, flags, dir_fd=dir_fd)

                monkeypatch.setattr(unified_db_module.os, "open", fail_read)
            assert unified_db_module.get_cached_common_foods_snapshot() == {}
            with pytest.raises(CommonFoodsCacheAdmissionError):
                asyncio.run(db.get_common_foods_database())
            search.assert_not_awaited()
            details.assert_not_awaited()
        asyncio.run(db.close())

    def test_regular_path_replaced_by_fifo_before_open_is_rejected(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        path = tmp_path / "common_foods.json"
        db = UnifiedFoodDatabase(cache_dir=str(tmp_path))
        monkeypatch.setattr(unified_db_module, "_unified_db_instance", db)
        native_open = os.open

        def swap_before_open(name: str | Path, flags: int, *, dir_fd: int | None = None) -> int:
            if name == path.name:
                assert flags & os.O_NONBLOCK
                assert flags & os.O_NOFOLLOW
                path.unlink()
                os.mkfifo(path)
            return native_open(name, flags, dir_fd=dir_fd)

        with (
            patch.object(db, "search_food", new_callable=AsyncMock) as search,
            patch.object(db.usda_client, "get_food_details", return_value=None) as details,
            patch.object(unified_db_module.os, "open", swap_before_open),
        ):
            path.write_text("{}", encoding="utf-8")
            assert unified_db_module.get_cached_common_foods_snapshot() == {}
            assert path.is_fifo()
            path.unlink()
            path.write_text("{}", encoding="utf-8")
            with pytest.raises(
                CommonFoodsCacheAdmissionError, match="Invalid common-food cache file"
            ):
                asyncio.run(db.get_common_foods_database())
            search.assert_not_awaited()
            details.assert_not_awaited()
            assert path.is_fifo()
        asyncio.run(db.close())

    def test_unresolved_details_log_no_slot_name_or_provider_error(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        db = UnifiedFoodDatabase(cache_dir=str(tmp_path))
        details = AsyncMock(side_effect=RuntimeError("private-provider-error"))
        monkeypatch.setattr(db.usda_client, "get_food_details", details)
        monkeypatch.setenv("UNIFIED_DB_COMMON_SLEEP_MS", "0")
        caplog.set_level(logging.INFO, logger=unified_db_module.__name__)
        with pytest.raises(CommonFoodsCacheAdmissionError, match="membership is not exact"):
            asyncio.run(db.get_common_foods_database())
        assert details.await_count == 23
        assert "Common-food row unresolved; category=RuntimeError" in caplog.text
        assert not (tmp_path / "common_foods.json").exists()
        for marker in ("chicken_breast", "salmon", "171477", "private-provider-error"):
            assert marker not in caplog.text
        asyncio.run(db.close())

    @pytest.mark.parametrize(
        ("damage", "diagnostic"),
        [
            ("schema", "Unsupported common-food cache schema"),
            ("manifest", "Stale common-food manifest version"),
            ("missing", "Common-food membership is not exact"),
            ("duplicate-id", "Duplicate common-food source identity across manifest slots"),
            ("macro", "Invalid common-food macronutrient bounds for salmon"),
            ("missing-input", "Missing common-food nutrition evidence for salmon"),
            ("repeated-input", "Duplicate common-food nutrition evidence for salmon"),
            ("reused-input", "Duplicate common-food nutrition evidence across manifest slots"),
            ("type", "Common-food manifest identity mismatch"),
            ("overflow", "Invalid common-food numeric shape for salmon"),
            ("unicode", "Invalid common-food text"),
        ],
    )
    def test_weekly_and_legacy_readers_preserve_rejected_snapshot(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, damage: str, diagnostic: str
    ) -> None:
        """Neither reader may repair a damaged versioned file through a legacy sweep."""
        path = tmp_path / "common_foods.json"
        db = UnifiedFoodDatabase(cache_dir=str(tmp_path))
        monkeypatch.setattr(unified_db_module, "_unified_db_instance", db)
        envelope = make_common_foods_envelope()
        items = envelope["items"]
        path.write_text(json.dumps(envelope), encoding="utf-8")
        assert set(unified_db_module.get_cached_common_foods_snapshot()) == set(items)
        row = items["salmon"]
        inputs = row["nutrition_inputs"]
        if damage == "schema":
            envelope["schema_version"] = "common-foods-cache.v1"
        elif damage == "manifest":
            envelope["manifest_version"] = "common-foods-manifest.v1"
        elif damage == "missing":
            del items["salmon"]
        elif damage == "duplicate-id":
            row["source_id"] = items["chicken_breast"]["source_id"]
        elif damage == "macro":
            row["nutrients_per_100g"]["protein_g"] = 101.0
        elif damage == "missing-input":
            inputs.clear()
        elif damage == "repeated-input":
            inputs.append(dict(inputs[0]))
        elif damage == "reused-input":
            inputs[0]["record_id"] = items["chicken_breast"]["source_id"]
        elif damage == "type":
            inputs[0]["raw_payload"]["data_type"] = "Foundation"
        elif damage == "overflow":
            row["cost_per_100g"] = 10**400
        else:
            row["name"] = "\ud800"

        with pytest.raises(CommonFoodsCacheAdmissionError) as rejected:
            UnifiedFoodDatabase._validate_common_foods_envelope(envelope)
        assert str(rejected.value) == diagnostic
        raw = json.dumps(envelope).encode()
        path.write_bytes(raw)
        with (
            patch.object(db, "search_food", new_callable=AsyncMock) as search,
            patch.object(db.usda_client, "get_food_details", return_value=None) as details,
        ):
            assert unified_db_module.get_cached_common_foods_snapshot() == {}
            with pytest.raises(CommonFoodsCacheAdmissionError) as local_failure:
                asyncio.run(db.get_common_foods_database())
            assert str(local_failure.value) == diagnostic
            search.assert_not_awaited()
            details.assert_not_awaited()
        assert path.read_bytes() == raw
        asyncio.run(db.close())

    def test_cleanup_errors_leave_both_cache_targets_unchanged(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        monkeypatch.setenv("UNIFIED_DB_SAVE_THROTTLE_MS", "0")
        db = UnifiedFoodDatabase(cache_dir=str(tmp_path))
        common = tmp_path / "common_foods.json"
        unified = tmp_path / "unified_food_cache.json"
        common.write_bytes(b"{}")
        unified.write_bytes(b'{"schema_version":"unified-food-cache.v2"}')
        db._memory_cache["search_fixture"] = make_common_food_item(0)
        with (
            patch.object(unified_db_module.os, "replace", side_effect=OSError("private-replace")),
            patch.object(Path, "unlink", side_effect=OSError("private-unlink")) as remove,
        ):
            db._save_cache()
            with pytest.raises(CommonFoodsCacheAdmissionError):
                db._publish_common_foods_envelope(common, make_common_foods_envelope())
            assert remove.call_count == 2
        assert unified.read_bytes() == b'{"schema_version":"unified-food-cache.v2"}'
        assert common.read_bytes() == b"{}"
        assert "Failed to clean incomplete unified cache file" in caplog.text
        assert "Common-food temporary cache cleanup failed" in caplog.text
        assert "private-replace" not in caplog.text
        assert "private-unlink" not in caplog.text
        for prefix in ("unified_food_cache", "common_foods.json"):
            (leftover,) = tmp_path.glob(f".{prefix}.*.tmp")
            leftover.unlink()
        asyncio.run(db.close())

    @pytest.mark.parametrize("source", ["usda", "openfoodfacts"])
    @pytest.mark.parametrize("detail", [True, False])
    @pytest.mark.parametrize("damage", ["provider", "empty", "quantity", "identity"])
    def test_corrupt_evidence_rejected_from_disk_and_memory(
        self, tmp_path: Path, source: str, detail: bool, damage: str
    ) -> None:
        db = UnifiedFoodDatabase(cache_dir=str(tmp_path))
        assert db.off_client is not None
        item = make_common_food_item(0)
        if source == "openfoodfacts":
            off = db.off_client._parse_product_item(
                {
                    "code": "0012345",
                    "product_name": "Test",
                    "nutriments": {"proteins_100g": 4.0},
                }
            )
            assert off is not None
            item = UnifiedFoodItem.from_off_item(off)
        key = "search_apple" if source == "usda" else "off_search_apple"
        if detail:
            key = f"{source}_{item.source_id}"

        assert unified_db_module._check_unified_cache_row(key, asdict(item)) == item
        if damage == "provider":
            # The wrong provider can supply internally consistent evidence for the same ID.
            item.nutrition_inputs[0]["source"] = "off" if source == "usda" else "usda"
            inputs = nutrition_inputs_from_unified_wire(
                nutrition_inputs_wire=item.nutrition_inputs,
                nutrients_per_100g={},
                fallback_source="",
                record_id=item.source_id,
            )
            resolved = merge_wire_nutrition_sources(primary_inputs=inputs, secondary_inputs=[])
            item.nutrition_provenance = dict(resolved.provenance)
            item.nutrition_nutrient_confidence = dict(resolved.nutrient_confidence)
            item.nutrition_confidence = resolved.confidence
            assert unified_db_module._nutrition_replays(item)
        elif damage == "empty":
            item.nutrition_inputs.clear()
        elif damage == "quantity":
            item.nutrients_per_100g["protein_g"] = 11.0
        else:
            item.nutrition_inputs[0]["record_id"] = "different"
            assert unified_db_module._nutrition_replays(item)
        with pytest.raises(ValueError, match="^Mismatched unified lookup evidence$"):
            unified_db_module._check_unified_cache_row(key, asdict(item))
        path = tmp_path / "unified_food_cache.json"
        raw = json.dumps({"schema_version": "unified-food-cache.v2", key: asdict(item)})
        path.write_text(raw, encoding="utf-8")
        db._load_cache()
        assert not db._memory_cache
        db._memory_cache[key] = item
        with (
            patch.object(db.usda_client, "search_foods", return_value=[]),
            patch.object(db.usda_client, "get_food_details", return_value=None),
            patch.object(db.off_client, "search_products", return_value=[]),
            patch.object(db.off_client, "get_product_details", return_value=None),
        ):
            if detail:
                assert asyncio.run(db.get_food_by_id(source, item.source_id)) is None
            else:
                assert asyncio.run(db.search_food("apple", prefer_source=source)) == []
        assert not db._memory_cache
        assert path.read_text(encoding="utf-8") == raw
        asyncio.run(db.close())

    def test_label_alone_cannot_admit_an_ordinary_merge(self, tmp_path: Path) -> None:
        key = "search_apple"
        path = tmp_path / "unified_food_cache.json"
        db = UnifiedFoodDatabase(cache_dir=str(tmp_path))
        assert db.off_client is not None
        usda = UnifiedFoodItem.from_usda_item(
            USDAFoodItem(321, "Apple", None, {"protein_g": 1.0}, "Foundation", None)
        )
        off = db.off_client._parse_product_item(
            {"code": "456", "product_name": "Apple", "nutriments": {"proteins_100g": 1.0}}
        )
        assert off is not None
        item = UnifiedFoodItem.from_usda_and_off_merge(usda, UnifiedFoodItem.from_off_item(off))
        assert [entry["source"] for entry in item.nutrition_inputs] == ["usda", "off"]
        assert item.nutrition_provenance == {"protein_g": "usda"}
        assert unified_db_module._nutrition_replays(item)
        assert unified_db_module._check_unified_cache_row(key, asdict(item)) == item
        document = {"schema_version": "unified-food-cache.v2", key: asdict(item)}
        path.write_text(json.dumps(document), encoding="utf-8")
        db._load_cache()
        assert db._memory_cache == {key: item}
        with (
            patch.object(db.usda_client, "search_foods", return_value=[]) as search,
            patch.object(db.off_client, "search_products", return_value=[]) as supplement,
        ):
            assert asyncio.run(db.search_food("apple")) == [item]
            search.assert_not_awaited()
            supplement.assert_not_awaited()
        asyncio.run(db.close())

        # Both sources supplied the same key. Removing OFF preserves the
        # complete USDA projection, isolating the provider membership check.
        item.nutrition_inputs[1] = dict(item.nutrition_inputs[0])
        assert len(item.nutrition_inputs) == 2
        assert unified_db_module._nutrition_replays(item)
        with pytest.raises(ValueError, match="^Mismatched unified lookup evidence$"):
            unified_db_module._check_unified_cache_row(key, asdict(item))
        document[key] = asdict(item)
        raw = json.dumps(document)
        path.write_text(raw, encoding="utf-8")
        rejected = UnifiedFoodDatabase(cache_dir=str(tmp_path))
        assert not rejected._memory_cache
        assert rejected.off_client is not None
        with (
            patch.object(rejected.usda_client, "search_foods", return_value=[]) as search,
            patch.object(rejected.off_client, "search_products", return_value=[]),
        ):
            assert asyncio.run(rejected.search_food("apple")) == []
            search.assert_awaited_once_with("apple", page_size=5)
        assert path.read_text(encoding="utf-8") == raw
        asyncio.run(rejected.close())

    def test_search_food_off_fallback_failure_is_category_only(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        db = UnifiedFoodDatabase(cache_dir=str(tmp_path))
        usda_search = AsyncMock(return_value=[])
        off_client = AsyncMock()
        provider_marker = "off-fallback-context-marker-b294"
        off_search = AsyncMock(side_effect=RuntimeError(provider_marker))
        monkeypatch.setattr(db.usda_client, "search_foods", usda_search)
        monkeypatch.setattr(off_client, "search_products", off_search)
        db.off_client = off_client
        off_client.get_product_details.side_effect = RuntimeError(provider_marker)
        caplog.set_level(logging.ERROR, logger=unified_db_module.__name__)

        results = asyncio.run(db.search_food("offline fallback fixture", save_cache=False))

        assert results == []
        usda_search.assert_awaited_once_with("offline fallback fixture", page_size=5)
        off_search.assert_awaited_once_with("offline fallback fixture", page_size=5)
        assert "search_offline fallback fixture" not in db._memory_cache
        assert asyncio.run(db.get_food_by_id("openfoodfacts", "0123")) is None
        off_client.get_product_details.assert_awaited_once_with("0123")
        assert "openfoodfacts_0123" not in db._memory_cache
        assert provider_marker not in caplog.text
        sink_records = [
            record for record in caplog.records if record.name == unified_db_module.__name__
        ]
        assert [(record.levelno, record.getMessage()) for record in sink_records] == [
            (logging.ERROR, "Unified DB Open Food Facts search failed; category=RuntimeError"),
            (logging.ERROR, "Open Food Facts detail request failed; category=RuntimeError"),
        ]
        assert all(record.exc_info is None for record in sink_records)
        asyncio.run(db.close())

    def test_off_detail_round_trip_and_retry_after_uncacheable_row(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        db = UnifiedFoodDatabase(cache_dir=str(tmp_path))
        assert db.off_client is not None
        item = db.off_client._parse_product_item(
            {"code": "0123", "product_name": "Test", "nutriments": {"proteins_100g": 3.0}}
        )
        assert item is not None
        bad = OFFFoodItem("0123", "Test", [], {}, None, None, [], [], [], None, 0)
        monkeypatch.setattr(db.off_client, "search_products", AsyncMock(return_value=[bad]))
        monkeypatch.setattr(
            db.off_client, "get_product_details", AsyncMock(side_effect=[bad, item])
        )
        assert asyncio.run(db.search_food("test", prefer_source="openfoodfacts"))
        assert asyncio.run(db.get_food_by_id("openfoodfacts", "0123")) is None
        assert not db._memory_cache
        accepted = asyncio.run(db.get_food_by_id("openfoodfacts", "0123"))
        assert accepted is not None
        assert accepted.nutrition_provenance == {"protein_g": "estimate"}
        assert accepted.nutrition_inputs[0]["source"] == "off"
        asyncio.run(db.close())
        warm = UnifiedFoodDatabase(cache_dir=str(tmp_path))
        assert warm._memory_cache["openfoodfacts_0123"] == accepted
        asyncio.run(warm.close())

    @pytest.mark.parametrize(
        "damage",
        [
            "stale",
            "duplicate",
            "overflow",
            "boolean",
            "malformed",
            "cost",
            "evidence",
            "search-source",
            "off-source",
            "detail-source",
            "detail-id",
            "evidence-id",
        ],
    )
    def test_unified_cache_rejects_whole_invalid_generation(
        self,
        tmp_path: Path,
        damage: str,
    ) -> None:
        cache = tmp_path / "unified_food_cache.json"
        row = asdict(make_common_food_item(0))
        last = asdict(make_common_food_item(1))
        key = "search_second"
        original = {"schema_version": "unified-food-cache.v2", "search_first": row, key: last}
        cache.write_text(json.dumps(original), encoding="utf-8")
        assert set(unified_db_module._read_unified_cache(cache)) == {"search_first", key}
        if damage == "boolean":
            last["nutrients_per_100g"]["fat_g"] = True
        elif damage == "malformed":
            del last["name"]
        elif damage == "cost":
            last["cost_per_100g"] = False
        elif damage == "evidence":
            last["nutrition_inputs"][0]["nutrients"]["protein_g"] = True
        elif damage == "search-source":
            last["source"] = "Open Food Facts"
        elif damage == "off-source":
            key = "off_search_second"
        elif damage == "detail-source":
            key = "openfoodfacts_" + last["source_id"]
        elif damage == "detail-id":
            key = "usda_999"
        elif damage == "evidence-id":
            key = "usda_" + last["source_id"]
            last["nutrition_inputs"][0]["record_id"] = "different"
        doc = {"schema_version": "unified-food-cache.v2", "search_first": row, key: last}
        if damage == "stale":
            doc["schema_version"] = "unified-food-cache.v1"
        raw = json.dumps(doc)
        if damage == "duplicate":
            raw = '{"schema_version":"unified-food-cache.v2",' + raw[1:]
        elif damage == "overflow":
            raw = raw.replace('"nutrient_1": 2.0', '"nutrient_1": 1e999', 1)
            assert "1e999" in raw
        cache.write_text(raw, encoding="utf-8")
        diagnostic = {
            "stale": "Unsupported unified cache generation",
            "duplicate": "Duplicate member in common-food cache JSON",
            "overflow": "Invalid unified cache row",
            "boolean": "Invalid unified cache row",
            "malformed": "Invalid unified cache fields",
            "cost": "Invalid unified cache row",
            "evidence": "Invalid unified cache evidence",
        }.get(damage, "Mismatched unified lookup evidence")
        error = CommonFoodsCacheAdmissionError if damage == "duplicate" else ValueError
        with pytest.raises(error) as rejected:
            unified_db_module._read_unified_cache(cache)
        assert str(rejected.value) == diagnostic
        db = UnifiedFoodDatabase(cache_dir=str(tmp_path))
        assert db._memory_cache == {}
        db._save_cache()
        assert cache.read_text(encoding="utf-8") == raw
        assert not list(tmp_path.glob(".unified_food_cache.*.tmp"))
        asyncio.run(db.close())

    def test_unified_cache_rejects_symlinked_directory(self, tmp_path: Path) -> None:
        target = tmp_path / "other"
        target.mkdir()
        alias = tmp_path / "alias"
        alias.symlink_to(target, target_is_directory=True)
        db = UnifiedFoodDatabase(cache_dir=str(alias))
        db._memory_cache["search_fixture"] = make_common_food_item(0)
        db._save_cache()
        with pytest.raises(CommonFoodsCacheAdmissionError):
            db._publish_common_foods_envelope(
                alias / "common_foods.json", make_common_foods_envelope()
            )
        assert not list(target.iterdir())
        asyncio.run(db.close())

    def test_unified_cache_failure_keeps_last_good_generation(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        db = UnifiedFoodDatabase(cache_dir=str(tmp_path))
        item = make_common_food_item(0)
        db._memory_cache["search_fixture"] = item
        db._memory_cache["usda_" + item.source_id] = item
        db._save_cache()
        cache = tmp_path / "unified_food_cache.json"
        prior = cache.read_bytes()
        db._memory_cache["search_fixture"] = make_common_food_item(1)
        with patch.object(
            unified_db_module.os, "replace", side_effect=OSError("denied")
        ) as replace_file:
            db._save_cache()
            replace_file.assert_called_once()
        assert cache.read_bytes() == prior
        assert not list(tmp_path.glob(".unified_food_cache.*.tmp"))

        warm = UnifiedFoodDatabase(cache_dir=str(tmp_path))
        search = AsyncMock()
        detail = AsyncMock()
        monkeypatch.setattr(warm.usda_client, "search_foods", search)
        monkeypatch.setattr(warm.usda_client, "get_food_details", detail)
        assert asyncio.run(warm.search_food("FIXTURE")) == [item]
        assert asyncio.run(warm.get_food_by_id("usda", item.source_id)) == item
        search.assert_not_awaited()
        detail.assert_not_awaited()
        asyncio.run(warm.close())
        asyncio.run(db.close())

    @pytest.mark.parametrize(
        "outcome",
        ["503", "timeout", "decode", "missing", "invalid", "discarded", "no-nutrients", "empty"],
    )
    def test_off_transport_failure_can_retry_and_confirmed_empty_is_cached(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, outcome: str
    ) -> None:
        monkeypatch.setenv("UNIFIED_DB_SAVE_THROTTLE_MS", "0")
        db = UnifiedFoodDatabase(cache_dir=str(tmp_path))
        assert db.off_client is not None
        monkeypatch.setattr(db.off_client, "BASE_URL", "https://testserver")
        usda = USDAFoodItem(321, "Test", None, {"protein_g": 8.0}, "Foundation", None)
        lookup = AsyncMock(return_value=[usda])
        monkeypatch.setattr(db.usda_client, "search_foods", lookup)
        requests: list[httpx.Request] = []
        cache = tmp_path / "unified_food_cache.json"

        def respond(request: httpx.Request) -> httpx.Response:
            requests.append(request)
            if len(requests) > 1:
                return _off_enrichment_response()
            if outcome == "503":
                return httpx.Response(503)
            if outcome == "timeout":
                raise httpx.ReadTimeout("offline timeout", request=request)
            if outcome == "decode":
                return httpx.Response(200, content=b"{")
            if outcome == "missing":
                return httpx.Response(200, json={})
            if outcome == "invalid":
                return httpx.Response(200, json={"products": {}})
            if outcome == "discarded":
                return httpx.Response(200, json={"products": [{}]})
            if outcome == "no-nutrients":
                return httpx.Response(200, json={"products": [{"code": "1", "product_name": "X"}]})
            return httpx.Response(200, json={"products": []})

        async def exercise() -> UnifiedFoodItem:
            assert db.off_client is not None
            await db.off_client.close()
            db.off_client.client = httpx.AsyncClient(transport=httpx.MockTransport(respond))
            try:
                first = (await db.search_food("shared"))[0]
                assert first.source == "USDA FoodData Central"
                if outcome == "empty":
                    assert db._memory_cache["search_shared"] == first
                    assert cache.is_file()
                else:
                    assert "search_shared" not in db._memory_cache
                    assert not cache.exists()
                second = (await db.search_food("shared"))[0]
                assert db._memory_cache["search_shared"] == second
                if outcome == "empty":
                    assert second == first
                else:
                    assert second.nutrition_provenance["fiber_g"] == "estimate"
                return second
            finally:
                await db.close()

        expected = asyncio.run(exercise())
        assert len(requests) == lookup.await_count == (1 if outcome == "empty" else 2)
        warm = UnifiedFoodDatabase(cache_dir=str(tmp_path))
        assert warm._memory_cache == {"search_shared": expected}
        asyncio.run(warm.close())

    @pytest.mark.parametrize("outcome", ["503", "empty"])
    def test_late_off_transport_response_preserves_concurrent_merge(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, outcome: str
    ) -> None:
        monkeypatch.setenv("UNIFIED_DB_SAVE_THROTTLE_MS", "0")
        db = UnifiedFoodDatabase(cache_dir=str(tmp_path))
        assert db.off_client is not None
        monkeypatch.setattr(db.off_client, "BASE_URL", "https://testserver")
        usda = USDAFoodItem(321, "Test", None, {"protein_g": 8.0}, "Foundation", None)
        monkeypatch.setattr(db.usda_client, "search_foods", AsyncMock(return_value=[usda]))
        cache = tmp_path / "unified_food_cache.json"

        async def exercise() -> UnifiedFoodItem:
            started = asyncio.Event()
            release = asyncio.Event()

            async def respond(request: httpx.Request) -> httpx.Response:
                if started.is_set():
                    return _off_enrichment_response()
                started.set()
                await release.wait()
                if outcome == "503":
                    return httpx.Response(503)
                return httpx.Response(200, json={"products": []})

            assert db.off_client is not None
            await db.off_client.close()
            db.off_client.client = httpx.AsyncClient(transport=httpx.MockTransport(respond))
            first = asyncio.create_task(db.search_food("shared"))
            try:
                await asyncio.wait_for(started.wait(), timeout=3)
                assert "search_shared" not in db._memory_cache
                merged = (await db.search_food("shared"))[0]
                assert merged.nutrition_provenance["fiber_g"] == "estimate"
                before = cache.read_bytes()
                release.set()
                assert (await first)[0].source == "USDA FoodData Central"
                assert db._memory_cache["search_shared"] == merged
                assert cache.read_bytes() == before
                return merged
            finally:
                release.set()
                await first
                await db.close()

        merged = asyncio.run(exercise())
        warm = UnifiedFoodDatabase(cache_dir=str(tmp_path))
        assert warm._memory_cache == {"search_shared": merged}
        asyncio.run(warm.close())


class TestUnifiedFoodDatabaseSearch:
    """Test search functionality."""

    @pytest.fixture
    def temp_cache_dir(self):
        """Create temporary cache directory."""
        with tempfile.TemporaryDirectory() as temp_dir:
            yield temp_dir

    @pytest.fixture
    def mock_usda_client(self):
        """Create mock USDA client."""
        mock_client = AsyncMock()

        # Mock search results
        mock_usda_item = USDAFoodItem(
            fdc_id=12345,
            description="Chicken breast, cooked",
            food_category="Poultry",
            nutrients_per_100g={"protein": 25.0, "calories": 150.0},
            data_type="Foundation",
            publication_date="2019-04-01",
        )

        with patch.object(mock_usda_item, "_generate_tags", return_value=["protein", "meat"]):
            mock_client.search_foods.return_value = [mock_usda_item]
            mock_client.get_food_details.return_value = mock_usda_item

        return mock_client

    @pytest.fixture
    def mock_off_client(self):
        """Create mock OFF client."""
        mock_client = AsyncMock()

        # Mock search results
        mock_off_item = MagicMock()
        mock_off_item.product_name = "Greek Yogurt"
        mock_off_item.nutrients_per_100g = {"protein": 10.0, "calories": 59.0}
        mock_off_item._generate_tags.return_value = ["dairy"]
        mock_off_item.countries = ["US"]
        mock_off_item.code = "123456"
        mock_off_item.categories = ["Dairy"]

        mock_client.search_products.return_value = [mock_off_item]
        mock_client.get_product_details.return_value = mock_off_item

        return mock_client

    def test_search_food_usda_preferred(
        self,
        temp_cache_dir: str,
        mock_usda_client: AsyncMock,
    ) -> None:
        """Test food search with USDA preferred."""
        db = UnifiedFoodDatabase(cache_dir=temp_cache_dir)
        db.usda_client = mock_usda_client
        db.off_client = None

        results = asyncio.run(db.search_food("chicken breast", prefer_source="usda"))

        assert len(results) == 1
        assert results[0].name == "Chicken breast, cooked"
        assert results[0].source == "USDA FoodData Central"

        # Check cache was updated
        cache_key = "search_chicken breast"
        assert cache_key in db._memory_cache

    @patch("core.food_apis.unified_db.OFFClient")
    def test_search_food_off_preferred(
        self,
        mock_off_class: MagicMock,
        temp_cache_dir: str,
        mock_usda_client: AsyncMock,
        mock_off_client: AsyncMock,
    ) -> None:
        """Test food search with Open Food Facts preferred."""
        # Set up OFF client mock
        mock_off_class.return_value = mock_off_client

        db = UnifiedFoodDatabase(cache_dir=temp_cache_dir)
        db.usda_client = mock_usda_client
        db.off_client = mock_off_client

        results = asyncio.run(db.search_food("yogurt", prefer_source="openfoodfacts"))

        assert len(results) == 1
        assert results[0].name == "Greek Yogurt"
        assert results[0].source == "Open Food Facts"

    @patch("core.food_apis.unified_db.OFFClient")
    def test_search_food_fallback_to_off(
        self,
        mock_off_class: MagicMock,
        temp_cache_dir: str,
        mock_off_client: AsyncMock,
    ) -> None:
        """Test search fallback to OFF when USDA returns no results."""
        # Set up empty USDA results
        mock_usda_empty = AsyncMock()
        mock_usda_empty.search_foods.return_value = []

        # Set up OFF client mock
        mock_off_class.return_value = mock_off_client

        db = UnifiedFoodDatabase(cache_dir=temp_cache_dir)
        db.usda_client = mock_usda_empty
        db.off_client = mock_off_client

        results = asyncio.run(db.search_food("unknown food", prefer_source="usda"))

        assert len(results) == 1
        assert results[0].source == "Open Food Facts"

    @pytest.mark.parametrize("unavailable", [False, True])
    def test_off_fallback_does_not_stick_to_usda(
        self,
        temp_cache_dir: str,
        mock_usda_client: AsyncMock,
        mock_off_client: AsyncMock,
        unavailable: bool,
    ) -> None:
        db = UnifiedFoodDatabase(cache_dir=temp_cache_dir)
        success = mock_usda_client.search_foods.return_value
        failure = RuntimeError("offline") if unavailable else []
        mock_usda_client.search_foods.side_effect = [failure, failure, success]
        db.usda_client = mock_usda_client
        db.off_client = mock_off_client

        for _ in range(2):
            assert asyncio.run(db.search_food("fixture"))[0].source == "Open Food Facts"
            assert "search_fixture" not in db._memory_cache
        assert mock_usda_client.search_foods.await_count == 2
        fresh = UnifiedFoodDatabase(cache_dir=temp_cache_dir)
        fresh.usda_client = mock_usda_client
        fresh.off_client = None
        assert asyncio.run(fresh.search_food("fixture"))[0].source_id == "12345"
        assert mock_usda_client.search_foods.await_count == 3

    def test_unknown_sources_cannot_read_another_namespace(
        self,
        temp_cache_dir: str,
        mock_usda_client: AsyncMock,
        mock_off_client: AsyncMock,
    ) -> None:
        db = UnifiedFoodDatabase(cache_dir=temp_cache_dir)
        db.usda_client = mock_usda_client
        db.off_client = mock_off_client
        assert asyncio.run(db.search_food("apple"))
        assert asyncio.run(db.get_food_by_id("search", "apple")) is None
        assert asyncio.run(db.search_food("apple", prefer_source="unknown")) == []
        assert asyncio.run(db.get_food_by_id("usda", "777")) is None
        assert asyncio.run(db.get_food_by_id("openfoodfacts", "777")) is None
        assert "usda_777" not in db._memory_cache
        assert "openfoodfacts_777" not in db._memory_cache

    def test_search_food_cached_result(self, temp_cache_dir: str) -> None:
        """Test search returns cached result."""
        db = UnifiedFoodDatabase(cache_dir=temp_cache_dir)
        db.off_client = None

        # Add cached item
        cached_item = UnifiedFoodItem.from_usda_item(
            USDAFoodItem(123, "Cached Food", None, {"protein_g": 23.0}, "Foundation", None)
        )

        cache_key = "search_cached food"
        db._memory_cache[cache_key] = cached_item

        results = asyncio.run(db.search_food("cached food"))

        assert len(results) == 1
        assert results[0].name == "Cached Food"
        assert results[0].source == "USDA FoodData Central"

    def test_search_food_no_results(self, temp_cache_dir: str) -> None:
        """Test search with no results from any source."""
        # Mock empty results
        mock_usda_empty = AsyncMock()
        mock_usda_empty.search_foods.return_value = []

        db = UnifiedFoodDatabase(cache_dir=temp_cache_dir)
        db.usda_client = mock_usda_empty
        db.off_client = None  # No OFF client

        results = asyncio.run(db.search_food("nonexistent food"))

        assert results == []

    def test_search_food_usda_pref_merges_top_hit_with_off(self, temp_cache_dir: str) -> None:
        """With prefer_source=usda, top USDA hit is enriched via OFF + resolver."""
        mock_usda = AsyncMock()
        usda_item = USDAFoodItem(
            fdc_id=4242,
            description="Resolver merge chicken",
            food_category="Poultry",
            nutrients_per_100g={"protein_g": 31.0, "kcal": 165.0},
            data_type="Foundation",
            publication_date="2019-04-01",
        )
        with patch.object(usda_item, "_generate_tags", return_value=["meat"]):
            mock_usda.search_foods.return_value = [usda_item]

        mock_off = AsyncMock()
        off_item = MagicMock()
        off_item.product_name = "Branded chicken"
        off_item.nutrients_per_100g = {"protein_g": 10.0, "fiber_g": 3.0}
        off_item._generate_tags.return_value = ["branded"]
        off_item.countries = ["US"]
        off_item.code = "1112223334445"
        off_item.categories = ["Meat"]
        mock_off.search_products.return_value = [off_item]

        db = UnifiedFoodDatabase(cache_dir=temp_cache_dir)
        db.usda_client = mock_usda
        db.off_client = mock_off

        results = asyncio.run(db.search_food("resolver merge chicken", prefer_source="usda"))
        assert len(results) >= 1
        top = results[0]
        assert "merged" in top.source.lower()
        assert top.nutrients_per_100g["protein_g"] == 31.0
        assert top.nutrients_per_100g.get("fiber_g") == 3.0
        mock_off.search_products.assert_awaited()

    def test_search_food_usda_pref_merge_skips_when_off_raises(
        self,
        temp_cache_dir: str,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """Merge block must swallow OFF errors and keep plain USDA row."""
        import logging

        mock_usda = AsyncMock()
        usda_item = USDAFoodItem(
            fdc_id=777,
            description="Plain USDA row",
            food_category="Poultry",
            nutrients_per_100g={"protein_g": 20.0},
            data_type="Foundation",
            publication_date="2019-04-01",
        )
        with patch.object(usda_item, "_generate_tags", return_value=["meat"]):
            mock_usda.search_foods.return_value = [usda_item]

        mock_off = AsyncMock()
        mock_off.search_products.side_effect = RuntimeError("off unavailable")

        db = UnifiedFoodDatabase(cache_dir=temp_cache_dir)
        db.usda_client = mock_usda
        db.off_client = mock_off

        caplog.set_level(logging.DEBUG, logger="core.food_apis.unified_db")
        results = asyncio.run(db.search_food("plain usda merge skip", prefer_source="usda"))
        assert len(results) == 1
        assert results[0].source == "USDA FoodData Central"
        assert "Unified DB enrichment failed; category=RuntimeError" in caplog.text
        assert "off unavailable" not in caplog.text
        assert "plain usda merge skip" not in caplog.text
        assert "search_plain usda merge skip" not in db._memory_cache  # noqa: SLF001

        off_item = MagicMock()
        off_item.product_name = "Branded retry"
        off_item.nutrients_per_100g = {"fiber_g": 2.0}
        off_item._generate_tags.return_value = ["branded"]
        off_item.countries = ["US"]
        off_item.code = "9998887776665"
        off_item.categories = ["Meat"]
        mock_off.search_products.side_effect = None
        mock_off.search_products.return_value = [off_item]

        caplog.clear()
        merged_results = asyncio.run(db.search_food("plain usda merge skip", prefer_source="usda"))
        assert len(merged_results) == 1
        top = merged_results[0]
        assert "merged" in top.source.lower()
        assert top.nutrients_per_100g.get("fiber_g") == 2.0
        assert mock_off.search_products.await_count == 2


class TestUnifiedFoodDatabaseGetById:
    """Test get food by ID functionality."""

    @pytest.fixture
    def temp_cache_dir(self):
        """Create temporary cache directory."""
        with tempfile.TemporaryDirectory() as temp_dir:
            yield temp_dir

    def test_get_food_by_id_usda(self, temp_cache_dir: str) -> None:
        """Test getting USDA food by ID."""
        # Mock USDA client
        mock_usda_client = AsyncMock()
        mock_usda_item = USDAFoodItem(
            fdc_id=12345,
            description="Test Food",
            food_category="Test",
            nutrients_per_100g={"calories": 100.0},
            data_type="Foundation",
            publication_date="2019-04-01",
        )

        with patch.object(mock_usda_item, "_generate_tags", return_value=["test"]):
            mock_usda_client.get_food_details.return_value = mock_usda_item

        db = UnifiedFoodDatabase(cache_dir=temp_cache_dir)
        db.usda_client = mock_usda_client
        db.off_client = None

        result = asyncio.run(db.get_food_by_id("usda", "12345"))

        assert result is not None
        assert result.name == "Test Food"
        assert result.source == "USDA FoodData Central"
        assert result.source_id == "12345"

        # Check cache was updated
        cache_key = "usda_12345"
        assert cache_key in db._memory_cache

    @patch("core.food_apis.unified_db.OFFClient")
    def test_get_food_by_id_off(self, mock_off_class: MagicMock, temp_cache_dir: str) -> None:
        """Test getting OFF food by ID."""
        # Mock OFF client
        mock_off_client = AsyncMock()
        mock_off_item = MagicMock()
        mock_off_item.product_name = "OFF Product"
        mock_off_item.nutrients_per_100g = {"calories": 200.0}
        mock_off_item._generate_tags.return_value = ["test"]
        mock_off_item.countries = ["US"]
        mock_off_item.code = "123456"
        mock_off_item.categories = ["Test"]

        mock_off_client.get_product_details.return_value = mock_off_item
        mock_off_class.return_value = mock_off_client

        db = UnifiedFoodDatabase(cache_dir=temp_cache_dir)
        db.off_client = mock_off_client

        result = asyncio.run(db.get_food_by_id("openfoodfacts", "123456"))

        assert result is not None
        assert result.name == "OFF Product"
        assert result.source == "Open Food Facts"
        assert result.source_id == "123456"

    def test_get_food_by_id_cached(self, temp_cache_dir: str) -> None:
        """Test getting food by ID from cache."""
        db = UnifiedFoodDatabase(cache_dir=temp_cache_dir)

        # Add cached item
        cached_item = UnifiedFoodItem.from_usda_item(
            USDAFoodItem(123, "Cached Food", None, {"protein_g": 23.0}, "Foundation", None)
        )

        cache_key = "usda_123"
        db._memory_cache[cache_key] = cached_item

        result = asyncio.run(db.get_food_by_id("usda", "123"))

        assert result is not None
        assert result.name == "Cached Food"
        assert result.source == "USDA FoodData Central"

    def test_get_food_by_id_invalid_usda_id(self, temp_cache_dir: str) -> None:
        """Test getting USDA food with invalid ID."""
        db = UnifiedFoodDatabase(cache_dir=temp_cache_dir)

        result = asyncio.run(db.get_food_by_id("usda", "invalid_id"))

        assert result is None

    def test_get_food_by_id_unknown_source(self, temp_cache_dir: str) -> None:
        """Test getting food with unknown source."""
        db = UnifiedFoodDatabase(cache_dir=temp_cache_dir)

        result = asyncio.run(db.get_food_by_id("unknown_source", "123"))

        assert result is None


class TestUnifiedFoodDatabaseClose:
    """Test database cleanup."""

    def test_close_database(self) -> None:
        """Test closing database and clients."""
        # Mock clients
        mock_usda_client = AsyncMock()
        mock_off_client = AsyncMock()

        db = UnifiedFoodDatabase()
        db.usda_client = mock_usda_client
        db.off_client = mock_off_client

        asyncio.run(db.close())

        mock_usda_client.close.assert_called_once()
        mock_off_client.close.assert_called_once()

    def test_close_database_no_off_client(self) -> None:
        """Test closing database without OFF client."""
        mock_usda_client = AsyncMock()

        db = UnifiedFoodDatabase()
        db.usda_client = mock_usda_client
        db.off_client = None

        # Should not crash when OFF client is None
        asyncio.run(db.close())

        mock_usda_client.close.assert_called_once()


class TestUtilityFunctions:
    """Test utility functions."""

    @patch("core.food_apis.unified_db.get_unified_food_db")
    def test_search_foods_unified(self, mock_get_db: AsyncMock) -> None:
        """Test unified search function."""
        # Mock database
        mock_db = AsyncMock()
        mock_item = UnifiedFoodItem(
            name="Test Food",
            nutrients_per_100g={"calories": 100.0},
            cost_per_100g=1.0,
            tags=["test"],
            availability_regions=["US"],
            source="Test",
            source_id="test123",
        )

        mock_db.search_food.return_value = [mock_item]
        mock_get_db.return_value = mock_db

        results = asyncio.run(search_foods_unified("test query", max_results=5))

        assert len(results) == 1
        assert results[0]["name"] == "Test Food"
        assert results[0]["nutrients_per_100g"] == {"calories": 100.0}

        mock_db.search_food.assert_called_once_with("test query")

    def test_get_unified_food_db_new_instance(self) -> None:
        """Test getting new unified database instance."""
        _replace_registered_unified_food(None)
        db = asyncio.run(get_unified_food_db())

        assert db is not None
        assert isinstance(db, UnifiedFoodDatabase)

        # Second call should return same instance
        db2 = asyncio.run(get_unified_food_db())
        assert db is db2

        cleared, observed = unified_db_module._compare_exchange_unified_db_instance(db, None)
        assert cleared
        assert observed is None
        asyncio.run(db.close())


class _EqualRegisterCandidate:
    def __init__(self, identity: str) -> None:
        self.identity = identity

    def __eq__(self, other: object) -> bool:
        return isinstance(other, _EqualRegisterCandidate) and self.identity == other.identity


class _RaceCandidate:
    def __init__(self, name: str, close_error: BaseException | None = None) -> None:
        self.name = name
        self.close_error = close_error
        self.close_calls = 0
        self.usda_client = self
        self.off_client = None

    async def close(self) -> None:
        assert not unified_db_module._unified_db_instance_lock.locked()
        self.close_calls += 1
        if self.close_error is not None:
            raise self.close_error


def test_unified_food_register_compare_exchange_uses_identity() -> None:
    _replace_registered_unified_food(None)
    first = cast(UnifiedFoodDatabase, _EqualRegisterCandidate("same"))
    equal_but_distinct = cast(UnifiedFoodDatabase, _EqualRegisterCandidate("same"))
    assert first == equal_but_distinct
    assert first is not equal_but_distinct

    published, observed = unified_db_module._compare_exchange_unified_db_instance(None, first)
    assert published
    assert observed is first

    replaced, observed = unified_db_module._compare_exchange_unified_db_instance(
        equal_but_distinct,
        None,
    )
    assert not replaced
    assert observed is first
    assert unified_db_module._read_unified_db_instance() is first

    replaced, observed = unified_db_module._compare_exchange_unified_db_instance(
        first,
        equal_but_distinct,
    )
    assert replaced
    assert observed is equal_but_distinct


@pytest.mark.parametrize("replacement_first", [True, False])
def test_unified_food_register_clear_preserves_identity_order(
    replacement_first: bool,
) -> None:
    _replace_registered_unified_food(None)
    managed = cast(UnifiedFoodDatabase, _EqualRegisterCandidate("managed"))
    replacement = cast(UnifiedFoodDatabase, _EqualRegisterCandidate("replacement"))
    assert unified_db_module._compare_exchange_unified_db_instance(None, managed)[0]

    if replacement_first:
        assert unified_db_module._compare_exchange_unified_db_instance(
            managed,
            replacement,
        )[0]
        cleared, observed = unified_db_module._compare_exchange_unified_db_instance(
            managed,
            None,
        )
        assert not cleared
        assert observed is replacement
    else:
        assert unified_db_module._compare_exchange_unified_db_instance(managed, None)[0]
        assert unified_db_module._compare_exchange_unified_db_instance(
            None,
            replacement,
        )[0]

    assert unified_db_module._read_unified_db_instance() is replacement


def test_close_unified_food_clients_bounds_unique_sync_and_awaitable_clients() -> None:
    events: list[str] = []

    class _SyncClient:
        def close(self) -> None:
            events.append("sync")

    class _AsyncClient:
        async def close(self) -> None:
            events.append("async")

    sync_client = _SyncClient()
    async_client = _AsyncClient()
    asyncio.run(
        unified_db_module.close_unified_food_clients(
            SimpleNamespace(
                usda_client=sync_client,
                off_client=async_client,
                unrelated_client=_SyncClient(),
            )
        )
    )
    assert events == ["sync", "async"]

    events.clear()
    asyncio.run(
        unified_db_module.close_unified_food_clients(
            SimpleNamespace(usda_client=sync_client, off_client=sync_client)
        )
    )
    assert events == ["sync"]
    asyncio.run(
        unified_db_module.close_unified_food_clients(
            SimpleNamespace(usda_client=None, off_client=SimpleNamespace(close=None))
        )
    )
    asyncio.run(unified_db_module.close_unified_food_clients(SimpleNamespace()))


def test_close_unified_food_clients_attribute_failure_still_attempts_other_client() -> None:
    events: list[str] = []

    class _OffClient:
        def close(self) -> None:
            events.append("off")

    class _AttributeFailure:
        off_client = _OffClient()

        @property
        def usda_client(self) -> object:
            raise RuntimeError("raw-attribute-error")

    with pytest.raises(
        unified_db_module.UnifiedFoodClientCleanupError,
        match=f"^{unified_db_module.UNIFIED_FOOD_CLEANUP_ERROR_MESSAGE}$",
    ) as exc_info:
        asyncio.run(unified_db_module.close_unified_food_clients(_AttributeFailure()))
    assert events == ["off"]
    assert exc_info.value.__cause__ is None
    assert exc_info.value.__context__ is None


@pytest.mark.parametrize(
    ("first_signal", "second_signal", "expected_type"),
    [
        ("ordinary", "cancel", asyncio.CancelledError),
        ("cancel", "ordinary", asyncio.CancelledError),
        ("cancel", "keyboard", KeyboardInterrupt),
        ("keyboard", "cancel", KeyboardInterrupt),
        ("ordinary", "system", SystemExit),
        ("system", "ordinary", SystemExit),
        ("ordinary", "generator", GeneratorExit),
        ("generator", "ordinary", GeneratorExit),
    ],
)
def test_close_unified_food_clients_signal_precedence_is_order_independent(
    first_signal: str,
    second_signal: str,
    expected_type: type[BaseException],
    caplog: pytest.LogCaptureFixture,
) -> None:
    def _error(signal: str) -> BaseException:
        if signal == "ordinary":
            return RuntimeError("raw-ordinary")
        if signal == "cancel":
            return asyncio.CancelledError("raw-cancel")
        if signal == "keyboard":
            return KeyboardInterrupt("raw-keyboard")
        if signal == "system":
            return SystemExit("raw-system-code")
        return GeneratorExit("raw-generator")

    class _SignalClient:
        def __init__(self, error: BaseException) -> None:
            self.error = error

        async def close(self) -> None:
            raise self.error

    instance = SimpleNamespace(
        usda_client=_SignalClient(_error(first_signal)),
        off_client=_SignalClient(_error(second_signal)),
    )
    with pytest.raises(expected_type) as exc_info:
        asyncio.run(unified_db_module.close_unified_food_clients(instance))

    top = exc_info.value
    assert top.__context__ is None
    assert "raw-" not in str(top)
    if isinstance(top, asyncio.CancelledError):
        assert str(top) == unified_db_module.UNIFIED_FOOD_CLEANUP_CANCELLED_MESSAGE
        assert isinstance(top.__cause__, unified_db_module.UnifiedFoodClientCleanupError)
    elif isinstance(top, SystemExit):
        assert top.code == 1
        assert isinstance(top.__cause__, unified_db_module.UnifiedFoodClientCleanupError)
    elif isinstance(top, (KeyboardInterrupt, GeneratorExit)):
        assert str(top) == ""
        if "ordinary" in {first_signal, second_signal}:
            assert isinstance(top.__cause__, unified_db_module.UnifiedFoodClientCleanupError)
        else:
            assert isinstance(top.__cause__, asyncio.CancelledError)
            assert str(top.__cause__) == unified_db_module.UNIFIED_FOOD_CLEANUP_CANCELLED_MESSAGE
    cause = top.__cause__
    while cause is not None:
        assert cause.__context__ is None
        assert "raw-" not in str(cause)
        cause = cause.__cause__
    assert caplog.records == []


@pytest.mark.parametrize(
    ("raw_code", "expected_code"),
    [(None, None), (7, 7), (True, 1), ("private-code", 1)],
)
def test_close_unified_food_clients_sanitizes_system_exit_code(
    raw_code: object,
    expected_code: int | None,
) -> None:
    class _SystemExitClient:
        async def close(self) -> None:
            raise SystemExit(raw_code)

    with pytest.raises(SystemExit) as exc_info:
        asyncio.run(
            unified_db_module.close_unified_food_clients(
                SimpleNamespace(usda_client=_SystemExitClient(), off_client=None)
            )
        )
    assert exc_info.value.code == expected_code
    assert exc_info.value.__cause__ is None
    assert exc_info.value.__context__ is None


@pytest.mark.parametrize(("first_code", "second_code"), [(3, 4), (4, 3)])
def test_close_unified_food_clients_preserves_first_within_process_tier(
    first_code: int,
    second_code: int,
) -> None:
    class _SystemExitClient:
        def __init__(self, code: int) -> None:
            self.code = code

        async def close(self) -> None:
            raise SystemExit(self.code)

    with pytest.raises(SystemExit) as exc_info:
        asyncio.run(
            unified_db_module.close_unified_food_clients(
                SimpleNamespace(
                    usda_client=_SystemExitClient(first_code),
                    off_client=_SystemExitClient(second_code),
                )
            )
        )
    assert exc_info.value.code == first_code


def test_close_unified_food_clients_ordinary_error_is_fixed_from_none() -> None:
    class _OrdinaryClient:
        async def close(self) -> None:
            raise RuntimeError("raw-private-error")

    with pytest.raises(
        unified_db_module.UnifiedFoodClientCleanupError,
        match=f"^{unified_db_module.UNIFIED_FOOD_CLEANUP_ERROR_MESSAGE}$",
    ) as exc_info:
        asyncio.run(
            unified_db_module.close_unified_food_clients(
                SimpleNamespace(usda_client=_OrdinaryClient(), off_client=None)
            )
        )
    assert exc_info.value.__cause__ is None
    assert exc_info.value.__context__ is None


@pytest.mark.parametrize("winner_name", ["first", "second"])
@pytest.mark.parametrize("loser_fails", [False, True])
def test_get_unified_food_db_concurrent_publish_closes_loser_outside_lock(
    monkeypatch: pytest.MonkeyPatch,
    winner_name: str,
    loser_fails: bool,
) -> None:
    _replace_registered_unified_food(None)
    construction_barrier = threading.Barrier(2)
    winner_published = threading.Event()
    result_lock = threading.Lock()
    candidates: dict[str, _RaceCandidate] = {}
    results: list[UnifiedFoodDatabase] = []
    errors: list[BaseException] = []
    real_compare_exchange = unified_db_module._compare_exchange_unified_db_instance

    def _new_candidate(_cls: type[UnifiedFoodDatabase]) -> _RaceCandidate:
        name = threading.current_thread().name
        close_error = (
            RuntimeError("raw-loser-close") if loser_fails and name != winner_name else None
        )
        candidate = _RaceCandidate(name, close_error)
        with result_lock:
            candidates[name] = candidate
        return candidate

    def _initialize_candidate(_candidate: object) -> None:
        construction_barrier.wait(timeout=2)

    def _ordered_compare_exchange(
        expected: UnifiedFoodDatabase | None,
        replacement: UnifiedFoodDatabase | None,
    ) -> tuple[bool, UnifiedFoodDatabase | None]:
        name = threading.current_thread().name
        if expected is None and replacement is not None and name in {"first", "second"}:
            if name == winner_name:
                result = real_compare_exchange(expected, replacement)
                winner_published.set()
                return result
            assert winner_published.wait(timeout=2)
        return real_compare_exchange(expected, replacement)

    def _worker() -> None:
        try:
            result = asyncio.run(unified_db_module.get_unified_food_db())
            with result_lock:
                results.append(result)
        except BaseException as exc:
            with result_lock:
                errors.append(exc)

    class _CandidateDatabase:
        @staticmethod
        def __new__(cls: type[object]) -> _RaceCandidate:
            return _new_candidate(cast(type[UnifiedFoodDatabase], cls))

        def __init__(self) -> None:
            _initialize_candidate(self)

    monkeypatch.setattr(unified_db_module, "UnifiedFoodDatabase", _CandidateDatabase)
    monkeypatch.setattr(
        unified_db_module,
        "_compare_exchange_unified_db_instance",
        _ordered_compare_exchange,
    )
    workers = [
        threading.Thread(target=_worker, name="first"),
        threading.Thread(target=_worker, name="second"),
    ]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join(timeout=2)

    assert not any(worker.is_alive() for worker in workers)
    winner = candidates[winner_name]
    loser_name = "second" if winner_name == "first" else "first"
    loser = candidates[loser_name]
    if loser_fails:
        assert results == [winner]
        assert len(errors) == 1
        assert isinstance(errors[0], unified_db_module.UnifiedFoodClientCleanupError)
        assert str(errors[0]) == unified_db_module.UNIFIED_FOOD_CLEANUP_ERROR_MESSAGE
        assert errors[0].__cause__ is None
        assert errors[0].__context__ is None
    else:
        assert errors == []
        assert results == [winner, winner]
    assert winner.close_calls == 0
    assert loser.close_calls == 1
    assert unified_db_module._read_unified_db_instance() is winner

    cleared, _observed = real_compare_exchange(
        cast(UnifiedFoodDatabase, winner),
        None,
    )
    assert cleared
    asyncio.run(winner.close())


def test_get_unified_food_db_loser_cleanup_cancellation_propagates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _replace_registered_unified_food(None)
    close_started = asyncio.Event()
    winner = _RaceCandidate("winner")

    class _BlockingCandidate(_RaceCandidate):
        async def close(self) -> None:
            assert not unified_db_module._unified_db_instance_lock.locked()
            self.close_calls += 1
            close_started.set()
            await asyncio.Event().wait()

    candidate = _BlockingCandidate("loser")
    real_compare_exchange = unified_db_module._compare_exchange_unified_db_instance

    def _lose_publish(
        expected: UnifiedFoodDatabase | None,
        replacement: UnifiedFoodDatabase | None,
    ) -> tuple[bool, UnifiedFoodDatabase | None]:
        del replacement
        published, _observed = real_compare_exchange(
            expected,
            cast(UnifiedFoodDatabase, winner),
        )
        assert published
        return False, cast(UnifiedFoodDatabase, winner)

    class _BlockingDatabase:
        @staticmethod
        def __new__(_cls: type[object]) -> _BlockingCandidate:
            return candidate

        def __init__(self) -> None:
            pass

    monkeypatch.setattr(unified_db_module, "UnifiedFoodDatabase", _BlockingDatabase)
    monkeypatch.setattr(
        unified_db_module,
        "_compare_exchange_unified_db_instance",
        _lose_publish,
    )

    async def _run_cancellation_scenario() -> BaseException:
        getter_task = asyncio.create_task(unified_db_module.get_unified_food_db())
        await close_started.wait()
        getter_task.cancel()
        with pytest.raises(
            asyncio.CancelledError,
            match=f"^{unified_db_module.UNIFIED_FOOD_CLEANUP_CANCELLED_MESSAGE}$",
        ) as cancellation_exc:
            await getter_task
        return cancellation_exc.value

    cancellation = asyncio.run(_run_cancellation_scenario())

    assert candidate.close_calls == 1
    assert cancellation.__cause__ is None
    assert cancellation.__context__ is None
    assert unified_db_module._read_unified_db_instance() is winner
    cleared, _observed = real_compare_exchange(
        cast(UnifiedFoodDatabase, winner),
        None,
    )
    assert cleared
    asyncio.run(winner.close())


def test_get_unified_food_db_partial_initialization_uses_cleanup_algebra(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    _replace_registered_unified_food(None)
    candidate = _RaceCandidate("partial", RuntimeError("raw-cleanup-error"))

    def _fail_initialization(_candidate: object) -> None:
        raise RuntimeError("raw-initialization-error")

    class _PartialDatabase:
        @staticmethod
        def __new__(_cls: type[object]) -> _RaceCandidate:
            return candidate

        def __init__(self) -> None:
            _fail_initialization(self)

    monkeypatch.setattr(unified_db_module, "UnifiedFoodDatabase", _PartialDatabase)
    with pytest.raises(
        RuntimeError,
        match=f"^{unified_db_module.UNIFIED_FOOD_INITIALIZATION_ERROR_MESSAGE}$",
    ) as exc_info:
        asyncio.run(unified_db_module.get_unified_food_db())

    assert candidate.close_calls == 1
    assert unified_db_module._read_unified_db_instance() is None
    assert exc_info.value.__cause__ is None
    assert exc_info.value.__context__ is None
    assert "raw-" not in caplog.text


def test_ordinary_cache_never_publishes_more_bytes_than_it_can_reload(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("UNIFIED_DB_SAVE_THROTTLE_MS", "0")
    db = UnifiedFoodDatabase(cache_dir=str(tmp_path))
    item = make_common_food_item(0)
    item.name = "Проверенный продукт"
    db._memory_cache["search_fixture"] = item
    db._save_cache()
    cache = tmp_path / "unified_food_cache.json"
    original = cache.read_bytes()
    monkeypatch.setattr(unified_db_module, "_MAX_SNAPSHOT_BYTES", len(original))
    try:
        with patch.object(unified_db_module.os, "replace", wraps=os.replace) as publish:
            db._save_cache()
            publish.assert_called_once()
            item.name += "я"
            db._save_cache()
            publish.assert_called_once()
        assert cache.read_bytes() == original
        assert not list(tmp_path.glob(".unified_food_cache.*.tmp"))
        warm = UnifiedFoodDatabase(cache_dir=str(tmp_path))
        try:
            assert warm._memory_cache["search_fixture"].name == "Проверенный продукт"
        finally:
            asyncio.run(warm.close())
    finally:
        asyncio.run(db.close())
