"""Content-addressed, request-pinned copies outside the mutable source cache."""

from __future__ import annotations

import csv
import hashlib
import os
import re
import tempfile
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from functools import cached_property

from core.food_db_new import FoodDB
from core.recipe_db_new import RecipeDB

from .catalog_batch import (
    MAX_CATALOG_BYTES,
    PRO_FIELDS,
    Catalog,
    Food,
    Recipe,
    Source,
    digest,
    validate_catalog,
)
from .catalog_connection import RehearsalError, directory_lease
from .catalog_postgres import Store
from .snapshot_manager import SnapshotManager, SnapshotMeta


class Unavailable(ValueError):
    """This generation cannot serve the requested scenario."""


@dataclass(frozen=True)
class Pin:
    catalog: Catalog

    @cached_property
    def _food_index(self) -> dict[tuple[Source, str], Food]:
        return {
            (e.source, e.row.key): e.row for e in self.catalog.visible if isinstance(e.row, Food)
        }

    def card(self, source: Source, key: str) -> Food:
        try:
            return self._food_index[(source, key)]
        except KeyError:
            raise Unavailable("unknown_food") from None

    def barcode(self, gtin: str) -> Food:
        matches = [
            item.row
            for item in self.catalog.visible
            if isinstance(item.row, Food) and item.row.gtin == gtin
        ]
        if len(matches) != 1:
            raise Unavailable("missing_or_ambiguous_gtin")
        return matches[0]

    def contribution(
        self, source: Source, recipe_keys: tuple[str, ...], field: str
    ) -> tuple[str, Decimal | None]:
        """Unscaled check of supplied grams. Unknown contributions never become zeros."""
        recipes = {
            e.row.key: e.row
            for e in self.catalog.visible
            if e.source == source and isinstance(e.row, Recipe)
        }
        total: Decimal | None = None
        incomplete = False
        for key in recipe_keys:
            if key not in recipes:
                raise Unavailable("unknown_recipe")
            for part in recipes[key].ingredients:
                food = self.card(source, part.food)
                fact = next((n for n in food.values if n.field == field), None)
                if fact is None or fact.value is None:
                    incomplete = True
                    continue
                incomplete |= fact.status == "partial"
                amount = fact.value * part.grams / food.per_g
                total = amount if total is None else total + amount
        if total is None:
            return "missing", None
        return ("partial" if incomplete else "complete"), total

    def planner_inputs(self, source: Source) -> tuple[FoodDB, RecipeDB]:
        """Project only a lossless PRO subset and materialize both readers together."""
        rows = [e.row for e in self.catalog.visible if e.source == source]
        foods = [r for r in rows if isinstance(r, Food)]
        recipes = [r for r in rows if isinstance(r, Recipe)]
        if not foods or not recipes or any(s == source for s, _, _ in self.catalog.holds):
            raise Unavailable("incomplete_projection")
        # Legacy readers key on names. Limit projection to unambiguous reviewed slugs.
        projection: tuple[Food | Recipe, ...] = (*foods, *recipes)
        for row in projection:
            if row.name != row.key or any(";" in f or f.strip() != f or not f for f in row.flags):
                raise Unavailable("lossy_identity")
        with tempfile.TemporaryDirectory() as directory:
            food_path = Path(directory) / "foods.csv"
            recipe_path = Path(directory) / "recipes.csv"
            with food_path.open("w", newline="", encoding="utf-8") as stream:
                writer = csv.writer(stream)
                writer.writerow(("name", "group", "per_g", *PRO_FIELDS, "flags", "price"))
                for food in foods:
                    values = {
                        n.field: n.value
                        for n in food.values
                        if n.status in ("reported", "measured") and n.value is not None
                    }
                    if (
                        food.price is None
                        or food.per_g != 100
                        or not values.keys() >= set(PRO_FIELDS)
                    ):
                        raise Unavailable("incomplete_nutrition")
                    writer.writerow(
                        (
                            food.key,
                            food.group,
                            food.per_g,
                            *(values[k] for k in PRO_FIELDS),
                            ";".join(food.flags),
                            food.price,
                        )
                    )
            with recipe_path.open("w", newline="", encoding="utf-8") as stream:
                writer = csv.writer(stream)
                writer.writerow(("name", "meal", "ingredients", "tags"))
                for recipe in recipes:
                    parts = ";".join(f"{i.food}:{i.grams}" for i in recipe.ingredients)
                    writer.writerow((recipe.key, recipe.meal, parts, ";".join(recipe.flags)))
            fooddb = FoodDB(str(food_path))
            return fooddb, RecipeDB(str(recipe_path), fooddb)


@contextmanager
def _pointer_change(root: Path, fingerprint: str) -> Iterator[Callable[[], None]]:
    """Retain rollback ownership until the database context has closed successfully."""
    pointer = root / "current"
    raw = fingerprint.encode("ascii")
    with directory_lease(root) as directory_fd:
        with tempfile.NamedTemporaryFile(dir=root, delete=False) as staged:
            candidate = Path(staged.name)
            backup = candidate.with_name(candidate.name + ".previous")
            had_previous = False

            def swap() -> None:
                os.replace(staged.name, pointer)
                os.fsync(directory_fd)

            try:
                staged.write(raw)
                staged.flush()
                os.fsync(staged.fileno())
                if pointer.is_symlink():
                    raise Unavailable("invalid_reference")
                if pointer.exists():
                    if not pointer.is_file():
                        raise Unavailable("invalid_reference")
                    os.link(pointer, backup, follow_symlinks=False)
                    had_previous = True
                yield swap
                if had_previous:
                    backup.unlink()
            except BaseException as failure:
                # The open staged inode distinguishes our rename even from an
                # intervening publication of identical bytes. Never overwrite it.
                try:
                    if candidate.exists():
                        candidate.unlink()
                    elif (
                        pointer.exists()
                        and os.path.samestat(pointer.lstat(), os.fstat(staged.fileno()))
                        and pointer.stat().st_size == len(raw)
                        and pointer.read_bytes() == raw
                    ):
                        if had_previous:
                            os.replace(backup, pointer)
                        else:
                            pointer.unlink()
                        os.fsync(directory_fd)
                    if had_previous:
                        backup.unlink(missing_ok=True)
                except OSError:
                    failure.add_note("pointer recovery failed, inspect private directory")
                raise


@dataclass(frozen=True)
class Snapshots:
    """A private, cooperating single-publisher directory. No cache or network fallback."""

    root: Path

    def pin(self, fingerprint: str | None = None) -> Pin:
        if fingerprint is None:
            pointer = self.root / "current"
            try:
                # Never expose a tentative swap while transaction exit is pending.
                with directory_lease(self.root, shared=True):
                    if (
                        pointer.is_symlink()
                        or not pointer.is_file()
                        or pointer.stat().st_size != 64
                    ):
                        raise Unavailable("no_verified_generation")
                    fingerprint = pointer.read_text(encoding="ascii")
            except (FileNotFoundError, RehearsalError):
                raise Unavailable("no_verified_generation") from None
        if not re.fullmatch("[a-f0-9]{64}", fingerprint):
            raise Unavailable("invalid_reference")
        path = self.root / fingerprint
        if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_CATALOG_BYTES:
            raise Unavailable("invalid_snapshot")
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != fingerprint:
            raise Unavailable("snapshot_corrupt")
        catalog = Catalog.model_validate_json(raw)
        validate_catalog(catalog)
        if digest(catalog) != fingerprint:
            raise Unavailable("noncanonical_snapshot")
        return Pin(catalog)

    def _export(self, catalog: Catalog, fingerprint: str) -> None:
        raw = catalog.model_dump_json().encode()
        manager = SnapshotManager(self.root)
        target = self.root / fingerprint
        meta = SnapshotMeta(
            source="foodpg01",
            snapshot_date=datetime.now(timezone.utc).date(),
            file_path=target,
            checksum_sha256=fingerprint,
            record_count=len(catalog.entries),
            size_bytes=len(raw),
        )
        if not target.exists() and not target.is_symlink():
            with tempfile.NamedTemporaryFile(dir=self.root) as out:
                out.write(raw)
                out.flush()
                os.fsync(out.fileno())
                manager.validate_snapshot(replace(meta, file_path=Path(out.name)))
                try:
                    os.link(out.name, target)
                except FileExistsError:
                    # A concurrent winner still has to pass the exact-byte check below.
                    pass
        if target.is_symlink() or not target.is_file():
            raise Unavailable("invalid_snapshot")
        manager.validate_snapshot(meta)

    def publish(
        self, store: Store, generation: int, source: Source, *, expected: str | None = None
    ) -> str:
        return self._select(store, generation, source, expected, export=True)

    def activate(
        self, store: Store, generation: int, source: Source, *, expected: str | None = None
    ) -> None:
        """Also used to roll back to a prior verified generation."""
        self._select(store, generation, source, expected, export=False)

    def _select(
        self, store: Store, generation: int, source: Source, expected: str | None, *, export: bool
    ) -> str:
        # Exit the DB context before acknowledging the pointer change. An exit
        # failure is delivered to the still-held local rollback context.
        with ExitStack() as pending, store.publication(generation) as read:
            catalog = read()
            if catalog.generation != generation:
                raise Unavailable("wrong_generation")
            fingerprint: str = digest(catalog)
            if expected is not None and expected != fingerprint:
                raise Unavailable("generation_changed")
            if export:
                self._export(catalog, fingerprint)
            self.pin(fingerprint).planner_inputs(source)
            swap = pending.enter_context(_pointer_change(self.root, fingerprint))
            if digest(read()) != fingerprint:
                raise Unavailable("generation_changed")
            swap()
        return fingerprint
