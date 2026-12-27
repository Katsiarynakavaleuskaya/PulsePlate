"""Finite offline rehearsal inputs. External catalogs have no admission path here."""

from __future__ import annotations

import csv
import hashlib
import io
from collections import Counter
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Literal, TypeAlias, cast

from pydantic import BaseModel, ConfigDict, Field

from core.food_db_new import MICRO_KEYS

PRO_FIELDS = ("protein_g", "fat_g", "carbs_g", "fiber_g", *MICRO_KEYS)
UNITS = {
    key: key.rsplit("_", 1)[1]
    for key in (*PRO_FIELDS, "B6_mg", "Se_ug", "Zn_mg", "VitA_RAE_ug", "VitC_mg")
}
MAX_BYTES = 1024 * 1024
MAX_CATALOG_BYTES = 16 * MAX_BYTES
MAX_ENTRIES = 4096
MAX_LINKS = 16384
Key = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")]
Source = Literal["pro_control", "synthetic"]
Identity: TypeAlias = tuple[str, str, str]
Mass = Annotated[Decimal, Field(gt=0, max_digits=15, decimal_places=8)]


class Frozen(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True, allow_inf_nan=False)


class Nutrient(Frozen):
    field: str
    unit: str
    value: Annotated[Decimal, Field(ge=0, max_digits=18, decimal_places=10)] | None
    status: Literal["reported", "measured", "partial", "missing"] = "reported"
    method: Key | None = None


class Ingredient(Frozen):
    food: Key
    grams: Mass
    unit: Literal["g"] = "g"


class Record(Frozen):
    key: Key
    name: Key


class Food(Record):
    kind: Literal["food"] = "food"
    group: Key
    per_g: Mass
    values: tuple[Nutrient, ...]
    flags: tuple[str, ...] = ()
    price: Decimal | None = Field(default=None, ge=0, max_digits=10, decimal_places=2)
    gtin: str | None = Field(default=None, pattern=r"^(?:[0-9]{8}|[0-9]{12,14})$")


Meal = Literal["breakfast", "lunch", "dinner", "snack"]


class Recipe(Record):
    kind: Literal["recipe"] = "recipe"
    meal: Meal
    ingredients: tuple[Ingredient, ...]
    flags: tuple[str, ...] = ()
    yield_g: Mass | None = None


class Portion(Record):
    kind: Literal["portion"] = "portion"
    recipe: Key
    size: Literal["S", "M", "L"]
    grams: Mass


class MenuItem(Record):
    """Only synthetic chain data with an explicit food identity may be rehearsed."""

    kind: Literal["menu"] = "menu"
    chain: Literal["sandbox_chain"]
    food: Key
    serving_size_g: Mass


Row = Annotated[Food | Recipe | Portion | MenuItem, Field(discriminator="kind")]


class Batch(Frozen):
    schema_version: Literal["foodpg01.v1"] = "foodpg01.v1"
    source: Source
    version: int = Field(ge=1, le=2147483647)
    rows: tuple[Row, ...] = Field(min_length=1, max_length=256)


class Revision(Frozen):
    source: Source
    version: int = Field(gt=0, le=2147483647)


class BatchRevision(Revision):
    batch_digest: str = Field(pattern=r"^[a-f0-9]{64}$")


class Entry(Revision):
    row: Row

    @property
    def identity(self) -> Identity:
        return self.source, self.row.kind, self.row.key


class Outcome(Frozen):
    kind: str
    ordinal: int
    key: Key
    result: Literal["added", "updated", "unchanged", "rejected"]
    reason: str | None = None


class Catalog(BatchRevision):
    schema_version: Literal["foodpg01.v1"] = "foodpg01.v1"
    generation: int = Field(gt=0)
    revisions: tuple[BatchRevision, ...]
    entries: tuple[Entry, ...]
    holds: tuple[Identity, ...]
    outcomes: tuple[Outcome, ...]

    @property
    def visible(self) -> tuple[Entry, ...]:
        blocked = set(self.holds)
        return tuple(item for item in self.entries if item.identity not in blocked)


def digest(model: Frozen) -> str:
    return hashlib.sha256(model.model_dump_json().encode()).hexdigest()


def dependencies(entry: Entry) -> tuple[Identity, ...]:
    row = entry.row
    if isinstance(row, Recipe):
        return tuple((entry.source, "food", part.food) for part in row.ingredients)
    if isinstance(row, Portion):
        return ((entry.source, "recipe", row.recipe),)
    if isinstance(row, MenuItem):
        return ((entry.source, "food", row.food),)
    return ()


def _propagate_holds(entries: tuple[Entry, ...], holds: set[Identity]) -> None:
    # Topological order. A repaired parent alone cannot reauthorize an old child.
    for kind in ("recipe", "menu", "portion"):
        for entry in entries:
            if entry.row.kind == kind and holds.intersection(dependencies(entry)):
                holds.add(entry.identity)


def _reason(row: Row) -> str | None:
    if isinstance(row, Food):
        if not row.values or len({n.field for n in row.values}) != len(row.values):
            return "invalid_nutrient_set"
        for n in row.values:
            if (n.value is None) != (n.status == "missing"):
                return "missing_status"
            if (n.status == "measured") != (n.method is not None):
                return "measurement_method"
    if isinstance(row, Recipe):
        if not row.ingredients or len({i.food for i in row.ingredients}) != len(row.ingredients):
            return "invalid_composition"
    return None


def candidate(batch: Batch, previous: Catalog | None) -> Catalog:
    """Merge a bounded delta, retaining old records separately from eligibility."""
    if len(batch.model_dump_json().encode()) > MAX_BYTES:
        raise ValueError("input_limit")
    if any(
        UNITS.get(n.field) != n.unit
        for food in batch.rows
        if isinstance(food, Food)
        for n in food.values
    ):
        raise ValueError("unit_or_field_drift")

    entries = {e.identity: e for e in previous.entries} if previous else {}
    holds = set(previous.holds) if previous else set()
    counts = Counter((r.kind, r.key) for r in batch.rows)
    ordinals: Counter[str] = Counter()
    outcomes: list[Outcome] = []
    pending: list[tuple[int, Entry]] = []
    for row in batch.rows:
        ordinals[row.kind] += 1
        pending.append(
            (ordinals[row.kind], Entry(source=batch.source, version=batch.version, row=row))
        )

    for kind in ("food", "recipe", "menu", "portion"):
        for ordinal, item in pending:
            if item.row.kind != kind:
                continue
            identity = item.identity
            prior = entries.get(identity)
            reason = _reason(item.row)
            if counts[(kind, item.row.key)] != 1:
                reason = "duplicate_key"
            elif any(key in holds or key not in entries for key in dependencies(item)):
                reason = "missing_dependency"
            elif isinstance(item.row, Portion):
                recipe = entries[(batch.source, "recipe", item.row.recipe)]
                if holds.intersection(dependencies(recipe)):
                    reason = "missing_dependency"
            result: Literal["added", "updated", "unchanged", "rejected"]
            if reason:
                holds.add(identity)
                result = "rejected"
            else:
                if prior is None:
                    result = "added"
                elif prior.row.model_dump_json() == item.row.model_dump_json():
                    result = "unchanged"
                else:
                    result = "updated"
                entries[identity] = item
                holds.discard(identity)
            outcomes.append(
                Outcome(kind=kind, ordinal=ordinal, key=item.row.key, result=result, reason=reason)
            )
    _propagate_holds(tuple(entries.values()), holds)
    revisions = {v.source: v for v in previous.revisions} if previous else {}
    revisions[batch.source] = BatchRevision(
        source=batch.source, version=batch.version, batch_digest=digest(batch)
    )
    catalog = Catalog(
        revisions=tuple(revisions.values()),
        generation=previous.generation + 1 if previous else 1,
        batch_digest=digest(batch),
        source=batch.source,
        version=batch.version,
        entries=tuple(entries.values()),
        holds=tuple(sorted(holds)),
        outcomes=tuple(outcomes),
    )
    validate_catalog(catalog)
    return catalog


def validate_catalog(catalog: Catalog) -> None:
    """Check the stored graph before any fallback-prone consumers see it."""
    revisions = {r.source: r for r in catalog.revisions}
    current = revisions.get(catalog.source)
    if (
        not current
        or current.version != catalog.version
        or current.batch_digest != catalog.batch_digest
        or len(revisions) != len(catalog.revisions)
        or sum(r.version for r in catalog.revisions) != catalog.generation
    ):
        raise ValueError("invalid_revision")
    keys = {e.identity for e in catalog.entries}
    if len(keys) != len(catalog.entries):
        raise ValueError("ambiguous_identity")
    blocked = set(catalog.holds)
    _propagate_holds(catalog.entries, blocked)
    if tuple(sorted(blocked)) != catalog.holds:
        raise ValueError("incomplete_holds")
    links = 0
    for entry in catalog.entries:
        if entry.source not in revisions or entry.version > revisions[entry.source].version:
            raise ValueError("invalid_entry_version")
        if _reason(entry.row) or not keys.issuperset(dependencies(entry)):
            raise ValueError("invalid_entry")
        if isinstance(entry.row, Food) and any(
            UNITS.get(n.field) != n.unit for n in entry.row.values
        ):
            raise ValueError("invalid_units")
        links += len(dependencies(entry))
    if (
        links > MAX_LINKS
        or len(keys) + len(catalog.holds) > MAX_ENTRIES
        or len(catalog.model_dump_json().encode()) > MAX_CATALOG_BYTES
    ):
        raise ValueError("snapshot_limit")


def _csv(path: Path, expected: str) -> csv.DictReader[str]:
    with path.open("rb") as stream:
        raw = stream.read(MAX_BYTES + 1)
    if hashlib.sha256(raw).hexdigest() != expected:
        raise ValueError("control_source_changed")
    return csv.DictReader(io.StringIO(raw.decode("utf-8")))


def controls(data: Path) -> Batch:
    """Only this fixed two-file fixture uses its reviewed slugs as keys."""
    # Public repository input SHA-256 values for the two control CSVs.
    foods = _csv(
        data / "food_db_new.csv",
        "d517be840bb3473abd441623cfc2a269d5975c3091a628eb8560f775debce6ad",  # pragma: allowlist secret
    )
    recipes = _csv(
        data / "recipes_new.csv",
        "ce58c97402adfa5bad9d5f09bc1c332776febfe6781fdc182ab454497228a487",  # pragma: allowlist secret
    )
    rows: list[Row] = []
    for food in foods:
        rows.append(
            Food(
                key=food["name"],
                name=food["name"],
                group=food["group"],
                per_g=Decimal(food["per_g"]),
                price=Decimal(food["price"]),
                flags=tuple(food["flags"].split(";")),
                values=tuple(
                    Nutrient(field=k, unit=UNITS[k], value=Decimal(food[k])) for k in PRO_FIELDS
                ),
            )
        )
    for recipe in recipes:
        parts = (part.split(":") for part in recipe["ingredients"].split(";"))
        rows.append(
            Recipe(
                key=recipe["name"],
                name=recipe["name"],
                meal=cast(Meal, recipe["meal"]),
                ingredients=tuple(Ingredient(food=k, grams=Decimal(g)) for k, g in parts),
                flags=tuple(recipe["tags"].split(";")),
            )
        )
    return Batch(source="pro_control", version=1, rows=tuple(rows))
