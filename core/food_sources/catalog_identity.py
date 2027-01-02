"""Offline identity decisions. A source can propose a food ID, never approve one."""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal
from hashlib import sha256
from typing import Annotated, Literal

from pydantic import Field

from .catalog_batch import Frozen, Mass

MAX_COMPONENTS = 4096
ReviewVersion = Annotated[int, Field(ge=1, le=2147483647)]

ID = Annotated[
    str, Field(pattern=r"^[^\s\x00-\x1f](?:[^\x00-\x1f]*[^\s\x00-\x1f])?$", max_length=255)
]
Digest = Annotated[str, Field(pattern="^[a-f0-9]{64}$")]
Status = Literal["REJECT", "HOLD", "RESOLVED"]


class ProfileRef(Frozen):
    source: Literal["USDA", "fixture_profiles"]
    dataset: ID
    release: ID
    external: ID
    revision: ID
    checksum: Digest


class Variant(Frozen):
    """Reviewers must explicitly supply 'n/a' or 'absent' when applicable."""

    species: ID
    part: ID
    state: ID
    method: ID
    salted: ID
    fortified: ID
    region: ID
    brand: ID


class FoodDB(Frozen):
    version: ID
    foods: dict[ID, Variant]


class Binding(Frozen):
    version: ReviewVersion
    ref: ProfileRef
    food_id: ID
    attributes: Variant
    evidence: Digest
    revoked: bool = False


class DishReview(Frozen):
    """Independent approval of one original composition, including its size."""

    composition: ID
    recipe: ID
    size: Literal["S", "M", "L"]
    version: ID
    variant: ID
    evidence: Digest


class ConversionReview(Frozen):
    unit: ID
    reference: ID
    edible_g: Mass
    evidence: Digest


class Attestation(Frozen):
    """Independent witness of one exact composition component and input payload."""

    ref: ProfileRef
    attributes: Variant
    checked_binding: ReviewVersion
    checked_evidence: Digest
    conversion: ConversionReview | None = None
    dish: DishReview | None = None
    iodine_evidence: Digest | None = None


class Bindings(Frozen):
    version: ID
    fooddb_version: ID
    bindings: tuple[Binding, ...]
    occurrences: dict[Digest, Attestation]


@dataclass(frozen=True)
class Decision:
    identity: Status
    reasons: tuple[str, ...]
    food_id: str | None
    evidence: str | None
    restrictions: tuple[str, ...]

    @property
    def publishable(self) -> bool:
        return self.identity == "RESOLVED" and not self.restrictions


def parse_pairs(value: str) -> list[tuple[str, Decimal]]:
    if value.count(";") >= MAX_COMPONENTS:
        raise ValueError("component_limit")
    pairs = []
    for raw in value.split(";"):
        match = re.fullmatch(r"\s*([0-9]{1,32})\s*=\s*([0-9]{1,7}(?:[.,][0-9]{1,8})?)\s*", raw)
        if not match or Decimal(match[2].replace(",", ".")) <= 0:
            raise ValueError("invalid_pair")
        pairs.append((match[1], Decimal(match[2].replace(",", "."))))
    return pairs


class Registry:
    """Bound once to independent approvals, reused across all occurrences."""

    def __init__(self, catalog: FoodDB, rules: Bindings) -> None:
        if catalog.version != rules.fooddb_version:
            raise ValueError("registry_conflict")
        self.version = rules.version
        self.foods = dict(catalog.foods)
        self.witnesses = dict(rules.occurrences)
        self.index: dict[ProfileRef, list[Binding]] = defaultdict(list)
        for binding in rules.bindings:
            self.index[binding.ref].append(binding)

    def history(self, previous: dict[str, tuple[int, str]]) -> dict[str, tuple[int, str]]:
        """Preserve retired versions across absent deliveries and prohibit silent rewrites."""
        records = {name: (version, "") for name, (version, _) in previous.items()}
        for ref, matches in self.index.items():
            name = sha256(ref.model_dump_json().encode()).hexdigest()
            version = max(b.version for b in matches)
            content = sha256(
                "\n".join(sorted(b.model_dump_json() for b in matches)).encode()
            ).hexdigest()
            prior, digest = previous.get(name, (0, ""))
            if version < prior or (version == prior and content != digest):
                raise ValueError("binding_version_conflict")
            records[name] = version, content
        return records

    def current(self, witness: Attestation) -> bool:
        rules = self.index.get(witness.ref, [])
        return len(rules) == 1 and (rules[0].version, rules[0].evidence) == (
            witness.checked_binding,
            witness.checked_evidence,
        )

    def decide(
        self,
        witness: Attestation | None,
        proposed: str = "",
        *,
        conflict: tuple[str, ...] = (),
        restricted: tuple[str, ...] = (),
        reject: tuple[str, ...] = (),
    ) -> Decision:
        conflicts = set(conflict)
        missing: set[str] = set()
        ambiguous: set[str] = set()
        matches = self.index.get(witness.ref, []) if witness else []
        if not witness:
            missing.add("missing_profile_evidence")
        elif len(matches) == 1 and not matches[0].revoked and not self.current(witness):
            missing.add("recheck_required")
        if not matches:
            missing.add("missing_food_id")
        if len({m.food_id for m in matches}) > 1:
            conflicts.add("conflicting_food_ids")
        elif len(matches) > 1:
            ambiguous.add("ambiguous_binding")
        for rule in matches:
            if rule.revoked:
                conflicts.add("revoked")
            if proposed and proposed != rule.food_id:
                conflicts.add("proposed_id_conflict")
            if rule.food_id not in self.foods:
                missing.add("missing_food_id")
            elif self.foods[rule.food_id] != rule.attributes:
                conflicts.add("food_variant_conflict")
            if witness:
                actual = witness.attributes.model_dump()
                for field, expected in rule.attributes.model_dump().items():
                    if "unknown" in (expected, actual[field]):
                        ambiguous.add(f"unknown_{field}")
                    elif actual[field] != expected:
                        conflicts.add(f"incompatible_{field}")
        reasons = (*sorted(set(reject)), *sorted(conflicts), *sorted(ambiguous), *sorted(missing))
        if reasons:
            return Decision("REJECT" if reject else "HOLD", reasons, None, None, restricted)
        return Decision("RESOLVED", (), matches[0].food_id, matches[0].evidence, restricted)
