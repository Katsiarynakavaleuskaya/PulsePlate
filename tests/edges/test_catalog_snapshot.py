"""Exercise the real PRO engines without changing their default inputs."""

from __future__ import annotations

import os
import random
from collections.abc import Callable, Iterator
from contextlib import contextmanager, nullcontext
from decimal import Decimal
from pathlib import Path
from unittest.mock import create_autospec

import pytest

from core import recipe_db_new
from core.food_db_new import FoodDB
from core.food_sources.catalog_batch import Batch, Catalog, Food, candidate, controls, digest
from core.food_sources.catalog_postgres import RehearsalError, Store
from core.food_sources.catalog_snapshot import Pin, Snapshots, Unavailable
from core.food_sources.snapshot_manager import SnapshotIntegrityError
from core.recipe_db_new import RecipeDB
from core.weekly_plan_new import build_week

DATA = Path(__file__).parents[2] / "data"


def _store(*catalogs: Catalog) -> Store:
    store = create_autospec(Store, instance=True)
    store.publication.side_effect = lambda generation: nullcontext(lambda: catalogs[generation - 1])
    result: Store = store
    return result


def test_fixed_seed_week_and_pinned_readers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    fixed = controls(DATA)
    first = candidate(Batch(source="synthetic", version=1, rows=fixed.rows), None)
    yogurt = fixed.rows[2]
    assert isinstance(yogurt, Food)
    correction = yogurt.model_copy(
        update={
            "gtin": "012345678901",
            "values": tuple(
                n.model_copy(update={"value": Decimal(25)}) if n.field == "VitD_IU" else n
                for n in yogurt.values
            ),
        }
    )
    second = candidate(Batch(source="synthetic", version=2, rows=(correction,)), first)
    store = _store(first, second)
    snapshots = Snapshots(tmp_path / "snapshots")
    with pytest.raises(Unavailable, match="no_verified_generation"):
        snapshots.pin()
    snapshots.publish(store, 1, "synthetic")
    pinned = snapshots.pin()
    baseline = FoodDB(str(DATA / "food_db_new.csv"))
    reference = RecipeDB(str(DATA / "recipes_new.csv"), baseline)
    monkeypatch.setattr(recipe_db_new, "random", random.Random(19))
    expected = build_week({"kcal": 2000}, [], "en", baseline, reference)
    monkeypatch.setattr(recipe_db_new, "random", random.Random(19))
    foods, recipes = pinned.planner_inputs("synthetic")
    snapshots.publish(store, 2, "synthetic")
    actual = build_week({"kcal": 2000}, [], "en", foods, recipes)
    assert len(actual["daily_menus"]) == 7
    assert actual == expected and actual["shopping_list"]["oats"] > 0
    assert pinned.card("synthetic", "greek_yogurt") == yogurt
    assert snapshots.pin().barcode("012345678901") == correction
    assert snapshots.pin().contribution("synthetic", ("oatmeal_breakfast",), "VitD_IU") == (
        "complete",
        Decimal("37.5"),
    )
    snapshots.activate(store, 1, "synthetic")
    assert snapshots.pin() == pinned
    assert not (tmp_path / "cache").exists()


def test_corruption_and_unavailable_projection_preserve_pointer(tmp_path: Path) -> None:
    fixed = controls(DATA)
    first = candidate(fixed, None)
    second = candidate(Batch(source="synthetic", version=1, rows=fixed.rows), first)
    store = _store(first, second)
    snapshots = Snapshots(tmp_path)
    snapshots.publish(store, 1, "pro_control")
    other = tmp_path / digest(second)
    other.write_bytes(b"X" * len(second.model_dump_json().encode()))
    with pytest.raises(SnapshotIntegrityError, match="Checksum mismatch"):
        snapshots.publish(store, 2, "pro_control")
    with pytest.raises(Unavailable, match="snapshot_corrupt"):
        snapshots.activate(store, 2, "pro_control")
    assert snapshots.pin().catalog == first
    with pytest.raises(Unavailable, match="unknown_food"):
        snapshots.pin().card("synthetic", "oats")
    with pytest.raises(Unavailable, match="incomplete_projection"):
        snapshots.publish(store, 1, "synthetic")
    with pytest.raises(Unavailable, match="invalid_reference"):
        snapshots.pin("../other")
    with pytest.raises(Unavailable, match="invalid_snapshot"):
        snapshots.pin("0" * 64)
    other.unlink()
    other.symlink_to(tmp_path / digest(first))
    with pytest.raises(Unavailable, match="invalid_snapshot"):
        snapshots.publish(store, 2, "synthetic")
    assert snapshots.pin().catalog == first


def test_projection_rejects_ambiguous_slugs_and_duplicate_barcode() -> None:
    fixed = controls(DATA)
    food = fixed.rows[0]
    assert isinstance(food, Food)
    first = food.model_copy(update={"gtin": "12345678"})
    second = first.model_copy(update={"key": "different"})
    catalog = candidate(
        Batch(source="synthetic", version=1, rows=(first, second, *fixed.rows[1:])), None
    )
    reader = Pin(catalog)
    with pytest.raises(Unavailable, match="lossy_identity"):
        reader.planner_inputs("synthetic")
    with pytest.raises(Unavailable, match="ambiguous_gtin"):
        reader.barcode("12345678")


@pytest.mark.parametrize("failure_at", [1, 2, 3])
def test_interrupted_snapshot_can_be_retried(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure_at: int
) -> None:
    fixed = controls(DATA)
    first = candidate(fixed, None)
    second = candidate(Batch(source="synthetic", version=1, rows=fixed.rows), first)
    store = _store(first, second)
    snapshots = Snapshots(tmp_path)
    original = snapshots.publish(store, 1, "pro_control")
    calls = 0
    sync = os.fsync

    def interrupt(fd: int) -> None:
        nonlocal calls
        calls += 1
        if calls == failure_at:
            raise OSError("interrupted")
        sync(fd)

    with monkeypatch.context() as patch:
        patch.setattr(os, "fsync", interrupt)
        with pytest.raises(OSError, match="interrupted"):
            snapshots.publish(store, 2, "pro_control")
    assert snapshots.pin().catalog == first
    expected = {original, "current"}
    if failure_at >= 2:
        expected.add(digest(second))
    assert {path.name for path in tmp_path.iterdir()} == expected
    assert snapshots.publish(store, 2, "pro_control") == digest(second)
    assert snapshots.pin().catalog == second


def test_concurrent_corrupt_winner_is_never_overwritten(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    catalog = candidate(controls(DATA), None)
    snapshots = Snapshots(tmp_path)
    link = os.link

    def race(source: str, destination: Path) -> None:
        destination.write_bytes(b"partial")
        link(source, destination)

    monkeypatch.setattr(os, "link", race)
    with pytest.raises(SnapshotIntegrityError, match="Size mismatch"):
        snapshots.publish(_store(catalog), 1, "pro_control")
    assert (tmp_path / digest(catalog)).read_bytes() == b"partial"
    assert not (tmp_path / "current").exists()


def test_publication_cannot_switch_digest_between_reads(tmp_path: Path) -> None:
    first = candidate(controls(DATA), None)
    second = candidate(Batch(source="synthetic", version=1, rows=controls(DATA).rows), first)
    other = candidate(Batch(source="synthetic", version=1, rows=(controls(DATA).rows[0],)), first)
    snapshots = Snapshots(tmp_path)
    original = snapshots.publish(_store(first), 1, "pro_control")
    with pytest.raises(Unavailable, match="generation_changed"):
        snapshots.publish(_store(first, other), 2, "pro_control", expected=digest(second))
    assert not (tmp_path / digest(other)).exists()
    assert digest(snapshots.pin().catalog) == original
    (tmp_path / digest(other)).write_text(other.model_dump_json(), encoding="utf-8")
    store = create_autospec(Store, instance=True)
    reads = iter((second, other))
    store.publication.return_value = nullcontext(lambda: next(reads))
    with pytest.raises(Unavailable, match="generation_changed"):
        snapshots.publish(store, 2, "pro_control")
    assert digest(snapshots.pin().catalog) == original
    with pytest.raises(Unavailable, match="wrong_generation"):
        snapshots.activate(_store(second), 1, "pro_control")


@pytest.mark.parametrize("previous", [False, True])
def test_exit_failure_reverts_only_tentative_pointer(tmp_path: Path, previous: bool) -> None:
    fixed = controls(DATA)
    first = candidate(fixed, None)
    second = candidate(Batch(source="synthetic", version=1, rows=fixed.rows), first)
    snapshots = Snapshots(tmp_path)
    pointer = tmp_path / "current"
    if previous:
        snapshots.publish(_store(first), 1, "pro_control")

    @contextmanager
    def disconnect(generation: int) -> Iterator[Callable[[], Catalog]]:
        yield lambda: second
        assert pointer.read_text() == digest(second)
        with pytest.raises(Unavailable, match="no_verified_generation"):
            snapshots.pin()
        with pytest.raises(RehearsalError, match="busy"):
            snapshots.activate(_store(first, second), 2, "pro_control")
        raise RehearsalError("session_lost")

    store = create_autospec(Store, instance=True)
    store.publication.side_effect = disconnect
    with pytest.raises(RehearsalError, match="session_lost"):
        snapshots.publish(store, 2, "pro_control")
    if previous:
        assert snapshots.pin().catalog == first
    else:
        assert not pointer.exists()
    assert not list(tmp_path.glob("*.previous"))


def test_exit_recovery_respects_intervening_publication(tmp_path: Path) -> None:
    fixed = candidate(controls(DATA), None)
    snapshots = Snapshots(tmp_path)
    pointer = tmp_path / "current"
    newer = tmp_path / "other"
    newer.write_text(digest(fixed), encoding="ascii")
    original = newer.stat()

    @contextmanager
    def replaced(generation: int) -> Iterator[Callable[[], Catalog]]:
        yield lambda: fixed
        os.replace(newer, pointer)
        raise RehearsalError("session_lost")

    store = create_autospec(Store, instance=True)
    store.publication.side_effect = replaced
    with pytest.raises(RehearsalError, match="session_lost"):
        snapshots.publish(store, 1, "pro_control")
    assert os.path.samestat(original, pointer.stat())


def test_recovery_failure_retains_original_error_and_pointer_backup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fixed = controls(DATA)
    first = candidate(fixed, None)
    second = candidate(Batch(source="synthetic", version=1, rows=fixed.rows), first)
    snapshots = Snapshots(tmp_path)
    snapshots.publish(_store(first), 1, "pro_control")
    replace = os.replace

    def fail_after_swap(source: str | Path, destination: Path) -> None:
        if str(source).endswith(".previous"):
            raise OSError("restore_failure")
        replace(source, destination)
        raise RehearsalError("interrupted_swap")

    monkeypatch.setattr(os, "replace", fail_after_swap)
    with pytest.raises(RehearsalError, match="interrupted_swap") as failure:
        snapshots.publish(_store(first, second), 2, "pro_control")
    assert "pointer recovery failed" in failure.value.__notes__[0]
    (backup,) = tmp_path.glob("*.previous")
    assert backup.read_text() == digest(first)


@pytest.mark.parametrize("kind", ["directory", "dangling_link"])
def test_publication_never_replaces_a_nonregular_pointer(tmp_path: Path, kind: str) -> None:
    first = candidate(controls(DATA), None)
    pointer = tmp_path / "current"
    if kind == "directory":
        pointer.mkdir()
    else:
        pointer.symlink_to(tmp_path / "missing")
    before = pointer.lstat()
    with pytest.raises(Unavailable, match="invalid_reference"):
        Snapshots(tmp_path).publish(_store(first), 1, "pro_control")
    assert os.path.samestat(before, pointer.lstat())
