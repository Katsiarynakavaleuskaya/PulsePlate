"""Typed, immutable v2 rehearsal graph. No v1 decoding or external ingestion."""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from decimal import Decimal
from hashlib import sha256
from typing import Annotated, Literal, TypeAlias

from pydantic import Field, TypeAdapter

from .catalog_batch import MAX_BYTES, UNITS, Frozen, Mass, Nutrient

MAX_RECORDS = 120_000
MAX_EDGES = 600_000
MAX_SIZE = 1 << 30
MAX_ROWS = 256
Id = Annotated[str, Field(pattern=r"^[A-Za-z0-9][a-zA-Z0-9_.:-]{0,254}$")]
Hash = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
Version = Annotated[int, Field(gt=0, le=2147483647)]
Size = Literal["S", "M", "L"]
Label = Annotated[str, Field(min_length=1, max_length=2048)]


class Base(Frozen):
    id: Id
    revision: Version
    name: Label

    @property
    def checksum(self) -> str:
        return sha256(self.model_dump_json().encode()).hexdigest()


class Profile(Base):
    source: Literal["fixture_profiles"] = "fixture_profiles"
    kind: Literal["profile"] = "profile"
    food_id: Id
    dataset: Id
    release: Id
    variant: Id
    registry: Hash
    evidence: Hash
    per_g: Mass
    nutrient: Nutrient


class Ingredient(Frozen):
    component_id: Id
    profile_id: Id
    revision: Version
    checksum: Hash
    food_id: Id
    evidence: Hash
    grams: Mass
    origin: Label
    basis: Literal["edible_g"] = "edible_g"
    independent: bool = False


class Composition(Base):
    source: Literal["fixture_recipes"] = "fixture_recipes"
    kind: Literal["composition"] = "composition"
    recipe: Id
    size: Size
    ingredients: tuple[Ingredient, ...] = Field(min_length=1, max_length=256)


class Portion(Base):
    source: Literal["fixture_recipes"] = "fixture_recipes"
    kind: Literal["portion"] = "portion"
    composition: Id
    composition_checksum: Hash
    composition_revision: Version
    size: Size
    grams: Mass


Row: TypeAlias = Profile | Composition | Portion
_CODEC: TypeAdapter[Row] = TypeAdapter(Annotated[Row, Field(discriminator="kind")])
_ORDER = {"profile": 0, "composition": 1, "portion": 2}


def key(kind: str, original: str, revision: int) -> str:
    """Original case is retained in the payload. The derived key fits v1's alphabet."""
    return "r" + sha256(f"{kind}/{revision}/{original}".encode()).hexdigest()[:63]


def encode(row: Row) -> bytes:
    encoded: bytes = row.model_dump_json().encode() + b"\n"
    return encoded


def decode(line: bytes) -> Row:
    row: Row = _CODEC.validate_json(line)
    if encode(row) != line:
        raise ValueError("noncanonical_record")
    return row


@dataclass(frozen=True)
class Edge:
    position: int
    target_source: str
    target_kind: str
    target_key: str
    revision: int
    checksum: str
    grams: Decimal
    component: str
    food_id: str
    evidence: str


def edges(row: Row) -> Iterator[Edge]:
    if isinstance(row, Composition):
        for position, item in enumerate(row.ingredients, 1):
            yield Edge(
                position,
                "fixture_profiles",
                "profile",
                key("profile", item.profile_id, item.revision),
                item.revision,
                item.checksum,
                item.grams,
                item.component_id,
                item.food_id,
                item.evidence,
            )
    elif isinstance(row, Portion):
        yield Edge(
            1,
            "fixture_recipes",
            "composition",
            key("composition", row.composition, row.composition_revision),
            row.composition_revision,
            row.composition_checksum,
            row.grams,
            row.id,
            "",
            "",
        )


class Part(Frozen):
    count: int = Field(ge=1, le=MAX_ROWS)
    size: int = Field(ge=1, le=MAX_BYTES)
    digest: Hash


class Manifest(Frozen):
    schema_version: Literal["foodpg02d.v2"]
    generation: Version
    predecessor: Hash | None
    registry: Hash
    sources: tuple[Hash, Hash]
    fingerprint: Hash
    records: int = Field(ge=1, le=MAX_RECORDS)
    links: int = Field(ge=1, le=MAX_EDGES)
    size: int = Field(ge=1, le=MAX_SIZE)
    parts: tuple[Part, ...] = Field(min_length=1, max_length=MAX_RECORDS)

    @property
    def digest(self) -> str:
        return sha256(self.model_dump_json().encode()).hexdigest()


class Permit(Frozen):
    """From the independent fixture controller, never parsed from the release."""

    operation: Literal["isolated.synthetic.v2"]
    manifest_sha256: Hash

    def admit(self, manifest: Manifest) -> None:
        if (
            type(manifest) is not Manifest
            or self.operation != "isolated.synthetic.v2"
            or self.manifest_sha256 != manifest.digest
            or sum(part.count for part in manifest.parts) != manifest.records
            or sum(part.size for part in manifest.parts) != manifest.size
            or (manifest.generation == 1) != (manifest.predecessor is None)
        ):
            raise ValueError("unapproved_release")
        # model_copy and model_construct can bypass even frozen field validators.
        Manifest.model_validate_json(manifest.model_dump_json())


def bounded(records: int, links: int, size: int) -> None:
    if records > MAX_RECORDS or links > MAX_EDGES or size > MAX_SIZE:
        raise ValueError("release_limit")


def chunks(rows: Iterable[Row], limit: int = MAX_ROWS) -> Iterator[bytes]:
    if not 1 <= limit <= MAX_ROWS:
        raise ValueError("part_limit")
    block = bytearray()
    count = 0
    for row in rows:
        line = encode(row)
        if len(line) > MAX_BYTES:
            raise ValueError("record_limit")
        if block and (count == limit or len(block) + len(line) > MAX_BYTES):
            yield bytes(block)
            block.clear()
            count = 0
        block.extend(line)
        count += 1
    if block:
        yield bytes(block)


def parse_part(data: bytes, part: Part) -> Iterator[Row]:
    if (
        len(data) != part.size
        or data.count(b"\n") != part.count
        or sha256(data).hexdigest() != part.digest
        or not data.endswith(b"\n")
    ):
        raise ValueError("wrong_part")
    for line in data.splitlines(keepends=True):
        yield decode(line)


@dataclass(frozen=True)
class Totals:
    profiles: int
    compositions: int
    portions: int
    grams: Decimal
    contribution: Decimal | None
    status: str


class Audit:
    """One pass over ordered rows. Retain only the two compact target indexes."""

    def __init__(self, registry: str, selected: frozenset[str] | None = None) -> None:
        self.registry = registry
        self.selected = selected
        self.profiles: dict[str, tuple[Profile, str]] = {}
        self.recipes: dict[str, tuple[str, str, int, str]] = {}
        self.portions: set[str] = set()
        self.keys: set[str] = set()
        self.field: tuple[str, str] | None = None
        self.previous: tuple[int, str] = (-1, "")
        self.records = self.links = self.size = 0
        self.grams = Decimal(0)
        self.total: Decimal | None = None
        self.partial = False
        self.hash = sha256()
        self.sources = (sha256(), sha256())

    def add(self, row: Row, line: bytes) -> None:
        order = (_ORDER[row.kind], row.id)
        technical = key(row.kind, row.id, row.revision)
        if order <= self.previous or technical in self.keys:
            raise ValueError("order_or_duplicate")
        self.previous = order
        self.keys.add(technical)
        self.hash.update(line)
        self.sources[int(row.kind != "profile")].update(line)
        self.records += 1
        self.size += len(line)
        if isinstance(row, Profile):
            fact = row.nutrient
            self.field = self.field or (fact.field, fact.unit)
            if (
                self.registry != row.registry
                or self.field != (fact.field, fact.unit)
                or UNITS.get(fact.field) != fact.unit
                or (fact.status == "measured") != (fact.method is not None)
                or (fact.value is None) != (fact.status == "missing")
            ):
                raise ValueError("profile_conflict")
            self.profiles[technical] = (row, row.checksum)
        elif isinstance(row, Composition):
            self.recipes[technical] = (row.id, row.checksum, row.revision, row.size)
            seen: dict[str, bool] = {}
            components: set[str] = set()
            for edge, item in zip(edges(row), row.ingredients, strict=True):
                self.links += 1
                if edge.component in components or (
                    edge.target_key in seen and not (seen[edge.target_key] and item.independent)
                ):
                    raise ValueError("duplicate_component")
                components.add(edge.component)
                seen[edge.target_key] = item.independent
                target = self.profiles.get(edge.target_key)
                if target is None:
                    raise ValueError("missing_profile")
                profile, digest = target
                if (
                    digest != edge.checksum
                    or profile.food_id != edge.food_id
                    or profile.id != item.profile_id
                    or profile.revision != edge.revision
                    or profile.evidence != edge.evidence
                ):
                    raise ValueError("profile_changed")
                if self.selected is None or row.id in self.selected:
                    self.grams += edge.grams
                    nutrient = profile.nutrient
                    self.partial |= nutrient.status in ("missing", "partial")
                    if nutrient.value is not None:
                        self.total = (self.total or Decimal(0)) + (
                            nutrient.value * edge.grams / profile.per_g
                        )
        else:
            self.links += 1
            link = next(edges(row))
            if (
                self.recipes.get(link.target_key)
                != (row.composition, row.composition_checksum, row.composition_revision, row.size)
                or link.target_key in self.portions
            ):
                raise ValueError("composition_changed")
            self.portions.add(link.target_key)
        bounded(self.records, self.links, self.size)

    def finish(self) -> Totals:
        if not self.recipes or self.recipes.keys() != self.portions:
            raise ValueError("incomplete_graph")
        if self.selected is not None and (
            not self.selected or not self.selected <= {v[0] for v in self.recipes.values()}
        ):
            raise ValueError("unknown_composition")
        return Totals(
            len(self.profiles),
            len(self.recipes),
            len(self.portions),
            self.grams,
            self.total,
            "missing" if self.total is None else "partial" if self.partial else "complete",
        )

    def match(self, manifest: Manifest) -> Totals:
        if (
            self.hash.hexdigest() != manifest.fingerprint
            or self.records != manifest.records
            or self.links != manifest.links
            or self.size != manifest.size
            or tuple(h.hexdigest() for h in self.sources) != manifest.sources
        ):
            raise ValueError("wrong_content")
        return self.finish()


def describe(
    rows: Iterable[Row],
    registry: str,
    generation: int = 1,
    predecessor: str | None = None,
    limit: int = MAX_ROWS,
) -> Manifest:
    audit = Audit(registry)
    parts = []
    for block in chunks(rows, limit):
        part = Part(count=block.count(b"\n"), size=len(block), digest=sha256(block).hexdigest())
        parts.append(part)
        for row in parse_part(block, part):
            audit.add(row, encode(row))
    audit.finish()
    return Manifest(
        schema_version="foodpg02d.v2",
        generation=generation,
        predecessor=predecessor,
        registry=registry,
        sources=(audit.sources[0].hexdigest(), audit.sources[1].hexdigest()),
        fingerprint=audit.hash.hexdigest(),
        records=audit.records,
        links=audit.links,
        size=audit.size,
        parts=tuple(parts),
    )
