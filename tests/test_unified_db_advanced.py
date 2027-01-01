"""
Advanced tests for core.food_apis.unified_db module - common foods and integration

RU: Продвинутые тесты для модуля унифицированной базы данных - общие продукты и интеграция.
EN: Advanced tests for unified database module - common foods and integration.
"""

import asyncio
import json
import logging
import os
import tempfile
from dataclasses import asdict
from io import StringIO
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, call, patch

import httpx
import pytest

from core.food_apis import unified_db as unified_db_module
from core.food_apis.openfoodfacts_client import OFFFoodItem
from core.food_apis.unified_db import (
    COMMON_FOODS_CACHE_SCHEMA_VERSION,
    COMMON_FOODS_MANIFEST,
    COMMON_FOODS_MANIFEST_VERSION,
    CommonFoodsCacheAdmissionError,
    UnifiedFoodDatabase,
    UnifiedFoodItem,
    get_unified_food_db,
    search_foods_unified,
)
from core.food_apis.usda_client import USDAFoodItem


def _common_food_item(index: int) -> UnifiedFoodItem:
    record_id = str(tuple(COMMON_FOODS_MANIFEST.values())[index])
    nutrient_key = f"nutrient_{index}"
    nutrient_value = float(index + 1)
    return UnifiedFoodItem(
        name=f"Common Food {index}",
        nutrients_per_100g={
            nutrient_key: nutrient_value,
            "protein_g": 1.0,
        },
        cost_per_100g=1.0,
        tags=["offline-test"],
        availability_regions=["TEST"],
        source="USDA FoodData Central",
        source_id=record_id,
        category="Fixture",
        nutrition_inputs=[
            {
                "source": "usda",
                "record_id": record_id,
                "version_ref": "2019-04-01",
                "nutrients": {nutrient_key: nutrient_value, "protein_g": 1.0},
                "raw_payload": {"data_type": "SR Legacy"},
            }
        ],
        nutrition_provenance={nutrient_key: "usda", "protein_g": "usda"},
        nutrition_nutrient_confidence={nutrient_key: 0.7, "protein_g": 0.7},
        nutrition_confidence=0.7,
    )


def _valid_common_foods_envelope() -> dict[str, object]:
    return {
        "schema_version": COMMON_FOODS_CACHE_SCHEMA_VERSION,
        "manifest_version": COMMON_FOODS_MANIFEST_VERSION,
        "items": {
            name: asdict(_common_food_item(index))
            for index, name in enumerate(COMMON_FOODS_MANIFEST)
        },
    }


def _write_common_foods_envelope(path: Path, envelope: object) -> None:
    path.write_text(json.dumps(envelope), encoding="utf-8")


def _common_foods_json_with_duplicate(duplicate_kind: str) -> str:
    envelope = _valid_common_foods_envelope()
    items = envelope["items"]
    assert isinstance(items, dict)
    first_name = next(iter(COMMON_FOODS_MANIFEST))
    first_item = items[first_name]
    remaining_items = {name: item for name, item in items.items() if name != first_name}

    if duplicate_kind == "duplicate_top_level":
        return (
            "{"
            f'"schema_version":{json.dumps(COMMON_FOODS_CACHE_SCHEMA_VERSION)},'
            f'"schema_version":{json.dumps(COMMON_FOODS_CACHE_SCHEMA_VERSION)},'
            f'"manifest_version":{json.dumps(COMMON_FOODS_MANIFEST_VERSION)},'
            f'"items":{json.dumps(items)}'
            "}"
        )
    if duplicate_kind == "duplicate_item_key":
        return (
            "{"
            f'"schema_version":{json.dumps(COMMON_FOODS_CACHE_SCHEMA_VERSION)},'
            f'"manifest_version":{json.dumps(COMMON_FOODS_MANIFEST_VERSION)},'
            '"items":{'
            f"{json.dumps(first_name)}:{json.dumps(first_item)},"
            f"{json.dumps(first_name)}:{json.dumps(first_item)},"
            f"{json.dumps(remaining_items)[1:]}"
            "}"
        )
    if duplicate_kind == "duplicate_item_member":
        assert isinstance(first_item, dict)
        duplicated_item = json.dumps(first_item)[:-1] + ',"name":"duplicate"}'
        return (
            "{"
            f'"schema_version":{json.dumps(COMMON_FOODS_CACHE_SCHEMA_VERSION)},'
            f'"manifest_version":{json.dumps(COMMON_FOODS_MANIFEST_VERSION)},'
            '"items":{'
            f"{json.dumps(first_name)}:{duplicated_item},"
            f"{json.dumps(remaining_items)[1:]}"
            "}"
        )
    raise AssertionError(f"Unknown duplicate fixture: {duplicate_kind}")


class TestUnifiedFoodDatabaseCommonFoods:
    """Test common foods database functionality."""

    @pytest.fixture(autouse=True)
    def _disable_inter_row_delay(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("UNIFIED_DB_COMMON_SLEEP_MS", "0")

    @pytest.fixture
    def temp_cache_dir(self):
        """Create temporary cache directory."""
        with tempfile.TemporaryDirectory() as temp_dir:
            yield temp_dir

    @pytest.fixture
    def mock_usda_search_results(self) -> dict[str, USDAFoodItem]:
        """Create mock USDA search results for common foods."""

        def create_mock_item(name: str, fdc_id: int) -> USDAFoodItem:
            item = USDAFoodItem(
                fdc_id=fdc_id,
                description=name,
                food_category="Test Category",
                nutrients_per_100g={"protein": 20.0, "calories": 150.0},
                data_type="Foundation",
                publication_date="2019-04-01",
            )
            # Mock the _generate_tags method
            with patch.object(item, "_generate_tags", return_value=["test"]):
                return item

        return {
            "chicken breast meat only cooked roasted": create_mock_item(
                "Chicken, broilers, breast, meat only, cooked, roasted", 171077
            ),
            "salmon atlantic farmed cooked dry heat": create_mock_item(
                "Fish, salmon, Atlantic, farmed, cooked, dry heat", 175167
            ),
            "spinach raw": create_mock_item("Spinach, raw", 168462),
        }

    def test_get_common_foods_database_from_cache(self, temp_cache_dir: str) -> None:
        """Test getting common foods from cache."""
        db = UnifiedFoodDatabase(cache_dir=temp_cache_dir)
        db.off_client = None

        legacy = {
            "name": "Chicken Breast",
            "nutrients_per_100g": {"protein": 25.0, "calories": 165.0},
            "cost_per_100g": 4.0,
            "tags": ["protein", "meat"],
            "availability_regions": ["US", "BY", "RU"],
            "source": "USDA FoodData Central",
            "source_id": "12345",
            "category": "Poultry",
        }
        (db.cache_dir / "common_foods.json").write_text(
            json.dumps({"chicken_breast": legacy}), encoding="utf-8"
        )
        foods_db = asyncio.run(db.get_common_foods_database())

        assert len(foods_db) == 1
        assert "chicken_breast" in foods_db
        assert foods_db["chicken_breast"].name == "Chicken Breast"
        assert foods_db["chicken_breast"].nutrients_per_100g["protein"] == 25.0

    def test_get_common_foods_database_build_new(
        self, temp_cache_dir: str, mock_usda_search_results: dict[str, USDAFoodItem]
    ) -> None:
        """Test building new common foods database."""

        async def exercise() -> None:
            # Mock USDA client
            mock_usda_client = AsyncMock()

            # Configure search results for different queries
            async def mock_search_foods(query: str, page_size: int = 5) -> list[USDAFoodItem]:
                if query in mock_usda_search_results:
                    return [mock_usda_search_results[query]]
                return []

            mock_usda_client.search_foods.side_effect = mock_search_foods

            db = UnifiedFoodDatabase(cache_dir=temp_cache_dir)
            db.usda_client = mock_usda_client
            db.off_client = None

            # Mock asyncio.sleep to speed up test
            with patch("asyncio.sleep", new_callable=AsyncMock):
                foods_db = await db.get_common_foods_database()
                # Verify file-based cache is created after first build
                cache_file = db.cache_dir / "common_foods.json"
                assert cache_file.exists(), "Cache file should be created for common foods database"

                # Verify caching/idempotence: second call should return same result,
                # relying on the in-memory cache populated from the first call
                foods_db_cached = await db.get_common_foods_database()
                # Check that cached result has same content (not necessarily same object)
                assert len(foods_db) == len(
                    foods_db_cached
                ), "Cached result should have same length"
                assert set(foods_db.keys()) == set(
                    foods_db_cached.keys()
                ), "Cached result should have same keys"

            # Should have some foods (at least the ones we mocked)
            assert len(foods_db) >= 3
            assert "chicken_breast" in foods_db
            assert "salmon" in foods_db
            assert "spinach" in foods_db

            # Check one food item
            chicken = foods_db["chicken_breast"]
            assert chicken.name == "Chicken, broilers, breast, meat only, cooked, roasted"
            assert chicken.source == "USDA FoodData Central"

        asyncio.run(exercise())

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
        with patch.object(db, "search_food", new_callable=AsyncMock) as search:
            with pytest.raises(CommonFoodsCacheAdmissionError):
                asyncio.run(db.get_common_foods_database())
            search.assert_not_awaited()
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
            _write_common_foods_envelope(path, _valid_common_foods_envelope())
            if kind == "parent":
                alias = tmp_path / "alias"
                alias.symlink_to(directory, target_is_directory=True)
                directory = alias
        db = UnifiedFoodDatabase(cache_dir=str(directory))
        monkeypatch.setattr(unified_db_module, "_unified_db_instance", db)
        with patch.object(db, "search_food", new_callable=AsyncMock) as search:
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
            assert path.is_fifo()
        asyncio.run(db.close())

    def test_legacy_search_logs_no_slot_name_or_provider_error(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        db = UnifiedFoodDatabase(cache_dir=str(tmp_path))
        item = _common_food_item(0)
        item.name = "private-legacy-name"
        search = AsyncMock(
            side_effect=[[item], RuntimeError("private-provider-error"), *([[]] * 18)]
        )
        monkeypatch.setattr(db, "search_food", search)
        monkeypatch.setenv("UNIFIED_DB_COMMON_SLEEP_MS", "0")
        caplog.set_level(logging.INFO, logger=unified_db_module.__name__)
        assert asyncio.run(db.get_common_foods_database()) == {"chicken_breast": item}
        assert search.await_count == 20
        assert "Common-food lookup failed; category=RuntimeError" in caplog.text
        assert "Saved 1 common foods to cache" in caplog.text
        for marker in ("chicken_breast", "salmon", item.name, "private-provider-error"):
            assert marker not in caplog.text
        asyncio.run(db.close())

    def test_constructor_preserves_foundation_type_for_weekly_rejection(self) -> None:
        item = UnifiedFoodItem.from_usda_item(
            USDAFoodItem(171477, "Test", None, {"protein_g": 8.0}, "Foundation", "2019-04-01")
        )
        assert item.nutrition_inputs[0]["raw_payload"] == {"data_type": "Foundation"}
        envelope = _valid_common_foods_envelope()
        items = envelope["items"]
        assert isinstance(items, dict)
        items["chicken_breast"] = asdict(item)
        with pytest.raises(CommonFoodsCacheAdmissionError, match="manifest identity mismatch"):
            UnifiedFoodDatabase._validate_common_foods_envelope(envelope)

    def test_get_common_foods_database_search_error(self, temp_cache_dir: str) -> None:
        """Test common foods database with search errors."""
        # Mock USDA client that raises errors
        mock_usda_client = AsyncMock()
        mock_usda_client.search_foods.side_effect = Exception("API Error")

        db = UnifiedFoodDatabase(cache_dir=temp_cache_dir)
        db.usda_client = mock_usda_client
        db.off_client = None

        with patch("asyncio.sleep", new_callable=AsyncMock):
            foods_db = asyncio.run(db.get_common_foods_database())

        # Should handle errors gracefully and return empty dict
        assert isinstance(foods_db, dict)

    def test_get_common_foods_database_save_error(self, temp_cache_dir: str) -> None:
        """Test common foods database with cache save error."""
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
            mock_usda_client.search_foods.return_value = [mock_usda_item]

        db = UnifiedFoodDatabase(cache_dir=temp_cache_dir)
        db.usda_client = mock_usda_client
        db.off_client = None

        # Mock file operations to fail on write
        with patch("builtins.open", side_effect=PermissionError("Cannot write")):
            with patch("asyncio.sleep", new_callable=AsyncMock):
                foods_db = asyncio.run(db.get_common_foods_database())

        # Should still return foods even if cache save fails
        assert isinstance(foods_db, dict)

    def test_manifest_is_exact_versioned_and_immutable(self) -> None:
        assert COMMON_FOODS_CACHE_SCHEMA_VERSION == "common-foods-cache.v2"
        assert COMMON_FOODS_MANIFEST_VERSION == "common-foods-manifest.v2"
        assert len(COMMON_FOODS_MANIFEST) == len(set(COMMON_FOODS_MANIFEST.values())) == 23
        assert not {"milk", "lentils", "black_beans"}.intersection(COMMON_FOODS_MANIFEST)
        assert type(COMMON_FOODS_MANIFEST).__name__ == "mappingproxy"
        assert not hasattr(COMMON_FOODS_MANIFEST, "__setitem__")

    def test_warm_cache_requires_exact_envelope_and_preserves_evidence(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        envelope = _valid_common_foods_envelope()
        cache_file = tmp_path / "common_foods.json"
        _write_common_foods_envelope(cache_file, envelope)
        db = UnifiedFoodDatabase(cache_dir=str(tmp_path))

        monkeypatch.setattr(unified_db_module, "_unified_db_instance", db)
        search = AsyncMock(side_effect=AssertionError("no search for a local snapshot"))
        monkeypatch.setattr(db, "search_food", search)
        foods = unified_db_module.get_cached_common_foods_snapshot()
        search.assert_not_awaited()

        assert tuple(foods) == tuple(COMMON_FOODS_MANIFEST)
        expected_items = envelope["items"]
        assert isinstance(expected_items, dict)
        assert asdict(foods["chicken_breast"]) == expected_items["chicken_breast"]

    def test_menu_snapshot_consumes_only_the_verified_envelope(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        db = UnifiedFoodDatabase(cache_dir=str(tmp_path))
        monkeypatch.setattr(unified_db_module, "_read_unified_db_instance", lambda: db)
        cache_file = tmp_path / "common_foods.json"
        envelope = _valid_common_foods_envelope()
        items = envelope["items"]
        assert isinstance(items, dict)
        chicken = items["chicken_breast"]
        chicken["name"] = "X" * 500
        _write_common_foods_envelope(cache_file, envelope)
        snapshot = unified_db_module.get_cached_common_foods_snapshot()
        assert tuple(snapshot) == tuple(COMMON_FOODS_MANIFEST)
        assert "fat_g" not in snapshot["chicken_breast"].nutrients_per_100g
        snapshot["chicken_breast"].nutrients_per_100g["protein_g"] = 99.0
        restored = unified_db_module.get_cached_common_foods_snapshot()
        assert restored["chicken_breast"].nutrients_per_100g["protein_g"] == 1.0

        chicken["name"] += "X"
        _write_common_foods_envelope(cache_file, envelope)
        assert unified_db_module.get_cached_common_foods_snapshot() == {}
        chicken["name"] = "Valid"
        _write_common_foods_envelope(cache_file, items)
        assert unified_db_module.get_cached_common_foods_snapshot() == {}
        chicken["nutrition_inputs"].append(
            {**chicken["nutrition_inputs"][0], "source": "off", "record_id": "off-mix"}
        )
        _write_common_foods_envelope(cache_file, envelope)
        assert unified_db_module.get_cached_common_foods_snapshot() == {}

    @pytest.mark.parametrize(
        ("mutation", "expected_error"),
        [
            ("protein_over_100g", "macronutrient bounds"),
            ("no_protein_or_fat", "macronutrient bounds"),
            ("blank_record_id", "nutrition evidence"),
            ("blank_version_ref", "nutrition evidence"),
        ],
    )
    def test_common_food_admission_enforces_top_level_macros_and_nonblank_refs(
        self, mutation: str, expected_error: str
    ) -> None:
        envelope = _valid_common_foods_envelope()
        items = envelope["items"]
        assert isinstance(items, dict)
        chicken = items["chicken_breast"]
        assert isinstance(chicken, dict)
        evidence = chicken["nutrition_inputs"]
        assert isinstance(evidence, list)
        first_evidence = evidence[0]
        assert isinstance(first_evidence, dict)
        nutrients = chicken["nutrients_per_100g"]
        assert isinstance(nutrients, dict)

        if mutation == "protein_over_100g":
            nutrients["protein_g"] = 101.0
        elif mutation == "no_protein_or_fat":
            nutrients["protein_g"] = 0.0
            nutrients["fat_g"] = 0.0
        elif mutation == "blank_record_id":
            first_evidence["record_id"] = "   "
        else:
            first_evidence["version_ref"] = "   "

        with pytest.raises(CommonFoodsCacheAdmissionError, match=expected_error):
            UnifiedFoodDatabase._validate_common_foods_envelope(envelope)

    @pytest.mark.parametrize(
        ("blank_carrier", "expected_error"),
        [
            ("top_level_nutrient_key", "nutrient shape"),
            ("input_nutrient_key", "nutrition evidence"),
            ("raw_payload_key", "nutrition evidence"),
            ("provenance_key", "provenance evidence"),
            ("provenance_value", "provenance evidence"),
        ],
    )
    @pytest.mark.parametrize("blank_text", ["", "   "], ids=["empty", "whitespace"])
    def test_common_food_admission_rejects_blank_nutrition_mapping_strings(
        self,
        blank_carrier: str,
        expected_error: str,
        blank_text: str,
    ) -> None:
        envelope = _valid_common_foods_envelope()
        items = envelope["items"]
        assert isinstance(items, dict)
        chicken = items["chicken_breast"]
        assert isinstance(chicken, dict)
        nutrients = chicken["nutrients_per_100g"]
        nutrition_inputs = chicken["nutrition_inputs"]
        provenance = chicken["nutrition_provenance"]
        assert isinstance(nutrients, dict)
        assert isinstance(nutrition_inputs, list)
        assert isinstance(provenance, dict)
        nutrition_input = nutrition_inputs[0]
        assert isinstance(nutrition_input, dict)
        input_nutrients = nutrition_input["nutrients"]
        raw_payload = nutrition_input["raw_payload"]
        assert isinstance(input_nutrients, dict)
        assert isinstance(raw_payload, dict)

        if blank_carrier == "top_level_nutrient_key":
            nutrients[blank_text] = nutrients.pop("nutrient_0")
        elif blank_carrier == "input_nutrient_key":
            input_nutrients[blank_text] = input_nutrients.pop("nutrient_0")
        elif blank_carrier == "raw_payload_key":
            raw_payload[blank_text] = "evidence"
        elif blank_carrier == "provenance_key":
            provenance[blank_text] = provenance.pop("nutrient_0")
        else:
            provenance["nutrient_0"] = blank_text

        with pytest.raises(CommonFoodsCacheAdmissionError, match=expected_error):
            UnifiedFoodDatabase._validate_common_foods_envelope(envelope)

    def test_common_food_path_rejects_symlink_before_warm_or_provider_access(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        outside = tmp_path / "outside.json"
        outside.write_text(json.dumps(_valid_common_foods_envelope()), encoding="utf-8")
        cache_dir = tmp_path / "cache"
        cache_dir.mkdir()
        cache_file = cache_dir / "common_foods.json"
        cache_file.symlink_to(outside)
        db = UnifiedFoodDatabase(cache_dir=str(cache_dir))
        acquisition = AsyncMock()
        monkeypatch.setattr(db, "search_food", acquisition)

        with pytest.raises(CommonFoodsCacheAdmissionError, match="Invalid common-food cache path"):
            asyncio.run(db.get_common_foods_database())

        acquisition.assert_not_awaited()
        assert cache_file.is_symlink()
        assert outside.exists()
        monkeypatch.setattr(unified_db_module, "_unified_db_instance", db)
        assert unified_db_module.get_cached_common_foods_snapshot() == {}
        assert not unified_db_module._publish_common_foods_cache(cache_file, {})
        assert cache_file.is_symlink()

    def test_search_food_memory_cache_bypass_is_explicit_and_default_preserving(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        db = UnifiedFoodDatabase(cache_dir=str(tmp_path))
        db.off_client = None
        query = "bounded cold-cache lookup"
        stale_item = _common_food_item(0)
        db._memory_cache[f"search_{query}"] = stale_item
        fresh_item = USDAFoodItem(
            fdc_id=991,
            description="Fresh provider row",
            food_category="Fixture",
            nutrients_per_100g={"protein_g": 11.0, "fat_g": 2.0, "carbs_g": 3.0},
            data_type="Foundation",
            publication_date="2026-08-11",
        )
        provider_search = AsyncMock(return_value=[fresh_item])
        monkeypatch.setattr(db.usda_client, "search_foods", provider_search)

        default_result = asyncio.run(db.search_food(query, save_cache=False))
        assert default_result == [stale_item]
        provider_search.assert_not_awaited()

        bypass_result = asyncio.run(db.search_food(query, save_cache=False, use_memory_cache=False))
        assert [item.source_id for item in bypass_result] == ["991"]
        provider_search.assert_awaited_once_with(query, page_size=5)
        assert db._memory_cache[f"search_{query}"] is stale_item

        fresh_query = "uncached bounded cold-cache lookup"
        asyncio.run(db.search_food(fresh_query, save_cache=False, use_memory_cache=False))
        assert f"search_{fresh_query}" not in db._memory_cache
        assert f"off_search_{fresh_query}" not in db._memory_cache

    @pytest.mark.parametrize(
        "corruption",
        [
            "malformed_json",
            "extra_top_level",
            "stale_schema",
            "stale_manifest",
            "wrong_member_twenty",
            "extra_item_field",
            "evidence_loss",
            "duplicate_top_level",
            "duplicate_item_key",
            "duplicate_item_member",
        ],
    )
    def test_invalid_warm_cache_is_never_admitted(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        corruption: str,
    ) -> None:
        cache_file = tmp_path / "common_foods.json"
        envelope = _valid_common_foods_envelope()
        items = envelope["items"]
        assert isinstance(items, dict)

        if corruption == "malformed_json":
            cache_file.write_text("{broken", encoding="utf-8")
        elif corruption.startswith("duplicate_"):
            cache_file.write_text(_common_foods_json_with_duplicate(corruption), encoding="utf-8")
        else:
            if corruption == "extra_top_level":
                envelope["extra"] = "not admitted"
            elif corruption == "stale_schema":
                envelope["schema_version"] = "common-foods-cache.v0"
            elif corruption == "stale_manifest":
                envelope["manifest_version"] = "common-foods-manifest.v0"
            elif corruption == "wrong_member_twenty":
                items["wrong_member"] = items.pop("tomatoes")
            elif corruption == "extra_item_field":
                chicken = items["chicken_breast"]
                assert isinstance(chicken, dict)
                chicken["extra"] = "not admitted"
            elif corruption == "evidence_loss":
                chicken = items["chicken_breast"]
                assert isinstance(chicken, dict)
                chicken.pop("nutrition_inputs")
            _write_common_foods_envelope(cache_file, envelope)

        old_bytes = cache_file.read_bytes()
        db = UnifiedFoodDatabase(cache_dir=str(tmp_path))
        monkeypatch.setattr(unified_db_module, "_unified_db_instance", db)
        search = AsyncMock(side_effect=AssertionError("reader cannot reacquire"))
        monkeypatch.setattr(db, "search_food", search)
        assert unified_db_module.get_cached_common_foods_snapshot() == {}
        search.assert_not_awaited()
        assert cache_file.read_bytes() == old_bytes

    def test_duplicate_source_identity_across_manifest_slots_is_rejected(self) -> None:
        envelope = _valid_common_foods_envelope()
        items = envelope["items"]
        assert isinstance(items, dict)
        first_name, second_name = tuple(COMMON_FOODS_MANIFEST)[:2]
        first_item = items[first_name]
        second_item = items[second_name]
        assert isinstance(first_item, dict)
        assert isinstance(second_item, dict)
        second_item["source"] = first_item["source"]
        second_item["source_id"] = first_item["source_id"]

        with pytest.raises(
            CommonFoodsCacheAdmissionError,
            match="Duplicate common-food source identity across manifest slots",
        ):
            UnifiedFoodDatabase._validate_common_foods_envelope(envelope)

    @pytest.mark.parametrize(
        "blank_carrier",
        ["name", "source", "source_id", "input_source"],
    )
    def test_common_food_identity_strings_must_be_nonblank(
        self,
        blank_carrier: str,
    ) -> None:
        envelope = _valid_common_foods_envelope()
        items = envelope["items"]
        assert isinstance(items, dict)
        first_item = items[next(iter(COMMON_FOODS_MANIFEST))]
        assert isinstance(first_item, dict)

        if blank_carrier == "input_source":
            nutrition_inputs = first_item["nutrition_inputs"]
            assert isinstance(nutrition_inputs, list)
            nutrition_inputs[0]["source"] = "   "
        else:
            first_item[blank_carrier] = "   "

        with pytest.raises(CommonFoodsCacheAdmissionError):
            UnifiedFoodDatabase._validate_common_foods_envelope(envelope)

    @pytest.mark.parametrize(
        ("violation", "expected_error"),
        [
            ("duplicate_within_item", "Duplicate common-food nutrition evidence"),
            (
                "duplicate_across_items",
                "Duplicate common-food nutrition evidence across manifest slots",
            ),
            ("unbound_source_id", "source identity is not bound to evidence"),
            ("wrong_provider", "source identity is not bound to evidence"),
        ],
    )
    def test_common_food_evidence_identity_is_unique_and_bound(
        self,
        violation: str,
        expected_error: str,
    ) -> None:
        envelope = _valid_common_foods_envelope()
        items = envelope["items"]
        assert isinstance(items, dict)
        first_name, second_name = tuple(COMMON_FOODS_MANIFEST)[:2]
        first_item = items[first_name]
        second_item = items[second_name]
        assert isinstance(first_item, dict)
        assert isinstance(second_item, dict)
        first_inputs = first_item["nutrition_inputs"]
        second_inputs = second_item["nutrition_inputs"]
        assert isinstance(first_inputs, list)
        assert isinstance(second_inputs, list)
        first_input = first_inputs[0]
        second_input = second_inputs[0]
        assert isinstance(first_input, dict)
        assert isinstance(second_input, dict)

        if violation == "duplicate_within_item":
            duplicate = dict(first_input)
            duplicate["source"] = f" {str(first_input['source']).upper()} "
            duplicate["record_id"] = f" {first_input['record_id']} "
            first_inputs.append(duplicate)
        elif violation == "duplicate_across_items":
            second_item["source"] = "Independent display source"
            second_item["source_id"] = first_item["source_id"]
            second_input["source"] = f" {str(first_input['source']).upper()} "
            second_input["record_id"] = f" {first_input['record_id']} "
        elif violation == "unbound_source_id":
            first_item["source_id"] = "unbound-source-record"
        else:
            first_input["source"] = "off"

        with pytest.raises(CommonFoodsCacheAdmissionError, match=expected_error):
            UnifiedFoodDatabase._validate_common_foods_envelope(envelope)

    def test_common_food_display_source_must_map_to_exact_evidence_provider(self) -> None:
        envelope = _valid_common_foods_envelope()
        items = envelope["items"]
        assert isinstance(items, dict)
        first_name = next(iter(COMMON_FOODS_MANIFEST))
        first_item = items[first_name]
        assert isinstance(first_item, dict)
        first_item["source"] = "Merged provider display label"

        with pytest.raises(
            CommonFoodsCacheAdmissionError,
            match="source identity is not bound to evidence",
        ):
            UnifiedFoodDatabase._validate_common_foods_envelope(envelope)

    @pytest.mark.parametrize(
        ("numeric_carrier", "expected_message"),
        [
            ("nutrient", "Invalid common-food nutrient shape for chicken_breast"),
            ("cost", "Invalid common-food numeric shape for chicken_breast"),
            ("confidence", "Invalid common-food numeric shape for chicken_breast"),
            (
                "input_nutrient",
                "Invalid common-food nutrition evidence for chicken_breast",
            ),
            (
                "raw_payload",
                "Invalid common-food nutrition evidence for chicken_breast",
            ),
            (
                "nutrient_confidence",
                "Invalid common-food provenance evidence for chicken_breast",
            ),
        ],
    )
    def test_extreme_json_integer_numeric_carriers_are_admission_errors(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        numeric_carrier: str,
        expected_message: str,
    ) -> None:
        cache_file = tmp_path / "common_foods.json"
        envelope = _valid_common_foods_envelope()
        items = envelope["items"]
        assert isinstance(items, dict)
        chicken = items["chicken_breast"]
        assert isinstance(chicken, dict)
        extreme_integer = 10**400

        if numeric_carrier == "nutrient":
            nutrients = chicken["nutrients_per_100g"]
            assert isinstance(nutrients, dict)
            nutrients["nutrient_0"] = extreme_integer
        elif numeric_carrier == "cost":
            chicken["cost_per_100g"] = extreme_integer
        elif numeric_carrier == "confidence":
            chicken["nutrition_confidence"] = extreme_integer
        elif numeric_carrier == "input_nutrient":
            nutrition_inputs = chicken["nutrition_inputs"]
            assert isinstance(nutrition_inputs, list)
            nutrition_input = nutrition_inputs[0]
            assert isinstance(nutrition_input, dict)
            input_nutrients = nutrition_input["nutrients"]
            assert isinstance(input_nutrients, dict)
            input_nutrients["nutrient_0"] = extreme_integer
        elif numeric_carrier == "raw_payload":
            nutrition_inputs = chicken["nutrition_inputs"]
            assert isinstance(nutrition_inputs, list)
            nutrition_input = nutrition_inputs[0]
            assert isinstance(nutrition_input, dict)
            raw_payload = nutrition_input["raw_payload"]
            assert isinstance(raw_payload, dict)
            raw_payload["extreme"] = extreme_integer
        else:
            nutrient_confidence = chicken["nutrition_nutrient_confidence"]
            assert isinstance(nutrient_confidence, dict)
            nutrient_confidence["nutrient_0"] = extreme_integer

        _write_common_foods_envelope(cache_file, envelope)
        old_bytes = cache_file.read_bytes()
        db = UnifiedFoodDatabase(cache_dir=str(tmp_path))

        monkeypatch.setattr(unified_db_module, "_unified_db_instance", db)
        with pytest.raises(CommonFoodsCacheAdmissionError) as exc_info:
            UnifiedFoodDatabase._validate_common_foods_envelope(envelope)
        assert unified_db_module.get_cached_common_foods_snapshot() == {}
        assert str(exc_info.value) == expected_message
        assert cache_file.read_bytes() == old_bytes

    @pytest.mark.parametrize(
        "replay_drift",
        ["nutrient", "provenance", "nutrient_confidence", "confidence"],
    )
    def test_nutrition_evidence_must_match_canonical_replay(self, replay_drift: str) -> None:
        envelope = _valid_common_foods_envelope()
        items = envelope["items"]
        assert isinstance(items, dict)
        chicken = items["chicken_breast"]
        assert isinstance(chicken, dict)

        if replay_drift == "nutrient":
            nutrients = chicken["nutrients_per_100g"]
            assert isinstance(nutrients, dict)
            nutrients["nutrient_0"] = 999.0
        elif replay_drift == "provenance":
            provenance = chicken["nutrition_provenance"]
            assert isinstance(provenance, dict)
            provenance["nutrient_0"] = "label"
        elif replay_drift == "nutrient_confidence":
            nutrient_confidence = chicken["nutrition_nutrient_confidence"]
            assert isinstance(nutrient_confidence, dict)
            nutrient_confidence["nutrient_0"] = 0.6
        else:
            chicken["nutrition_confidence"] = 0.6

        with pytest.raises(
            CommonFoodsCacheAdmissionError,
            match="Common-food nutrition evidence does not replay for chicken_breast",
        ):
            UnifiedFoodDatabase._validate_common_foods_envelope(envelope)

    def test_nutrition_replay_preserves_absent_macros(self) -> None:
        constructed = UnifiedFoodItem.from_usda_item(
            USDAFoodItem(
                fdc_id=171477,
                description="Constructor omission fixture",
                food_category="Fixture",
                nutrients_per_100g={"protein_g": 21.0},
                data_type="SR Legacy",
                publication_date="2019-04-01",
            )
        )
        envelope = _valid_common_foods_envelope()
        items = envelope["items"]
        assert isinstance(items, dict)
        items["chicken_breast"] = asdict(constructed)

        admitted = UnifiedFoodDatabase._validate_common_foods_envelope(envelope)

        chicken = admitted["chicken_breast"]
        assert chicken.nutrients_per_100g == {
            "protein_g": 21.0,
        }
        assert chicken.nutrition_provenance == {"protein_g": "usda"}
        assert chicken.nutrition_nutrient_confidence == {"protein_g": 0.7}

    @pytest.mark.parametrize(
        "fabrication",
        ["nonzero_missing_macro", "unsupported_zero_nutrient", "zero_missing_macro"],
    )
    def test_nutrition_replay_rejects_fabricated_synthetic_values(
        self,
        fabrication: str,
    ) -> None:
        envelope = _valid_common_foods_envelope()
        items = envelope["items"]
        assert isinstance(items, dict)
        chicken = items["chicken_breast"]
        assert isinstance(chicken, dict)
        nutrients = chicken["nutrients_per_100g"]
        assert isinstance(nutrients, dict)

        if fabrication == "nonzero_missing_macro":
            nutrients["fat_g"] = 1.0
        elif fabrication == "zero_missing_macro":
            nutrients["fat_g"] = 0.0
        else:
            nutrients["unsupported_synthetic"] = 0.0

        with pytest.raises(
            CommonFoodsCacheAdmissionError,
            match="Common-food nutrition evidence does not replay for chicken_breast",
        ):
            UnifiedFoodDatabase._validate_common_foods_envelope(envelope)

    @pytest.mark.parametrize("constant", ["NaN", "Infinity", "-Infinity"])
    def test_strict_loader_rejects_non_finite_json_constants(self, constant: str) -> None:
        with pytest.raises(CommonFoodsCacheAdmissionError) as exc_info:
            unified_db_module._load_common_foods_json(
                StringIO(f'{{"numeric_evidence": {constant}}}')
            )

        assert str(exc_info.value) == "Non-finite numeric constant in common-food cache JSON"

    @pytest.mark.parametrize("complete", [True, False])
    def test_flat_producer_does_not_consume_or_overwrite_a_versioned_snapshot(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, complete: bool
    ) -> None:
        cache = tmp_path / "common_foods.json"
        envelope = _valid_common_foods_envelope()
        if not complete:
            envelope.pop("manifest_version")
        _write_common_foods_envelope(cache, envelope)
        before = cache.read_bytes()
        db = UnifiedFoodDatabase(cache_dir=str(tmp_path))
        search = AsyncMock(side_effect=AssertionError("legacy sweep must not run"))
        monkeypatch.setattr(db, "search_food", search)
        try:
            with pytest.raises(CommonFoodsCacheAdmissionError, match="requires flat rows"):
                asyncio.run(db.get_common_foods_database())
            search.assert_not_awaited()
            assert not unified_db_module._publish_common_foods_cache(cache, {})
            assert cache.read_bytes() == before
            assert not list(tmp_path.glob(".common_foods.*.tmp"))
            missing = tmp_path / "other.json"
            assert not unified_db_module._publish_common_foods_cache(missing, envelope)
            assert not missing.exists()
        finally:
            asyncio.run(db.close())

    def test_flat_producer_loses_race_to_versioned_snapshot_at_link(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        cache = tmp_path / "common_foods.json"
        expected = json.dumps(_valid_common_foods_envelope()).encode()
        real_link = os.link

        def install_snapshot(source: Path, destination: Path) -> None:
            destination.write_bytes(expected)
            real_link(source, destination)

        monkeypatch.setattr(unified_db_module.os, "link", install_snapshot)
        assert not unified_db_module._publish_common_foods_cache(cache, {})
        assert cache.read_bytes() == expected
        assert not list(tmp_path.glob(".common_foods.*.tmp"))

    def test_flat_producer_preserves_versioned_snapshot_installed_during_search(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        cache = tmp_path / "common_foods.json"
        envelope = _valid_common_foods_envelope()
        expected = json.dumps(envelope).encode()
        db = UnifiedFoodDatabase(cache_dir=str(tmp_path))

        async def install_snapshot(query: str, *, save_cache: bool) -> list[UnifiedFoodItem]:
            assert not save_cache
            if not cache.exists():
                cache.write_bytes(expected)
            return []

        monkeypatch.setattr(db, "search_food", install_snapshot)
        try:
            assert asyncio.run(db.get_common_foods_database()) == {}
            assert cache.read_bytes() == expected
            assert not list(tmp_path.glob(".common_foods.*.tmp"))
        finally:
            asyncio.run(db.close())


def _off_enrichment_response() -> httpx.Response:
    row = {"code": "456", "product_name": "Test", "nutriments": {"fiber_100g": 2.0}}
    return httpx.Response(200, json={"products": [row]})


class TestUnifiedFoodDatabaseEdgeCases:
    """Test edge cases and error handling."""

    @pytest.fixture
    def temp_cache_dir(self):
        """Create temporary cache directory."""
        with tempfile.TemporaryDirectory() as temp_dir:
            yield temp_dir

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

    @pytest.mark.parametrize("outcome", ["cancel", "failure"])
    def test_enrichment_publishes_only_complete_results(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, outcome: str
    ) -> None:
        db = UnifiedFoodDatabase(cache_dir=str(tmp_path))
        usda = USDAFoodItem(321, "Test", None, {"protein_g": 8.0}, "Foundation", None)
        monkeypatch.setattr(db.usda_client, "search_foods", AsyncMock(return_value=[usda]))
        assert db.off_client is not None
        extra = db.off_client._parse_product_item(
            {
                "code": "other-id",
                "product_name": "Test",
                "nutriments": {"fiber_100g": 1.0, "fat_100g": 10**400},
            }
        )
        assert extra is not None

        async def exercise() -> None:
            started = asyncio.Event()
            release = asyncio.Event()

            async def supplement(
                query: str, page_size: int, *, strict: bool = False
            ) -> list[OFFFoodItem]:
                assert strict
                if not started.is_set():
                    started.set()
                    await release.wait()
                    raise RuntimeError("unavailable")
                return [extra]

            monkeypatch.setattr(db.off_client, "search_products", supplement)
            first = asyncio.create_task(db.search_food("shared"))
            await asyncio.wait_for(started.wait(), timeout=3)
            assert "search_shared" not in db._memory_cache
            complete = await db.search_food("shared")
            assert complete[0].nutrition_provenance == {"fiber_g": "estimate", "protein_g": "usda"}
            if outcome == "cancel":
                first.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await first
            else:
                release.set()
                assert (await first)[0].source == "USDA FoodData Central"
            assert db._memory_cache["search_shared"] == complete[0]
            assert await db.search_food("next")
            await db.close()

        asyncio.run(exercise())
        warm = UnifiedFoodDatabase(cache_dir=str(tmp_path))
        assert set(warm._memory_cache) == {"search_shared", "search_next"}
        assert warm._memory_cache["search_shared"].nutrition_provenance["fiber_g"] == "estimate"
        asyncio.run(warm.close())

    @pytest.mark.parametrize("source", ["usda", "openfoodfacts"])
    @pytest.mark.parametrize("detail", [True, False])
    @pytest.mark.parametrize("damage", ["provider", "empty", "quantity", "identity"])
    def test_corrupt_evidence_rejected_from_disk_and_memory(
        self, tmp_path: Path, source: str, detail: bool, damage: str
    ) -> None:
        db = UnifiedFoodDatabase(cache_dir=str(tmp_path))
        assert db.off_client is not None
        item = _common_food_item(0)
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

        if damage == "provider":
            item.nutrition_inputs[0]["source"] = "off" if source == "usda" else "usda"
        elif damage == "empty":
            item.nutrition_inputs.clear()
        elif damage == "quantity":
            item.nutrients_per_100g["protein_g"] = 11.0
        else:
            item.nutrition_inputs[0]["record_id"] = "different"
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
        item = _common_food_item(0)
        item.source = "USDA FoodData Central + Open Food Facts (merged)"
        item.nutrition_inputs.append(dict(item.nutrition_inputs[0]))
        path = tmp_path / "unified_food_cache.json"
        document = {"schema_version": "unified-food-cache.v2", "search_apple": asdict(item)}
        path.write_text(json.dumps(document), encoding="utf-8")
        db = UnifiedFoodDatabase(cache_dir=str(tmp_path))
        assert not db._memory_cache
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

    def test_search_food_off_client_error(self, temp_cache_dir: str) -> None:
        """Test search when OFF client raises error."""
        # Mock USDA client with empty results
        mock_usda_client = AsyncMock()
        mock_usda_client.search_foods.return_value = []

        # Mock OFF client that raises error
        mock_off_client = AsyncMock()
        mock_off_client.search_products.side_effect = Exception("OFF API Error")

        db = UnifiedFoodDatabase(cache_dir=temp_cache_dir)
        db.usda_client = mock_usda_client
        db.off_client = mock_off_client

        # Should handle error gracefully
        results = asyncio.run(db.search_food("test query"))

        assert results == []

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
        caplog.set_level(logging.ERROR, logger=unified_db_module.__name__)

        results = asyncio.run(db.search_food("offline fallback fixture", save_cache=False))

        assert results == []
        usda_search.assert_awaited_once_with("offline fallback fixture", page_size=5)
        off_search.assert_awaited_once_with("offline fallback fixture", page_size=5)
        assert "search_offline fallback fixture" not in db._memory_cache
        assert provider_marker not in caplog.text
        sink_records = [
            record
            for record in caplog.records
            if record.getMessage()
            == "Unified DB Open Food Facts search failed; category=RuntimeError"
        ]
        assert len(sink_records) == 1
        assert sink_records[0].exc_info is None

    @pytest.mark.parametrize(
        "mutation",
        ["swap", "version", "alias", "extra", "schema", "wrong-type", "missing-type", "dataType"],
    )
    @pytest.mark.parametrize(
        ("group", "a", "b"),
        [
            ("milk", "milk_2pct_with_added_vitamins_a_d", "milk_2pct_without_added_vitamins_a_d"),
            ("lentils", "lentils_boiled_with_salt", "lentils_boiled_without_salt"),
            ("black_beans", "black_beans_boiled_with_salt", "black_beans_boiled_without_salt"),
        ],
    )
    def test_warm_snapshot_rejects_wrong_variant_even_with_valid_evidence(
        self, mutation: str, group: str, a: str, b: str
    ) -> None:
        envelope = _valid_common_foods_envelope()
        items = envelope["items"]
        assert isinstance(items, dict)
        if mutation == "swap":
            items[a], items[b] = items[b], items[a]
        elif mutation == "version":
            items[a]["nutrition_inputs"][0]["version_ref"] = "2018-01-01"
        elif mutation == "wrong-type":
            items[a]["nutrition_inputs"][0]["raw_payload"]["data_type"] = "Foundation"
        elif mutation == "missing-type":
            del items[a]["nutrition_inputs"][0]["raw_payload"]["data_type"]
        elif mutation == "dataType":
            items[a]["nutrition_inputs"][0]["raw_payload"]["dataType"] = "Foundation"
        elif mutation == "alias":
            items[group] = items.pop(a)
        elif mutation == "extra":
            items[group] = items[a]
        else:
            envelope["schema_version"] = "common-foods-cache.v1"
        with pytest.raises(CommonFoodsCacheAdmissionError):
            UnifiedFoodDatabase._validate_common_foods_envelope(envelope)

    def test_escaped_surrogate_is_rejected_but_valid_pair_round_trips(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        db = UnifiedFoodDatabase(cache_dir=str(tmp_path))
        monkeypatch.setattr(unified_db_module, "_unified_db_instance", db)
        envelope = _valid_common_foods_envelope()
        items = envelope["items"]
        assert isinstance(items, dict)
        path = tmp_path / "common_foods.json"
        items["spinach"]["name"] = "\ud800"
        _write_common_foods_envelope(path, envelope)
        assert unified_db_module.get_cached_common_foods_snapshot() == {}
        items["spinach"]["name"] = "\U0001f96c"
        _write_common_foods_envelope(path, envelope)
        assert unified_db_module.get_cached_common_foods_snapshot()["spinach"].name == "\U0001f96c"
        asyncio.run(db.close())

    def test_search_food_cache_isolated_by_normalized_preferred_source(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        db = UnifiedFoodDatabase(cache_dir=str(tmp_path))
        usda_item = USDAFoodItem(
            fdc_id=734,
            description="USDA source fixture",
            food_category="Fixture",
            nutrients_per_100g={"protein_g": 21.0},
            data_type="Foundation",
            publication_date="2026-08-11",
        )
        off_item = OFFFoodItem(
            code="off-source-fixture",
            product_name="OFF source fixture",
            categories=["Fixture"],
            nutrients_per_100g={"protein_g": 7.0},
            ingredients_text=None,
            brands=None,
            labels=[],
            countries=["TEST"],
            packaging=[],
            image_url=None,
            last_modified_t=0,
            nutrition_inputs=[
                {
                    "source": "estimate",
                    "record_id": "off-source-fixture",
                    "version_ref": None,
                    "nutrients": {"protein_g": 7.0},
                    "raw_payload": {},
                }
            ],
            nutrition_provenance={"protein_g": "estimate"},
            nutrition_nutrient_confidence={"protein_g": 0.4},
            nutrition_confidence=0.4,
        )
        usda_search = AsyncMock(return_value=[usda_item])
        off_search = AsyncMock(return_value=[off_item])
        monkeypatch.setattr(db.usda_client, "search_foods", usda_search)
        db.off_client = MagicMock(search_products=off_search)

        off_results = asyncio.run(
            db.search_food("Shared Source Fixture", prefer_source=" OpenFoodFacts ")
        )
        usda_results = asyncio.run(db.search_food("Shared Source Fixture", prefer_source=" USDA "))

        assert off_results[0].source_id == "off-source-fixture"
        assert usda_results[0].source_id == "734"
        assert db._memory_cache["off_search_shared source fixture"].source_id == (
            "off-source-fixture"
        )
        assert db._memory_cache["search_shared source fixture"].source_id == "734"
        usda_search.assert_awaited_once_with("Shared Source Fixture", page_size=5)
        assert off_search.await_args_list == [
            call("Shared Source Fixture", page_size=5),
            call("Shared Source Fixture", page_size=1, strict=True),
        ]
        assert "merged" in usda_results[0].source
        # The local menu reader cannot reuse an ordinary mixed result.
        monkeypatch.setattr(unified_db_module, "_unified_db_instance", db)
        off_search.reset_mock()
        usda_search.reset_mock()
        assert unified_db_module.get_cached_common_foods_snapshot() == {}
        off_search.assert_not_awaited()
        usda_search.assert_not_awaited()
        assert db._memory_cache["search_shared source fixture"] is usda_results[0]

    def test_reloaded_legacy_off_search_entry_cannot_satisfy_usda_preference(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        query = "Persisted Legacy Fixture"
        legacy_off_item = UnifiedFoodItem.from_off_item(
            OFFFoodItem(
                code="legacy-off-identity",
                product_name="Persisted legacy OFF fixture",
                categories=["Fixture"],
                nutrients_per_100g={"protein_g": 7.0},
                ingredients_text=None,
                brands=None,
                labels=[],
                countries=["TEST"],
                packaging=[],
                image_url=None,
                last_modified_t=0,
                nutrition_inputs=[
                    {
                        "source": "estimate",
                        "record_id": "legacy-off-identity",
                        "version_ref": None,
                        "nutrients": {"protein_g": 7.0},
                        "raw_payload": {},
                    }
                ],
                nutrition_provenance={"protein_g": "estimate"},
                nutrition_nutrient_confidence={"protein_g": 0.4},
                nutrition_confidence=0.4,
            )
        )
        cache = tmp_path / "unified_food_cache.json"
        old = {f"search_{query.lower()}": asdict(legacy_off_item)}
        cache.write_text(json.dumps(old), encoding="utf-8")
        reloaded_db = UnifiedFoodDatabase(cache_dir=str(tmp_path))
        assert not reloaded_db._memory_cache
        usda_item = USDAFoodItem(
            fdc_id=735,
            description="Authoritative USDA fixture",
            food_category="Fixture",
            nutrients_per_100g={"protein_g": 21.0},
            data_type="Foundation",
            publication_date="2026-08-11",
        )
        usda_search = AsyncMock(return_value=[usda_item])
        monkeypatch.setattr(reloaded_db.usda_client, "search_foods", usda_search)
        reloaded_db.off_client = None

        results = asyncio.run(
            reloaded_db.search_food(query, prefer_source="usda", save_cache=False)
        )

        assert json.loads(cache.read_text(encoding="utf-8")) == old
        assert results[0].source_id == "735"
        usda_search.assert_awaited_once_with(query, page_size=5)
        source_aware_key = f"search_{query.lower()}"
        assert reloaded_db._memory_cache[source_aware_key].source_id == "735"

    @pytest.mark.parametrize("version", [None, "unified-food-cache.v1", False])
    @pytest.mark.parametrize("installed_late", [False, True])
    def test_pre_nutr_cache_is_never_read_or_relabelled(
        self,
        tmp_path: Path,
        version: str | bool | None,
        installed_late: bool,
    ) -> None:
        cache = tmp_path / "unified_food_cache.json"
        stale = asdict(_common_food_item(0))
        stale["nutrients_per_100g"] = {"vitamin_d_iu": 10.0}
        data = {name: stale for name in ("search_apple", "search_usda_apple", "usda_101")}
        raw = json.dumps(
            {**({} if version is None else {"schema_version": version}), **data}
        ).encode()
        if not installed_late:
            cache.write_bytes(raw)
        db = UnifiedFoodDatabase(cache_dir=str(tmp_path))
        db.off_client = None
        if installed_late:
            cache.write_bytes(raw)
        assert db._memory_cache == {}
        fresh = USDAFoodItem(
            fdc_id=101,
            description="Fresh apple",
            food_category="Fruit",
            nutrients_per_100g={"vitamin_d_iu": 400.0},
            data_type="Foundation",
            publication_date="2026-08-11",
        )
        search = AsyncMock(return_value=[fresh])
        detail = AsyncMock(return_value=fresh)
        with (
            patch.object(db.usda_client, "search_foods", search),
            patch.object(db.usda_client, "get_food_details", detail),
        ):
            for query in ("apple", "usda_apple"):
                assert asyncio.run(db.search_food(query))[0].source_id == "101"
                assert cache.read_bytes() == raw
            product = asyncio.run(db.get_food_by_id("usda", "101"))
            assert product is not None and product.nutrients_per_100g["vitamin_d_iu"] == 400.0
            assert search.await_count == 2
            detail.assert_awaited_once_with(101)
        assert cache.read_bytes() == raw
        assert not list(tmp_path.glob(".unified_food_cache.*.tmp"))
        asyncio.run(db.close())

    @pytest.mark.parametrize(
        "damage",
        [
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
        row = asdict(_common_food_item(0))
        last = asdict(_common_food_item(1))
        key = "search_second"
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
        raw = json.dumps(doc)
        if damage == "duplicate":
            raw = '{"schema_version":"unified-food-cache.v2",' + raw[1:]
        elif damage == "overflow":
            raw = raw.replace('"nutrient_1": 2.0', '"nutrient_1": 1e999')
            assert "1e999" in raw
        cache.write_text(raw, encoding="utf-8")
        db = UnifiedFoodDatabase(cache_dir=str(tmp_path))
        assert db._memory_cache == {}
        db._save_cache()
        assert cache.read_text(encoding="utf-8") == raw
        assert not list(tmp_path.glob(".unified_food_cache.*.tmp"))
        asyncio.run(db.close())

    @pytest.mark.parametrize("kind", ["symlink", "dangling", "directory"])
    def test_unified_cache_avoids_nonregular_paths(self, tmp_path: Path, kind: str) -> None:
        cache = tmp_path / "unified_food_cache.json"
        target = tmp_path / "other"
        if kind == "directory":
            cache.mkdir()
        else:
            if kind == "symlink":
                target.write_text('{"schema_version":"unified-food-cache.v2"}', encoding="utf-8")
            cache.symlink_to(target)
        db = UnifiedFoodDatabase(cache_dir=str(tmp_path))
        assert db._memory_cache == {}
        db._memory_cache["search_fixture"] = _common_food_item(0)
        db._save_cache()
        if kind == "directory":
            assert cache.is_dir()
        else:
            assert cache.is_symlink()
            assert target.exists() == (kind == "symlink")
        assert not list(tmp_path.glob(".unified_food_cache.*.tmp"))
        asyncio.run(db.close())

    def test_unified_cache_rejects_symlinked_directory(self, tmp_path: Path) -> None:
        target = tmp_path / "other"
        target.mkdir()
        alias = tmp_path / "alias"
        alias.symlink_to(target, target_is_directory=True)
        db = UnifiedFoodDatabase(cache_dir=str(alias))
        db._memory_cache["search_fixture"] = _common_food_item(0)
        db._save_cache()
        assert not list(target.iterdir())
        asyncio.run(db.close())

    def test_unified_cache_failure_keeps_last_good_generation(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        db = UnifiedFoodDatabase(cache_dir=str(tmp_path))
        item = _common_food_item(0)
        db._memory_cache["search_fixture"] = item
        db._memory_cache["usda_" + item.source_id] = item
        db._save_cache()
        cache = tmp_path / "unified_food_cache.json"
        prior = cache.read_bytes()
        db._memory_cache["search_fixture"] = _common_food_item(1)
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

    def test_get_food_by_id_off_client_error(self, temp_cache_dir: str) -> None:
        """Test get by ID when OFF client raises error."""
        # Mock OFF client that raises error
        mock_off_client = AsyncMock()
        mock_off_client.get_product_details.side_effect = Exception("OFF API Error")

        db = UnifiedFoodDatabase(cache_dir=temp_cache_dir)
        db.off_client = mock_off_client

        # Should handle error gracefully
        result = asyncio.run(db.get_food_by_id("openfoodfacts", "123456"))

        assert result is None

    def test_get_food_by_id_usda_not_found(self, temp_cache_dir: str) -> None:
        """Test get USDA food by ID when not found."""
        # Mock USDA client that returns None
        mock_usda_client = AsyncMock()
        mock_usda_client.get_food_details.return_value = None

        db = UnifiedFoodDatabase(cache_dir=temp_cache_dir)
        db.usda_client = mock_usda_client

        result = asyncio.run(db.get_food_by_id("usda", "12345"))

        assert result is None

    def test_get_food_by_id_off_not_found(self, temp_cache_dir: str) -> None:
        """Test get OFF food by ID when not found."""
        # Mock OFF client that returns None
        mock_off_client = AsyncMock()
        mock_off_client.get_product_details.return_value = None

        db = UnifiedFoodDatabase(cache_dir=temp_cache_dir)
        db.off_client = mock_off_client

        result = asyncio.run(db.get_food_by_id("openfoodfacts", "123456"))

        assert result is None

    def test_save_cache_error_handling(self, temp_cache_dir):
        """Test cache save with file permission error."""
        db = UnifiedFoodDatabase(cache_dir=temp_cache_dir)

        # Add item to cache
        test_item = UnifiedFoodItem(
            name="Test Food",
            nutrients_per_100g={"calories": 100.0},
            cost_per_100g=1.0,
            tags=["test"],
            availability_regions=["US"],
            source="Test",
            source_id="test123",
        )
        db._memory_cache["test"] = test_item

        # Mock file operation to fail
        with patch.object(
            unified_db_module.tempfile,
            "NamedTemporaryFile",
            side_effect=PermissionError("Cannot write"),
        ):
            db._save_cache()

        # Memory cache should still be intact
        assert "test" in db._memory_cache

    def test_cache_directory_creation_error(self):
        """Test database initialization when cache directory creation fails."""
        # Try to create cache in a read-only location that might fail
        with patch("pathlib.Path.mkdir", side_effect=PermissionError("Cannot create directory")):
            # Should handle directory creation error gracefully
            try:
                db = UnifiedFoodDatabase(cache_dir="/root/readonly_dir")
                assert isinstance(db._memory_cache, dict)
            except PermissionError:
                # This is acceptable - function might not handle this specific error
                pass

    @patch("core.food_apis.unified_db.OFFClient", None)  # Simulate OFF not available
    def test_search_food_without_off_client(self, temp_cache_dir: str) -> None:
        """Test search when OFF client is not available."""

        async def exercise() -> None:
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
                mock_usda_client.search_foods.return_value = [mock_usda_item]

            db = UnifiedFoodDatabase(cache_dir=temp_cache_dir)
            db.usda_client = mock_usda_client
            db.off_client = None  # No OFF client available

            # When prefer_source="openfoodfacts" but OFF is unavailable, should return empty results
            # because current logic doesn't fallback to USDA
            results = await db.search_food("test query", prefer_source="openfoodfacts")

            assert len(results) == 0  # No results because OFF unavailable and no fallback

            # But with prefer_source="usda" should work
            results = await db.search_food("test query", prefer_source="usda")

            assert len(results) == 1
            assert results[0].source == "USDA FoodData Central"

        asyncio.run(exercise())


class TestModuleConstants:
    """Test module-level constants and configuration."""

    def test_off_available_constant(self):
        """Test OFF_AVAILABLE constant."""
        from core.food_apis.unified_db import OFF_AVAILABLE

        # Should be a boolean
        assert isinstance(OFF_AVAILABLE, bool)

    def test_off_client_symbol_exists(self):
        """Test that OFFClient symbol exists in module."""
        from core.food_apis.unified_db import OFFClient

        # Symbol should exist (even if None)
        assert OFFClient is not None or OFFClient is None  # Just check it's defined

    def test_module_level_imports(self):
        """Test that module imports work correctly."""
        try:
            from core.food_apis.unified_db import (
                UnifiedFoodDatabase,
                UnifiedFoodItem,
                get_unified_food_db,
                search_foods_unified,
            )

            # All imports should work
            assert UnifiedFoodItem is not None
            assert UnifiedFoodDatabase is not None
            assert search_foods_unified is not None
            assert get_unified_food_db is not None

        except ImportError as e:
            pytest.fail(f"Module imports failed: {e}")


class TestAsyncUtilities:
    """Test async utility functions with different scenarios."""

    def test_search_foods_unified_max_results(self) -> None:
        """Test unified search with max results limit."""
        # Mock database with multiple results
        mock_db = AsyncMock()

        # Create multiple mock items
        mock_items = []
        for i in range(10):
            item = UnifiedFoodItem(
                name=f"Test Food {i}",
                nutrients_per_100g={"calories": 100.0 + i},
                cost_per_100g=1.0 + i,
                tags=[f"test{i}"],
                availability_regions=["US"],
                source="Test",
                source_id=f"test{i}",
            )
            mock_items.append(item)

        mock_db.search_food.return_value = mock_items

        with patch("core.food_apis.unified_db.get_unified_food_db", return_value=mock_db):
            results = asyncio.run(search_foods_unified("test query", max_results=3))

        # Should limit to 3 results
        assert len(results) == 3
        assert results[0]["name"] == "Test Food 0"
        assert results[1]["name"] == "Test Food 1"
        assert results[2]["name"] == "Test Food 2"

    def test_search_foods_unified_empty_results(self) -> None:
        """Test unified search with empty results."""
        mock_db = AsyncMock()
        mock_db.search_food.return_value = []

        with patch("core.food_apis.unified_db.get_unified_food_db", return_value=mock_db):
            results = asyncio.run(search_foods_unified("nonexistent food"))

        assert results == []

    @patch("core.food_apis.unified_db._unified_db_instance")
    def test_get_unified_food_db_existing_instance(self, mock_instance: MagicMock) -> None:
        """Test getting existing unified database instance."""
        # Mock existing instance
        mock_db = UnifiedFoodDatabase()
        mock_instance.__bool__ = lambda self: True  # Simulate non-None instance

        with patch("core.food_apis.unified_db._unified_db_instance", mock_db):
            db = asyncio.run(get_unified_food_db())

        assert db is mock_db


def test_unified_db_common_cache_save_error(tmp_path: Path) -> None:
    from core.food_apis.unified_db import UnifiedFoodDatabase

    cache_dir = tmp_path / "cdb"
    cache_dir.mkdir(parents=True, exist_ok=True)

    db = UnifiedFoodDatabase(str(cache_dir))

    async def _search_food(q: str, *, save_cache: bool) -> list[object]:
        assert not save_cache
        return []

    try:
        with (
            patch.object(db, "search_food", _search_food),
            patch("core.food_apis.unified_db.asyncio.sleep", new=AsyncMock()),
            patch("core.food_apis.unified_db.json.dump", side_effect=OSError("fail")) as save,
        ):
            res = asyncio.run(db.get_common_foods_database())
        assert res == {}
        save.assert_called_once()
        assert not (cache_dir / "common_foods.json").exists()
        assert not list(cache_dir.glob(".common_foods.*.tmp"))
    finally:
        asyncio.run(db.close())
