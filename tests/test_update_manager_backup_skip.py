import asyncio
import json
from pathlib import Path

from tests.helpers.fast_update_stubs import make_common_foods_envelope

from core.food_apis.update_manager import DatabaseUpdateManager


def test_load_backup_skips_malformed(tmp_path: Path) -> None:
    """A malformed row invalidates the whole source snapshot."""

    async def exercise() -> None:
        mgr = DatabaseUpdateManager(cache_dir=tmp_path)
        envelope = make_common_foods_envelope()
        data = envelope["items"]
        backup_file = tmp_path / "usda_backup_1.json"
        backup_file.write_text(json.dumps(envelope), encoding="utf-8")
        assert set(await mgr._load_backup("usda", "1")) == set(data)

        data["broken"] = {"name": "X"}
        backup_file.write_text(json.dumps(envelope), encoding="utf-8")
        assert await mgr._load_backup("usda", "1") == {}

    asyncio.run(exercise())


def test_load_backup_handles_corrupt_json(tmp_path: Path) -> None:
    """Verify that _load_backup handles corrupt JSON files without raising."""
    cache_dir = tmp_path
    mgr = DatabaseUpdateManager(cache_dir=cache_dir)

    backup_file = cache_dir / "usda_backup_1.json"
    backup_file.write_text("}{ invalid", encoding="utf-8")

    foods = asyncio.run(mgr._load_backup("usda", "1"))
    assert isinstance(foods, dict)
    assert len(foods) == 0


def test_load_backup_handles_empty_file(tmp_path: Path) -> None:
    """Verify that _load_backup handles empty files without raising."""
    cache_dir = tmp_path
    mgr = DatabaseUpdateManager(cache_dir=cache_dir)

    backup_file = cache_dir / "usda_backup_1.json"
    backup_file.write_text("", encoding="utf-8")

    foods = asyncio.run(mgr._load_backup("usda", "1"))
    assert isinstance(foods, dict)
    assert len(foods) == 0
