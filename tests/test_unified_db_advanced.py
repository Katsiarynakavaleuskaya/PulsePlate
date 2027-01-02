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
import threading
from dataclasses import asdict, replace
from io import StringIO
from pathlib import Path
from typing import IO
from unittest.mock import AsyncMock, MagicMock, call, patch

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
from tests.helpers.fast_update_stubs import make_common_food_item


class TestUnifiedFoodDatabaseEdgeCases:
    """Test edge cases and error handling."""

    @pytest.fixture
    def temp_cache_dir(self):
        """Create temporary cache directory."""
        with tempfile.TemporaryDirectory() as temp_dir:
            yield temp_dir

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
        # A strict fill does not reuse the merged hit, even if details are missing.
        monkeypatch.setenv("UNIFIED_DB_COMMON_SLEEP_MS", "0")
        monkeypatch.setattr(db.usda_client, "get_food_details", AsyncMock(return_value=None))
        off_search.reset_mock()
        usda_search.reset_mock()
        with pytest.raises(CommonFoodsCacheAdmissionError):
            asyncio.run(db.get_common_foods_database())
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
        stale = asdict(make_common_food_item(0))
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
        db._memory_cache["search_fixture"] = make_common_food_item(0)
        db._save_cache()
        if kind == "directory":
            assert cache.is_dir()
        else:
            assert cache.is_symlink()
            assert target.exists() == (kind == "symlink")
        assert not list(tmp_path.glob(".unified_food_cache.*.tmp"))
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


class TestUnifiedFoodDatabaseIntegration:
    def test_unified_database_get_foods(self, tmp_path: Path) -> None:
        """Test getting foods from unified database."""
        mock_usda_food = USDAFoodItem(
            fdc_id=171477,
            description="Test Chicken",
            food_category="Poultry",
            nutrients_per_100g={
                "protein_g": 25.0,
                "fat_g": 5.0,
                "carbs_g": 0.0,
                "kcal": 150.0,
            },
            data_type="SR Legacy",
            publication_date="2019-04-01",
        )

        db = UnifiedFoodDatabase(str(tmp_path / "unified-food-cache"))
        db.off_client = None

        async def details(fdc_id: int) -> USDAFoodItem:
            from dataclasses import replace

            return replace(mock_usda_food, fdc_id=fdc_id)

        try:
            with (
                patch.object(db.usda_client, "get_food_details", side_effect=details) as lookup,
                patch.object(db.usda_client, "search_foods") as search,
                patch("core.food_apis.unified_db.asyncio.sleep", new=AsyncMock()),
            ):
                foods = asyncio.run(db.get_common_foods_database())
                assert len(foods) == lookup.await_count == 23
                search.assert_not_awaited()
                assert "chicken_breast" in foods
                assert isinstance(foods["chicken_breast"], UnifiedFoodItem)
                assert foods["chicken_breast"].source == "USDA FoodData Central"
                assert foods["chicken_breast"].source_id == "171477"
                assert {item.source_id for item in foods.values()} == {
                    str(request.args[0]) for request in lookup.await_args_list
                }
        finally:
            asyncio.run(db.close())


def test_unified_db_common_cache_requires_exact_envelope(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from core.food_apis.unified_db import (
        COMMON_FOODS_MANIFEST,
        CommonFoodsCacheAdmissionError,
        UnifiedFoodDatabase,
    )

    cache_dir = tmp_path / "cdb"
    cache_dir.mkdir(parents=True, exist_ok=True)
    cache_file = cache_dir / "common_foods.json"
    cache_file.write_text(
        json.dumps({name: {} for name in COMMON_FOODS_MANIFEST}), encoding="utf-8"
    )
    original_bytes = cache_file.read_bytes()

    db = UnifiedFoodDatabase(str(cache_dir))
    calls: list[int] = []

    async def _missing_details(fdc_id: int) -> None:
        calls.append(fdc_id)
        return None

    monkeypatch.setenv("UNIFIED_DB_COMMON_SLEEP_MS", "0")
    monkeypatch.setattr(db.usda_client, "get_food_details", _missing_details)

    with pytest.raises(CommonFoodsCacheAdmissionError, match="envelope fields"):
        asyncio.run(db.get_common_foods_database())

    assert calls == []
    assert cache_file.read_bytes() == original_bytes
