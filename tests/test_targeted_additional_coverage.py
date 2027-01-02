import asyncio
from collections.abc import Iterator
from dataclasses import asdict
from datetime import datetime, timedelta
from pathlib import Path
from typing import Never
from unittest.mock import AsyncMock, Mock

import pytest

from core.food_apis.openfoodfacts_client import OFFClient, OFFFoodItem
from core.food_apis.unified_db import UnifiedFoodDatabase, UnifiedFoodItem
from core.food_apis.update_manager import DatabaseUpdateManager, DatabaseVersion


def make_off_item(name: str = "Vegetarian Snack") -> OFFFoodItem:
    return OFFFoodItem(
        code="code-1",
        product_name=name,
        categories=["Snacks"],
        nutrients_per_100g={"protein_g": 5.0, "fat_g": 10.0, "carbs_g": 50.0},
        ingredients_text=None,
        brands=None,
        labels=["Vegetarian"],
        countries=["World"],
        packaging=[],
        image_url=None,
        last_modified_t=0,
    )


def test_off_item_vegetarian_tag_and_gather_exception(monkeypatch: pytest.MonkeyPatch) -> None:
    async def exercise() -> None:
        # Cover VEG tag path (line ~77)
        item = make_off_item()
        assert "VEG" in item._generate_tags()

        # Cover get_multiple_products exception -> logger.error path (line ~305)
        client = OFFClient()

        async def ok(_: str) -> OFFFoodItem:
            return make_off_item("Ok Product")

        async def boom(_: str) -> Never:
            raise RuntimeError("boom")

        # Patch methods on the instance
        monkeypatch.setattr(
            client,
            "get_product_details",
            lambda code: ok(code) if code == "1" else boom(code),
        )
        results = await client.get_multiple_products(["1", "2"])  # one ok, one exception
        assert len(results) == 1 and results[0].product_name == "Ok Product"
        await client.close()

    asyncio.run(exercise())


def test_unified_db_off_paths_and_exceptions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def exercise() -> None:
        db = UnifiedFoodDatabase(cache_dir=str(tmp_path))

        # Cover from_off_item constructor path (line ~74)
        u = UnifiedFoodItem.from_off_item(make_off_item())
        assert u.source == "Open Food Facts"

        # Stub OFF client that raises on search_products
        class StubOFF:
            async def search_products(
                self, query: str, page_size: int = 25, *, strict: bool = False
            ) -> Never:
                raise RuntimeError("search failed")

            async def get_product_details(self, barcode: str) -> Never:
                raise RuntimeError("details failed")

            async def close(self) -> None:
                return None

        db.off_client = StubOFF()

        # Prefer OFF to trigger exception branch (lines ~185-192)
        res = await db.search_food("anything", prefer_source="openfoodfacts")
        assert isinstance(res, list)

        # get_food_by_id OFF branch exception (lines ~224-229)
        res2 = await db.get_food_by_id("openfoodfacts", "X")
        assert res2 is None

        await db.close()

    asyncio.run(exercise())


@pytest.fixture
def established_off(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[DatabaseUpdateManager, AsyncMock]]:
    """Start from a real, source-bound OFF version rather than a USDA common-food stub."""
    item = make_off_item("Banana Bar")
    item.nutrition_inputs = [
        {
            "source": "off",
            "record_id": item.code,
            "version_ref": "v1",
            "nutrients": dict(item.nutrients_per_100g),
            "raw_payload": {},
        }
    ]
    search = AsyncMock(return_value=[item])
    client = Mock(search_products=search, close=AsyncMock())
    monkeypatch.setattr("core.food_apis.update_manager.OFF_AVAILABLE", True)
    monkeypatch.setattr("core.food_apis.update_manager.OFFClient", lambda: client)
    monkeypatch.setattr("core.food_apis.update_manager.asyncio.sleep", AsyncMock())
    manager = DatabaseUpdateManager(cache_dir=str(tmp_path), update_interval_hours=1)
    try:
        snapshot = {"banana_bar": asdict(UnifiedFoodItem.from_off_item(item))}
        manager._write_backup_snapshot("openfoodfacts", "v1", snapshot)
        manager.versions["openfoodfacts"] = DatabaseVersion(
            source="openfoodfacts",
            version="v1",
            last_updated="2026-08-11T00:00:00+00:00",
            record_count=1,
            checksum=manager._calculate_checksum(snapshot),
            metadata={},
        )
        yield manager, search
    finally:
        asyncio.run(manager.close())


def test_update_manager_off_branches(
    established_off: tuple[DatabaseUpdateManager, AsyncMock], monkeypatch: pytest.MonkeyPatch
) -> None:
    mgr, search = established_off
    monkeypatch.setattr(
        mgr, "_check_off_updates", AsyncMock(side_effect=RuntimeError("check failed"))
    )
    updates = asyncio.run(mgr.check_for_updates())
    assert updates["openfoodfacts"] is False

    result = asyncio.run(mgr._update_off_database(force=True))
    assert result.success and result.source == "openfoodfacts"
    assert search.await_count == 7
    assert result.new_version and result.new_version != "v1"
    assert asyncio.run(mgr._load_backup("openfoodfacts", result.new_version))
    assert mgr._generate_food_key("Spicy Chili & Rice!") == "spicy_chili__rice"


def test_off_updates_recent_returns_false(tmp_path: Path) -> None:
    async def exercise() -> None:
        # _check_off_updates should return False if last update < update_interval
        mgr = DatabaseUpdateManager(cache_dir=str(tmp_path), update_interval_hours=24)
        now_iso = datetime.now().isoformat()
        mgr.versions["openfoodfacts"] = DatabaseVersion(
            source="openfoodfacts",
            version="v1",
            last_updated=now_iso,
            record_count=0,
            checksum="abc",
            metadata={},
        )
        res = await mgr._check_off_updates()
        assert res is False
        await mgr.close()

    asyncio.run(exercise())


def test_update_manager_off_conversion_and_backup_warning(
    established_off: tuple[DatabaseUpdateManager, AsyncMock],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    mgr, search = established_off
    conversion = Mock(side_effect=ValueError("private conversion error"))
    monkeypatch.setattr(UnifiedFoodItem, "from_off_item", conversion)
    result = asyncio.run(mgr._update_off_database(force=True))

    assert search.await_count == 7
    conversion.assert_called_once()
    assert not result.success
    assert result.errors == ["common_food_cache_admission_failed"]
    assert "private conversion error" not in caplog.text
    assert mgr.versions["openfoodfacts"].version == "v1"
    assert asyncio.run(mgr._load_backup("openfoodfacts", "v1"))


def test_off_updates_old_returns_true(tmp_path: Path) -> None:
    async def exercise() -> None:
        # When enough time has passed since last update, should return True (line ~195)
        mgr = DatabaseUpdateManager(cache_dir=str(tmp_path), update_interval_hours=24)
        old_iso = (datetime.now() - timedelta(hours=48)).isoformat()
        mgr.versions["openfoodfacts"] = DatabaseVersion(
            source="openfoodfacts",
            version="v0",
            last_updated=old_iso,
            record_count=0,
            checksum="zzz",
            metadata={},
        )
        res = await mgr._check_off_updates()
        assert res is True
        await mgr.close()

    asyncio.run(exercise())


def test_update_manager_off_nochange_branch(
    established_off: tuple[DatabaseUpdateManager, AsyncMock],
) -> None:
    mgr, search = established_off
    before = mgr.versions["openfoodfacts"]
    result = asyncio.run(mgr._update_off_database(force=False))

    assert result.success and result.old_version == result.new_version == "v1"
    assert search.await_count == 7
    confirmed = mgr._load_versions()["openfoodfacts"]
    assert confirmed == mgr.versions["openfoodfacts"]
    assert confirmed.last_updated != before.last_updated
    assert confirmed.version == before.version and confirmed.checksum == before.checksum
    assert not asyncio.run(mgr._check_off_updates())
    assert asyncio.run(mgr._load_backup("openfoodfacts", "v1"))


def test_update_manager_off_validation_failure(
    established_off: tuple[DatabaseUpdateManager, AsyncMock],
) -> None:
    mgr, search = established_off
    item = search.return_value[0]
    item.nutrients_per_100g["protein_g"] = 101.0
    item.nutrition_inputs[0]["nutrients"] = dict(item.nutrients_per_100g)

    result = asyncio.run(mgr._update_off_database(force=False))

    assert search.await_count == 7
    assert not result.success and any("unrealistic" in error for error in result.errors)
    assert mgr.versions["openfoodfacts"].version == "v1"


def test_update_manager_off_exception_final(
    established_off: tuple[DatabaseUpdateManager, AsyncMock],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    mgr, search = established_off
    save = Mock(side_effect=RuntimeError("private save failure"))
    monkeypatch.setattr(mgr, "_save_versions", save)

    result = asyncio.run(mgr._update_off_database(force=True))

    assert search.await_count == 7
    save.assert_called_once()
    assert not result.success and result.errors == ["food_database_update_failed"]
    assert "private save failure" not in caplog.text
    assert mgr.versions["openfoodfacts"].version == "v1"
    assert [file.name for file in mgr.cache_dir.glob("openfoodfacts_backup_*.json")] == [
        "openfoodfacts_backup_v1.json"
    ]


def test_update_manager_off_search_warning(
    established_off: tuple[DatabaseUpdateManager, AsyncMock],
    caplog: pytest.LogCaptureFixture,
) -> None:
    mgr, search = established_off
    search.side_effect = [search.return_value] * 3 + [RuntimeError("private search error")]

    result = asyncio.run(mgr._update_off_database(force=True))

    assert search.await_count == 4
    assert search.await_args_list[-1].args == ("bread",)
    assert not result.success and result.errors == ["common_food_cache_admission_failed"]
    assert "private search error" not in caplog.text
    assert mgr.versions["openfoodfacts"].version == "v1"
    assert asyncio.run(mgr._load_backup("openfoodfacts", "v1"))
