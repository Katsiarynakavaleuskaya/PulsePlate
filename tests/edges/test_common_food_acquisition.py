"""Exact weekly USDA identity, acquisition, cancellation and atomic publication."""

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


def _sr_detail(fdc_id: int, *, revision: int = 0) -> USDAFoodItem:
    return USDAFoodItem(
        fdc_id=fdc_id,
        description=f"SR food {fdc_id} revision {revision}",
        food_category="Fixture",
        nutrients_per_100g={"protein_g": 1.0, "iron_mg": 1.0 + revision, "carbs_g": 0.0},
        data_type="SR Legacy",
        publication_date="2019-04-01",
    )


def _valid_common_foods_envelope() -> dict[str, object]:
    return {
        "schema_version": COMMON_FOODS_CACHE_SCHEMA_VERSION,
        "manifest_version": COMMON_FOODS_MANIFEST_VERSION,
        "items": {
            name: asdict(make_common_food_item(index))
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

        async def unexpected_search(query: int) -> USDAFoodItem | None:
            raise AssertionError(f"warm cache searched unexpectedly: {query}")

        monkeypatch.setattr(db.usda_client, "get_food_details", unexpected_search)
        foods = asyncio.run(db.get_common_foods_database())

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

    def test_cold_cache_completes_one_exact_sweep_and_publishes_atomically(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        db = UnifiedFoodDatabase(cache_dir=str(tmp_path))
        calls: list[int] = []
        queries = tuple(COMMON_FOODS_MANIFEST.values())

        async def deterministic_search(query: int) -> USDAFoodItem | None:
            calls.append(query)
            return _sr_detail(query)

        replace_calls: list[tuple[Path, Path]] = []
        real_replace = os.replace

        def recording_replace(source: str | Path, target: str | Path) -> None:
            source_path = Path(source)
            target_path = Path(target)
            assert source_path.parent == target_path.parent == tmp_path
            assert source_path != target_path
            replace_calls.append((source_path, target_path))
            real_replace(source_path, target_path)

        sleep = AsyncMock()
        monkeypatch.setattr(db.usda_client, "get_food_details", deterministic_search)
        monkeypatch.setattr(unified_db_module.asyncio, "sleep", sleep)
        monkeypatch.setattr(unified_db_module.os, "replace", recording_replace)
        foods = asyncio.run(db.get_common_foods_database())

        assert calls == list(queries)
        assert sleep.await_count == len(queries) - 1
        assert all(call.args == (0.0,) for call in sleep.await_args_list)
        assert tuple(foods) == tuple(COMMON_FOODS_MANIFEST)
        assert len(replace_calls) == 1
        cache_file = tmp_path / "common_foods.json"
        published = json.loads(cache_file.read_text(encoding="utf-8"))
        assert set(published) == {"schema_version", "manifest_version", "items"}
        assert published["schema_version"] == COMMON_FOODS_CACHE_SCHEMA_VERSION
        assert published["manifest_version"] == COMMON_FOODS_MANIFEST_VERSION
        assert not list(tmp_path.glob(".common_foods.json.*.tmp"))

    def test_force_refresh_bypasses_warm_disk_and_memory_for_exact_manifest_sweep(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        old_envelope = _valid_common_foods_envelope()
        cache_file = tmp_path / "common_foods.json"
        _write_common_foods_envelope(cache_file, old_envelope)
        db = UnifiedFoodDatabase(cache_dir=str(tmp_path))
        calls: list[int] = []
        queries = tuple(COMMON_FOODS_MANIFEST.values())
        for query in queries:
            db._memory_cache[f"usda_{query}"] = make_common_food_item(queries.index(query))

        async def refreshed_search(query: int) -> USDAFoodItem | None:
            calls.append(query)
            return _sr_detail(query, revision=1)

        monkeypatch.setattr(db.usda_client, "get_food_details", refreshed_search)

        refreshed = asyncio.run(db.get_common_foods_database(force_refresh=True))

        assert calls == list(queries)
        assert refreshed["chicken_breast"].source_id == "171477"
        assert refreshed["chicken_breast"].nutrients_per_100g["iron_mg"] == 2.0
        published = json.loads(cache_file.read_text(encoding="utf-8"))
        assert published["items"]["chicken_breast"]["source_id"] == "171477"
        assert published["items"]["chicken_breast"]["nutrients_per_100g"]["iron_mg"] == 2.0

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
        monkeypatch.setattr(db, "_acquire_common_foods_envelope", acquisition)

        with pytest.raises(CommonFoodsCacheAdmissionError, match="not a regular file"):
            asyncio.run(db.get_common_foods_database())

        acquisition.assert_not_awaited()
        assert cache_file.is_symlink()
        assert outside.exists()
        assert db._common_foods_failure_cooldown_until is None

    def test_search_food_memory_cache_bypass_is_explicit_and_default_preserving(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        db = UnifiedFoodDatabase(cache_dir=str(tmp_path))
        db.off_client = None
        query = "bounded cold-cache lookup"
        stale_item = make_common_food_item(0)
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

    @pytest.mark.parametrize("resolved_count", [0, 14, 19, 20, 22])
    def test_cold_cache_rejects_incomplete_sweeps(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        resolved_count: int,
    ) -> None:
        db = UnifiedFoodDatabase(cache_dir=str(tmp_path))
        calls: list[int] = []
        queries = tuple(COMMON_FOODS_MANIFEST.values())

        async def incomplete_search(query: int) -> USDAFoodItem | None:
            calls.append(query)
            index = queries.index(query)
            return _sr_detail(query) if index < resolved_count else None

        monkeypatch.setattr(db.usda_client, "get_food_details", incomplete_search)
        with pytest.raises(CommonFoodsCacheAdmissionError, match="membership is not exact"):
            asyncio.run(db.get_common_foods_database())

        assert calls == list(queries)
        assert not (tmp_path / "common_foods.json").exists()

    def test_ordinary_row_exception_leaves_unresolved_and_sweep_continues(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        db = UnifiedFoodDatabase(cache_dir=str(tmp_path))
        calls: list[int] = []
        queries = tuple(COMMON_FOODS_MANIFEST.values())
        sensitive_provider_context = "advanced-provider-context-marker-7f31-do-not-log"

        async def one_error_search(query: int) -> USDAFoodItem | None:
            calls.append(query)
            index = queries.index(query)
            if index == 7:
                raise RuntimeError(sensitive_provider_context)
            return _sr_detail(query)

        monkeypatch.setattr(db.usda_client, "get_food_details", one_error_search)
        with pytest.raises(CommonFoodsCacheAdmissionError):
            asyncio.run(db.get_common_foods_database())

        assert calls == list(queries)
        assert not (tmp_path / "common_foods.json").exists()
        assert sensitive_provider_context not in caplog.text
        assert "category=RuntimeError" in caplog.text

    def test_real_usda_common_food_path_is_finite_secret_safe_and_unpublished(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        db = UnifiedFoodDatabase(cache_dir=str(tmp_path))
        db.off_client = None
        provider_marker = "usda-provider-context-marker-a183"
        usda_search = AsyncMock(side_effect=RuntimeError(provider_marker))
        monkeypatch.setattr(db.usda_client, "get_food_details", usda_search)
        caplog.set_level(logging.WARNING, logger=unified_db_module.__name__)

        with pytest.raises(CommonFoodsCacheAdmissionError, match="membership is not exact"):
            asyncio.run(db.get_common_foods_database())

        assert usda_search.await_count == len(COMMON_FOODS_MANIFEST)
        assert not (tmp_path / "common_foods.json").exists()
        assert not list(tmp_path.glob(".common_foods.json.*.tmp"))
        assert provider_marker not in caplog.text
        sink_records = [
            record
            for record in caplog.records
            if record.getMessage().endswith("category=RuntimeError")
        ]
        assert len(sink_records) == len(COMMON_FOODS_MANIFEST)
        assert all(record.exc_info is None for record in sink_records)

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
        calls: list[int] = []

        async def unresolved_search(query: int) -> USDAFoodItem | None:
            calls.append(query)
            return None

        monkeypatch.setattr(db.usda_client, "get_food_details", unresolved_search)
        with pytest.raises(CommonFoodsCacheAdmissionError):
            asyncio.run(db.get_common_foods_database())

        assert calls == []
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

    def test_total_deadline_becomes_admission_error(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        db = UnifiedFoodDatabase(cache_dir=str(tmp_path))
        calls: list[int] = []

        async def blocked_search(query: int) -> USDAFoodItem | None:
            calls.append(query)
            await asyncio.sleep(1.0)
            return None

        monkeypatch.setattr(db.usda_client, "get_food_details", blocked_search)
        monkeypatch.setattr(unified_db_module, "COMMON_FOODS_ACQUISITION_TIMEOUT_SECONDS", 0.01)
        with pytest.raises(CommonFoodsCacheAdmissionError, match="total deadline"):
            asyncio.run(db.get_common_foods_database())

        assert len(calls) == 1
        assert not (tmp_path / "common_foods.json").exists()

    def test_synchronous_validation_overrun_times_out_before_publication(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        db = UnifiedFoodDatabase(cache_dir=str(tmp_path))
        real_validate = db._validate_common_foods_envelope
        publication = MagicMock()

        def validate_after_deadline(envelope: object) -> dict[str, UnifiedFoodItem]:
            foods = real_validate(envelope)
            loop = asyncio.get_running_loop()
            expired = loop.time() + 60
            monkeypatch.setattr(loop, "time", lambda: expired)
            return foods

        monkeypatch.setattr(
            db,
            "_acquire_common_foods_envelope",
            AsyncMock(return_value=_valid_common_foods_envelope()),
        )
        monkeypatch.setattr(db, "_validate_common_foods_envelope", validate_after_deadline)
        monkeypatch.setattr(db, "_publish_common_foods_envelope", publication)
        monkeypatch.setattr(
            unified_db_module,
            "COMMON_FOODS_ACQUISITION_TIMEOUT_SECONDS",
            30.0,
        )

        with pytest.raises(CommonFoodsCacheAdmissionError, match="total deadline"):
            asyncio.run(db.get_common_foods_database())

        publication.assert_not_called()
        assert not (tmp_path / "common_foods.json").exists()

    def test_synchronous_publication_overrun_compensates_new_cache_before_timeout(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        db = UnifiedFoodDatabase(cache_dir=str(tmp_path))
        cache_file = tmp_path / "common_foods.json"
        real_publish = db._publish_common_foods_envelope

        def publish_before_deadline_check(
            target: Path,
            envelope: dict[str, object],
        ) -> None:
            real_publish(target, envelope)
            loop = asyncio.get_running_loop()
            expired = loop.time() + 60
            monkeypatch.setattr(loop, "time", lambda: expired)

        monkeypatch.setattr(
            db,
            "_acquire_common_foods_envelope",
            AsyncMock(return_value=_valid_common_foods_envelope()),
        )
        monkeypatch.setattr(db, "_publish_common_foods_envelope", publish_before_deadline_check)
        monkeypatch.setattr(
            unified_db_module,
            "COMMON_FOODS_ACQUISITION_TIMEOUT_SECONDS",
            30.0,
        )

        with pytest.raises(CommonFoodsCacheAdmissionError, match="total deadline"):
            asyncio.run(db.get_common_foods_database())

        assert not cache_file.exists()
        assert not list(tmp_path.glob(".common_foods.json.*.tmp"))

    def test_force_refresh_deadline_overrun_restores_exact_prior_cache_bytes(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        db = UnifiedFoodDatabase(cache_dir=str(tmp_path))
        cache_file = tmp_path / "common_foods.json"
        cache_file.write_text(
            json.dumps(_valid_common_foods_envelope(), separators=(",", ":")),
            encoding="utf-8",
        )
        prior_bytes = cache_file.read_bytes()
        refreshed_envelope = _valid_common_foods_envelope()
        refreshed_items = refreshed_envelope["items"]
        assert isinstance(refreshed_items, dict)
        refreshed_chicken = refreshed_items["chicken_breast"]
        assert isinstance(refreshed_chicken, dict)
        refreshed_chicken["name"] = "Refreshed Chicken"
        real_publish = db._publish_common_foods_envelope

        def publish_then_overrun(target: Path, envelope: dict[str, object]) -> None:
            real_publish(target, envelope)
            loop = asyncio.get_running_loop()
            expired = loop.time() + 60
            monkeypatch.setattr(loop, "time", lambda: expired)

        monkeypatch.setattr(
            db,
            "_acquire_common_foods_envelope",
            AsyncMock(return_value=refreshed_envelope),
        )
        monkeypatch.setattr(db, "_publish_common_foods_envelope", publish_then_overrun)
        monkeypatch.setattr(
            unified_db_module,
            "COMMON_FOODS_ACQUISITION_TIMEOUT_SECONDS",
            30.0,
        )

        with pytest.raises(CommonFoodsCacheAdmissionError, match="total deadline"):
            asyncio.run(db.get_common_foods_database(force_refresh=True))

        assert cache_file.read_bytes() == prior_bytes
        assert not list(tmp_path.glob(".common_foods.json.*.tmp"))

    def test_waiter_lock_wait_and_acquisition_share_one_total_deadline(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        db = UnifiedFoodDatabase(cache_dir=str(tmp_path))
        owner_started = asyncio.Event()
        release_owner_timeout = asyncio.Event()
        waiter_polling = asyncio.Event()
        waiter_acquisition_started = asyncio.Event()
        acquisition_count = 0
        publication = MagicMock()
        real_sleep = asyncio.sleep
        clock = MagicMock()
        clock.monotonic.return_value = 100.0

        async def acquire_with_owner_timeout() -> dict[str, object]:
            nonlocal acquisition_count
            acquisition_count += 1
            if acquisition_count == 1:
                owner_started.set()
                await release_owner_timeout.wait()
                raise TimeoutError
            waiter_acquisition_started.set()
            return _valid_common_foods_envelope()

        async def signal_waiter_lock_poll(delay: float) -> None:
            assert delay == unified_db_module.COMMON_FOODS_ADMISSION_LOCK_POLL_SECONDS
            waiter_polling.set()
            await real_sleep(0)

        monkeypatch.setattr(db, "_acquire_common_foods_envelope", acquire_with_owner_timeout)
        monkeypatch.setattr(db, "_publish_common_foods_envelope", publication)
        monkeypatch.setattr(unified_db_module, "_load_time_module", lambda: clock)
        monkeypatch.setattr(unified_db_module.asyncio, "sleep", signal_waiter_lock_poll)
        monkeypatch.setattr(
            unified_db_module,
            "COMMON_FOODS_ACQUISITION_TIMEOUT_SECONDS",
            30.0,
        )

        async def run_owner_and_waiter() -> tuple[object, object]:
            owner = asyncio.create_task(db.get_common_foods_database())
            await owner_started.wait()
            waiter = asyncio.create_task(db.get_common_foods_database())
            await waiter_polling.wait()
            release_owner_timeout.set()
            owner_result, waiter_result = await asyncio.gather(
                owner,
                waiter,
                return_exceptions=True,
            )
            return owner_result, waiter_result

        owner_result, waiter_result = asyncio.run(run_owner_and_waiter())

        assert not waiter_acquisition_started.is_set()
        assert acquisition_count == 1
        assert isinstance(owner_result, CommonFoodsCacheAdmissionError)
        assert isinstance(waiter_result, CommonFoodsCacheAdmissionError)
        assert str(owner_result) == "Common-food acquisition exceeded its total deadline"
        assert str(waiter_result) == (
            "Common-food acquisition is cooling down after a recent failure"
        )
        assert db._common_foods_failure_cooldown_until == 130.0
        publication.assert_not_called()
        assert not (tmp_path / "common_foods.json").exists()

    @pytest.mark.parametrize(
        "configured_delay",
        ["not-an-integer", "1" + "0" * 400],
        ids=["malformed", "division-overflow"],
    )
    def test_invalid_common_food_delay_is_stable_admission_error(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        configured_delay: str,
    ) -> None:
        db = UnifiedFoodDatabase(cache_dir=str(tmp_path))
        search_food = AsyncMock()
        monkeypatch.setattr(db.usda_client, "get_food_details", search_food)
        monkeypatch.setenv("UNIFIED_DB_COMMON_SLEEP_MS", configured_delay)

        with pytest.raises(CommonFoodsCacheAdmissionError) as exc_info:
            asyncio.run(db.get_common_foods_database())

        assert str(exc_info.value) == "Invalid common-food inter-row delay configuration"
        search_food.assert_not_awaited()
        assert not (tmp_path / "common_foods.json").exists()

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

        async def replay_invalid_json_envelope() -> dict[str, object]:
            loaded = json.loads(cache_file.read_text(encoding="utf-8"))
            assert isinstance(loaded, dict)
            return loaded

        monkeypatch.setattr(db, "_acquire_common_foods_envelope", replay_invalid_json_envelope)
        with pytest.raises(CommonFoodsCacheAdmissionError) as exc_info:
            asyncio.run(db.get_common_foods_database())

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

    def test_external_cancellation_propagates(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        db = UnifiedFoodDatabase(cache_dir=str(tmp_path))

        async def cancelled_search(query: int) -> USDAFoodItem | None:
            raise asyncio.CancelledError

        monkeypatch.setattr(db.usda_client, "get_food_details", cancelled_search)
        with pytest.raises(asyncio.CancelledError):
            asyncio.run(db.get_common_foods_database())

        assert not (tmp_path / "common_foods.json").exists()

    def test_concurrent_cold_callers_share_one_acquisition_and_publication(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        db = UnifiedFoodDatabase(cache_dir=str(tmp_path))
        acquisition_started = asyncio.Event()
        release_acquisition = asyncio.Event()
        acquisition_count = 0
        publication_count = 0
        real_publish = db._publish_common_foods_envelope

        async def acquire_once() -> dict[str, object]:
            nonlocal acquisition_count
            acquisition_count += 1
            acquisition_started.set()
            await release_acquisition.wait()
            return _valid_common_foods_envelope()

        def record_publication(cache_file: Path, envelope: dict[str, object]) -> None:
            nonlocal publication_count
            publication_count += 1
            real_publish(cache_file, envelope)

        monkeypatch.setattr(db, "_acquire_common_foods_envelope", acquire_once)
        monkeypatch.setattr(db, "_publish_common_foods_envelope", record_publication)

        async def run_callers() -> tuple[dict[str, UnifiedFoodItem], dict[str, UnifiedFoodItem]]:
            owner = asyncio.create_task(db.get_common_foods_database())
            await acquisition_started.wait()
            waiter = asyncio.create_task(db.get_common_foods_database())
            await asyncio.sleep(0)
            release_acquisition.set()
            first, second = await asyncio.gather(owner, waiter)
            return first, second

        first, second = asyncio.run(run_callers())

        assert acquisition_count == 1
        assert publication_count == 1
        assert tuple(first) == tuple(second) == tuple(COMMON_FOODS_MANIFEST)

    def test_overlapping_force_callers_share_publication_but_sequential_force_refreshes(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        db = UnifiedFoodDatabase(cache_dir=str(tmp_path))
        first_sweep_started = asyncio.Event()
        release_first_sweep = asyncio.Event()
        queries = tuple(COMMON_FOODS_MANIFEST.values())
        calls: list[int] = []

        async def deterministic_search(query: int) -> USDAFoodItem | None:
            sweep_index = len(calls) // len(queries)
            calls.append(query)
            if len(calls) == 1:
                first_sweep_started.set()
                await release_first_sweep.wait()
            return _sr_detail(query, revision=sweep_index)

        monkeypatch.setenv("UNIFIED_DB_COMMON_SLEEP_MS", "0")
        monkeypatch.setattr(db.usda_client, "get_food_details", deterministic_search)

        async def run_force_callers() -> tuple[
            dict[str, UnifiedFoodItem],
            dict[str, UnifiedFoodItem],
            dict[str, UnifiedFoodItem],
        ]:
            owner = asyncio.create_task(db.get_common_foods_database(force_refresh=True))
            await first_sweep_started.wait()
            waiter = asyncio.create_task(db.get_common_foods_database(force_refresh=True))
            await asyncio.sleep(0)
            release_first_sweep.set()
            first, overlapping = await asyncio.gather(owner, waiter)
            sequential = await db.get_common_foods_database(force_refresh=True)
            return first, overlapping, sequential

        first, overlapping, sequential = asyncio.run(run_force_callers())

        assert calls == [*queries, *queries]
        assert first["chicken_breast"] == overlapping["chicken_breast"]
        assert first["chicken_breast"].source_id == sequential["chicken_breast"].source_id
        assert first["chicken_breast"].nutrients_per_100g["iron_mg"] == 1.0
        assert sequential["chicken_breast"].nutrients_per_100g["iron_mg"] == 2.0
        assert db._common_foods_publication_generation == 2

    @pytest.mark.parametrize("failure_stage", ["acquisition", "validation", "publication"])
    def test_managed_refresh_failure_arms_fixed_non_sliding_cooldown(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        failure_stage: str,
    ) -> None:
        now = [100.0]
        clock = MagicMock()
        clock.monotonic.side_effect = lambda: now[0]
        monkeypatch.setattr(unified_db_module, "_load_time_module", lambda: clock)
        db = UnifiedFoodDatabase(cache_dir=str(tmp_path))
        acquisition = AsyncMock(return_value=_valid_common_foods_envelope())
        monkeypatch.setattr(db, "_acquire_common_foods_envelope", acquisition)

        if failure_stage == "acquisition":
            acquisition.side_effect = CommonFoodsCacheAdmissionError("managed acquisition failed")
        elif failure_stage == "validation":
            monkeypatch.setattr(
                db,
                "_validate_common_foods_envelope",
                MagicMock(side_effect=CommonFoodsCacheAdmissionError("managed validation failed")),
            )
        else:
            monkeypatch.setattr(
                db,
                "_publish_common_foods_envelope",
                MagicMock(side_effect=CommonFoodsCacheAdmissionError("managed publication failed")),
            )

        with pytest.raises(CommonFoodsCacheAdmissionError, match=f"managed {failure_stage} failed"):
            asyncio.run(db.get_common_foods_database())

        assert db._common_foods_failure_cooldown_until == 130.0
        now[0] = 110.0
        with pytest.raises(CommonFoodsCacheAdmissionError, match="cooling down"):
            asyncio.run(db.get_common_foods_database(force_refresh=True))
        assert db._common_foods_failure_cooldown_until == 130.0
        assert acquisition.await_count == 1

    def test_failure_cooldown_allows_warm_reads_expires_and_ignores_cancellation(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        now = [100.0]
        clock = MagicMock()
        clock.monotonic.side_effect = lambda: now[0]
        monkeypatch.setattr(unified_db_module, "_load_time_module", lambda: clock)
        db = UnifiedFoodDatabase(cache_dir=str(tmp_path))
        acquisition = AsyncMock(
            side_effect=CommonFoodsCacheAdmissionError("managed acquisition failed")
        )
        monkeypatch.setattr(db, "_acquire_common_foods_envelope", acquisition)

        with pytest.raises(CommonFoodsCacheAdmissionError, match="managed acquisition failed"):
            asyncio.run(db.get_common_foods_database())
        assert db._common_foods_failure_cooldown_until == 130.0

        cache_file = tmp_path / "common_foods.json"
        _write_common_foods_envelope(cache_file, _valid_common_foods_envelope())
        now[0] = 105.0
        warm = asyncio.run(db.get_common_foods_database())
        assert tuple(warm) == tuple(COMMON_FOODS_MANIFEST)
        with pytest.raises(CommonFoodsCacheAdmissionError, match="cooling down"):
            asyncio.run(db.get_common_foods_database(force_refresh=True))
        now[0] = 110.0
        with pytest.raises(CommonFoodsCacheAdmissionError, match="cooling down"):
            asyncio.run(db.get_common_foods_database(force_refresh=True))
        assert db._common_foods_failure_cooldown_until == 130.0

        now[0] = 130.0
        acquisition.side_effect = None
        acquisition.return_value = _valid_common_foods_envelope()
        refreshed = asyncio.run(db.get_common_foods_database(force_refresh=True))
        assert tuple(refreshed) == tuple(COMMON_FOODS_MANIFEST)
        assert db._common_foods_failure_cooldown_until is None

        db._common_foods_failure_cooldown_until = 120.0
        generation_before_cancellation = db._common_foods_publication_generation
        acquisition.side_effect = asyncio.CancelledError
        with pytest.raises(asyncio.CancelledError):
            asyncio.run(db.get_common_foods_database(force_refresh=True))
        assert db._common_foods_failure_cooldown_until == 120.0
        assert db._common_foods_publication_generation == generation_before_cancellation

    def test_one_instance_cold_admission_spans_overlapping_event_loops(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        db = UnifiedFoodDatabase(cache_dir=str(tmp_path))
        acquisition_started = threading.Event()
        release_acquisition = threading.Event()
        waiter_is_polling = threading.Event()
        counter_lock = threading.Lock()
        result_lock = threading.Lock()
        acquisition_count = 0
        publication_count = 0
        results: list[dict[str, UnifiedFoodItem]] = []
        errors: list[BaseException] = []
        real_publish = db._publish_common_foods_envelope
        real_sleep = asyncio.sleep

        async def acquire_once() -> dict[str, object]:
            nonlocal acquisition_count
            with counter_lock:
                acquisition_count += 1
            acquisition_started.set()
            while not release_acquisition.is_set():
                await real_sleep(0)
            return _valid_common_foods_envelope()

        async def observe_lock_poll(delay: float) -> None:
            if threading.current_thread().name == "common-food-waiter":
                waiter_is_polling.set()
            await real_sleep(delay)

        def record_publication(cache_file: Path, envelope: dict[str, object]) -> None:
            nonlocal publication_count
            with counter_lock:
                publication_count += 1
            real_publish(cache_file, envelope)

        def run_in_thread() -> None:
            try:
                result = asyncio.run(db.get_common_foods_database())
                with result_lock:
                    results.append(result)
            except BaseException as exc:
                with result_lock:
                    errors.append(exc)

        monkeypatch.setattr(db, "_acquire_common_foods_envelope", acquire_once)
        monkeypatch.setattr(db, "_publish_common_foods_envelope", record_publication)
        monkeypatch.setattr(unified_db_module.asyncio, "sleep", observe_lock_poll)

        owner = threading.Thread(target=run_in_thread, name="common-food-owner", daemon=True)
        waiter = threading.Thread(target=run_in_thread, name="common-food-waiter", daemon=True)
        owner.start()
        assert acquisition_started.wait(timeout=2)
        waiter.start()
        assert waiter_is_polling.wait(timeout=2)
        release_acquisition.set()
        owner.join(timeout=2)
        waiter.join(timeout=2)

        assert not owner.is_alive()
        assert not waiter.is_alive()
        assert errors == []
        assert acquisition_count == 1
        assert publication_count == 1
        assert len(results) == 2
        assert all(tuple(result) == tuple(COMMON_FOODS_MANIFEST) for result in results)

    def test_cancelled_cold_waiter_does_not_cancel_lock_owner(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        db = UnifiedFoodDatabase(cache_dir=str(tmp_path))
        acquisition_started = asyncio.Event()
        release_acquisition = asyncio.Event()
        acquisition_count = 0

        async def acquire_once() -> dict[str, object]:
            nonlocal acquisition_count
            acquisition_count += 1
            acquisition_started.set()
            await release_acquisition.wait()
            return _valid_common_foods_envelope()

        monkeypatch.setattr(db, "_acquire_common_foods_envelope", acquire_once)

        async def run_callers() -> dict[str, UnifiedFoodItem]:
            owner = asyncio.create_task(db.get_common_foods_database())
            await acquisition_started.wait()
            waiter = asyncio.create_task(db.get_common_foods_database())
            await asyncio.sleep(0)
            waiter.cancel()
            with pytest.raises(asyncio.CancelledError):
                await waiter
            release_acquisition.set()
            return await owner

        foods = asyncio.run(run_callers())

        assert acquisition_count == 1
        assert tuple(foods) == tuple(COMMON_FOODS_MANIFEST)
        assert (tmp_path / "common_foods.json").exists()

    def test_cancelled_cold_owner_releases_lock_for_surviving_waiter(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        db = UnifiedFoodDatabase(cache_dir=str(tmp_path))
        owner_started = asyncio.Event()
        acquisition_count = 0

        async def acquire_with_cancelled_owner() -> dict[str, object]:
            nonlocal acquisition_count
            acquisition_count += 1
            if acquisition_count == 1:
                owner_started.set()
                await asyncio.Event().wait()
            return _valid_common_foods_envelope()

        monkeypatch.setattr(
            db,
            "_acquire_common_foods_envelope",
            acquire_with_cancelled_owner,
        )

        async def run_callers() -> dict[str, UnifiedFoodItem]:
            owner = asyncio.create_task(db.get_common_foods_database())
            await owner_started.wait()
            waiter = asyncio.create_task(db.get_common_foods_database())
            await asyncio.sleep(0)
            owner.cancel()
            with pytest.raises(asyncio.CancelledError):
                await owner
            return await waiter

        foods = asyncio.run(run_callers())

        assert acquisition_count == 2
        assert tuple(foods) == tuple(COMMON_FOODS_MANIFEST)
        assert (tmp_path / "common_foods.json").exists()

    @pytest.mark.parametrize("failure", ["serialize", "duplicate_serialized", "replace"])
    def test_publication_failure_preserves_old_target_and_cleans_temp(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        failure: str,
    ) -> None:
        cache_file = tmp_path / "common_foods.json"
        _write_common_foods_envelope(cache_file, _valid_common_foods_envelope())
        old_bytes = cache_file.read_bytes()
        db = UnifiedFoodDatabase(cache_dir=str(tmp_path))

        async def deterministic_search(query: int) -> USDAFoodItem | None:
            return _sr_detail(query)

        monkeypatch.setattr(db.usda_client, "get_food_details", deterministic_search)
        if failure == "serialize":
            monkeypatch.setattr(
                unified_db_module.json,
                "dump",
                lambda *args, **kwargs: (_ for _ in ()).throw(OSError("write failed")),
            )
        elif failure == "duplicate_serialized":

            def write_duplicate_member(
                value: object, file_object: IO[str], **kwargs: object
            ) -> None:
                file_object.write(_common_foods_json_with_duplicate("duplicate_item_member"))

            monkeypatch.setattr(unified_db_module.json, "dump", write_duplicate_member)
        else:
            monkeypatch.setattr(
                unified_db_module.os,
                "replace",
                lambda *args, **kwargs: (_ for _ in ()).throw(OSError("replace failed")),
            )

        expected_error = (
            "Duplicate member" if failure == "duplicate_serialized" else "publication failed"
        )
        with pytest.raises(CommonFoodsCacheAdmissionError, match=expected_error):
            asyncio.run(db.get_common_foods_database(force_refresh=True))

        assert cache_file.read_bytes() == old_bytes
        assert not list(tmp_path.glob(".common_foods.json.*.tmp"))

    def test_publication_rejects_non_finite_serialization_before_replace(
        self, tmp_path: Path
    ) -> None:
        cache_file = tmp_path / "common_foods.json"
        cache_file.write_bytes(b"old-target")
        old_bytes = cache_file.read_bytes()
        envelope = _valid_common_foods_envelope()
        items = envelope["items"]
        assert isinstance(items, dict)
        chicken = items["chicken_breast"]
        assert isinstance(chicken, dict)
        nutrition_inputs = chicken["nutrition_inputs"]
        assert isinstance(nutrition_inputs, list)
        nutrition_input = nutrition_inputs[0]
        assert isinstance(nutrition_input, dict)
        raw_payload = nutrition_input["raw_payload"]
        assert isinstance(raw_payload, dict)
        raw_payload["non_finite"] = float("nan")

        with pytest.raises(CommonFoodsCacheAdmissionError) as exc_info:
            UnifiedFoodDatabase._publish_common_foods_envelope(cache_file, envelope)

        assert str(exc_info.value) == "Common-food cache publication failed"
        assert cache_file.read_bytes() == old_bytes
        assert not list(tmp_path.glob(".common_foods.json.*.tmp"))

    def test_publication_fsyncs_parent_after_replace_and_closes_descriptor(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        cache_file = tmp_path / "common_foods.json"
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

        monkeypatch.setattr(unified_db_module.os, "fsync", recording_fsync)
        monkeypatch.setattr(unified_db_module.os, "replace", recording_replace)
        monkeypatch.setattr(unified_db_module.os, "close", recording_close)

        UnifiedFoodDatabase._publish_common_foods_envelope(
            cache_file,
            _valid_common_foods_envelope(),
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
        [b"exact-prior-target", None],
        ids=["existing-target", "no-prior-target"],
    )
    def test_parent_fsync_failure_restores_prior_publication_state(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        prior_target_bytes: bytes | None,
    ) -> None:
        cache_file = tmp_path / "common_foods.json"
        if prior_target_bytes is not None:
            cache_file.write_bytes(prior_target_bytes)
        fsync_descriptors: list[int] = []
        closed_descriptors: list[int] = []
        real_fsync = os.fsync
        real_close = os.close

        def fail_parent_fsync(descriptor: int) -> None:
            fsync_descriptors.append(descriptor)
            if len(fsync_descriptors) == 2:
                raise OSError("parent fsync failed")
            real_fsync(descriptor)

        def recording_close(descriptor: int) -> None:
            closed_descriptors.append(descriptor)
            real_close(descriptor)

        monkeypatch.setattr(unified_db_module.os, "fsync", fail_parent_fsync)
        monkeypatch.setattr(unified_db_module.os, "close", recording_close)

        with pytest.raises(CommonFoodsCacheAdmissionError, match="publication failed"):
            UnifiedFoodDatabase._publish_common_foods_envelope(
                cache_file,
                _valid_common_foods_envelope(),
            )

        expected_fsync_count = 4 if prior_target_bytes is not None else 3
        assert len(fsync_descriptors) == expected_fsync_count
        assert fsync_descriptors[1] in closed_descriptors
        assert fsync_descriptors[-1] in closed_descriptors
        if prior_target_bytes is None:
            assert not cache_file.exists()
        else:
            assert cache_file.read_bytes() == prior_target_bytes
        assert not list(tmp_path.glob(".common_foods.json.*.tmp"))

    def test_cleanup_unlink_failure_log_is_category_only(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        db = UnifiedFoodDatabase(cache_dir=str(tmp_path))
        cleanup_marker = "cleanup-path-context-marker-d4b7"

        async def deterministic_search(query: int) -> USDAFoodItem | None:
            return _sr_detail(query)

        def fail_replace(source: str | Path, target: str | Path) -> None:
            raise OSError("replacement failed")

        def fail_unlink(path: Path, missing_ok: bool = False) -> None:
            raise PermissionError(cleanup_marker)

        monkeypatch.setattr(db.usda_client, "get_food_details", deterministic_search)
        monkeypatch.setattr(unified_db_module.os, "replace", fail_replace)
        monkeypatch.setattr(Path, "unlink", fail_unlink)
        caplog.set_level(logging.ERROR, logger=unified_db_module.__name__)

        with pytest.raises(CommonFoodsCacheAdmissionError) as exc_info:
            asyncio.run(db.get_common_foods_database())

        assert str(exc_info.value) == "Common-food cache publication failed"
        assert cleanup_marker not in caplog.text
        sink_records = [
            record
            for record in caplog.records
            if record.getMessage()
            == "Common-food temporary cache cleanup failed; category=PermissionError"
        ]
        assert len(sink_records) == 1
        assert sink_records[0].exc_info is None

    def test_cold_to_warm_round_trip_preserves_full_provenance(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        cold_db = UnifiedFoodDatabase(cache_dir=str(tmp_path))

        async def deterministic_search(query: int) -> USDAFoodItem | None:
            return _sr_detail(query)

        monkeypatch.setattr(cold_db.usda_client, "get_food_details", deterministic_search)
        cold_foods = asyncio.run(cold_db.get_common_foods_database())

        warm_db = UnifiedFoodDatabase(cache_dir=str(tmp_path))

        async def unexpected_search(query: int) -> USDAFoodItem | None:
            raise AssertionError(f"round-trip warm load searched unexpectedly: {query}")

        monkeypatch.setattr(warm_db.usda_client, "get_food_details", unexpected_search)
        warm_foods = asyncio.run(warm_db.get_common_foods_database())

        assert {name: asdict(item) for name, item in warm_foods.items()} == {
            name: asdict(item) for name, item in cold_foods.items()
        }

    @pytest.mark.parametrize("invalid", ["id", "type", "date", "missing"])
    def test_common_food_usda_mismatch_never_queries_off(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, invalid: str
    ) -> None:
        db = UnifiedFoodDatabase(cache_dir=str(tmp_path))
        monkeypatch.setenv("UNIFIED_DB_COMMON_SLEEP_MS", "0")
        db.off_client = MagicMock(search_products=AsyncMock())

        async def details(fdc_id: int) -> USDAFoodItem | None:
            item = _sr_detail(fdc_id)
            if fdc_id != 171477:
                return item
            if invalid == "id":
                return replace(item, fdc_id=175168)
            if invalid == "type":
                return replace(item, data_type="Foundation")
            if invalid == "date":
                return replace(item, publication_date="2019-04-02")
            return None

        provider = AsyncMock(side_effect=details)
        monkeypatch.setattr(db.usda_client, "get_food_details", provider)
        with pytest.raises(CommonFoodsCacheAdmissionError, match="membership is not exact"):
            asyncio.run(db.get_common_foods_database())
        assert provider.await_count == 23
        db.off_client.search_products.assert_not_awaited()
        assert not (tmp_path / "common_foods.json").exists()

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

    def test_common_food_usda_hit_is_independent_of_off_failure(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        db = UnifiedFoodDatabase(cache_dir=str(tmp_path))
        monkeypatch.setenv("UNIFIED_DB_COMMON_SLEEP_MS", "0")
        provider = AsyncMock(side_effect=_sr_detail)
        off_search = AsyncMock(side_effect=RuntimeError("must not be called"))
        monkeypatch.setattr(db.usda_client, "get_food_details", provider)
        db.off_client = MagicMock(search_products=off_search)
        results = asyncio.run(db.get_common_foods_database())
        assert len(results) == 23
        assert results["chicken_breast"].source == "USDA FoodData Central"
        assert results["chicken_breast"].source_id == "171477"
        assert provider.await_args_list == [call(fid) for fid in COMMON_FOODS_MANIFEST.values()]
        off_search.assert_not_awaited()
        assert db._memory_cache == {}


@pytest.mark.parametrize("unsafe", [False, True])
def test_competing_uncoordinated_writer_is_never_overwritten(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, unsafe: bool
) -> None:
    db = UnifiedFoodDatabase(str(tmp_path))
    target = tmp_path / "common_foods.json"

    async def acquire() -> dict[str, object]:
        if unsafe:
            target.symlink_to(tmp_path / "absent")
        else:
            target.write_bytes(b"unmanaged")
        return _valid_common_foods_envelope()

    monkeypatch.setattr(db, "_acquire_common_foods_envelope", acquire)
    try:
        with pytest.raises(
            CommonFoodsCacheAdmissionError, match="not a regular file|changed during acquisition"
        ):
            asyncio.run(db.get_common_foods_database())
        if unsafe:
            assert target.is_symlink()
        else:
            assert target.read_bytes() == b"unmanaged"
    finally:
        asyncio.run(db.close())
