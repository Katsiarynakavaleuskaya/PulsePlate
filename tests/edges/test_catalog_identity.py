"""Independent decision cases. IDs, states and mass are deliberately artificial."""

from __future__ import annotations

from decimal import Decimal

import pytest
from pydantic import ValidationError

from core.food_sources.catalog_identity import (
    Attestation,
    Binding,
    Bindings,
    FoodDB,
    ProfileRef,
    Registry,
    Variant,
    parse_pairs,
)

RICE = Variant(
    species="rice",
    part="grain",
    state="cooked",
    method="boiled",
    salted="absent",
    fortified="absent",
    region="n/a",
    brand="n/a",
)
REF = ProfileRef(
    source="USDA",
    dataset="Branded",
    release="D1",
    external="9876",
    revision="v1",
    checksum="a" * 64,
)
RULE = Binding(version=1, ref=REF, food_id="X-1", attributes=RICE, evidence="d" * 64)
WITNESS = Attestation(ref=REF, attributes=RICE, checked_binding=1, checked_evidence=RULE.evidence)


def make(*rules: Binding, version: str = "v1") -> Registry:
    return Registry(
        FoodDB(version="F", foods={"X-1": RICE, "Y": RICE}),
        Bindings(version=version, fooddb_version="F", bindings=rules, occurrences={}),
    )


def test_identity_independent_of_permission_mass_and_nutrient() -> None:
    registry = make(RULE)
    result = registry.decide(WITNESS)
    assert result.identity == "RESOLVED" and result.food_id == "X-1"
    assert result.publishable
    blocked = registry.decide(
        WITNESS, restricted=("no_rights", "missing_yield", "partial_iodine", "ml")
    )
    assert blocked.identity == "RESOLVED" and not blocked.publishable
    assert blocked.evidence == RULE.evidence
    assert registry.decide(None, "X-1").reasons == ("missing_food_id", "missing_profile_evidence")
    assert registry.decide(WITNESS, "x-1").reasons == ("proposed_id_conflict",)
    assert registry.decide(None, reject=("schema",)).identity == "REJECT"
    assert make(RULE, RULE).decide(WITNESS).reasons == ("ambiguous_binding",)
    assert make(RULE, RULE.model_copy(update={"food_id": "Y"})).decide(WITNESS).reasons == (
        "conflicting_food_ids",
    )
    assert make(RULE.model_copy(update={"food_id": "Missing"})).decide(WITNESS).identity == "HOLD"
    with pytest.raises(ValueError, match="registry_conflict"):
        Registry(
            FoodDB(version="F", foods={}),
            Bindings(version="v1", fooddb_version="G", bindings=(), occurrences={}),
        )
    with pytest.raises(ValidationError):
        ProfileRef.model_validate({**REF.model_dump(), "source": "web"})
    with pytest.raises(ValidationError):
        Binding.model_validate({**RULE.model_dump(), "approved": True})


@pytest.mark.parametrize("field", ["release", "dataset", "revision", "checksum", "external"])
def test_revision_is_exact(field: str) -> None:
    other = REF.model_copy(update={field: "e" * 64})
    question = WITNESS.model_copy(update={"ref": other})
    assert make(RULE).decide(question).reasons == ("missing_food_id",)


@pytest.mark.parametrize(
    "field", ["fortified", "salted", "state", "part", "region", "brand", "method", "species"]
)
def test_unresolved_and_incompatible_variants(field: str) -> None:
    unknown = RICE.model_copy(update={field: "unknown"})
    incompatible = RICE.model_copy(update={field: "another"})
    assert make(RULE).decide(WITNESS.model_copy(update={"attributes": unknown})).reasons == (
        "unknown_" + field,
    )
    assert make(RULE).decide(WITNESS.model_copy(update={"attributes": incompatible})).reasons == (
        "incompatible_" + field,
    )
    assert (
        "food_variant_conflict"
        in make(RULE.model_copy(update={"attributes": incompatible})).decide(WITNESS).reasons
    )


def test_repair_requires_explicit_review() -> None:
    assert make(RULE.model_copy(update={"revoked": True})).decide(WITNESS).reasons == ("revoked",)
    repaired = make(RULE.model_copy(update={"version": 3}), version="v3")
    assert repaired.decide(WITNESS).reasons == ("recheck_required",)
    assert repaired.decide(WITNESS.model_copy(update={"checked_binding": 3})).publishable


def test_precision_and_multiplicity() -> None:
    assert parse_pairs(" 009=1,75; 009 = 1.75 ") == [("009", Decimal("1.75"))] * 2
    for raw in ("id=1", "1=0", "1=1e8", "2=-1", "1=2;", "1=.5", "1=1.000000001"):
        with pytest.raises(ValueError, match="invalid_pair"):
            parse_pairs(raw)


@pytest.mark.parametrize(
    ("group", "attribute"),
    [
        ("milk", "fortified"),
        ("lentils", "salted"),
        ("black_beans", "salted"),
    ],
)
def test_reviewed_pair_choice(group: str, attribute: str) -> None:
    from core.food_apis.common_food_manifest import COMMON_FOOD_GROUPS, SR_LEGACY_DATA_TYPE

    pair = COMMON_FOOD_GROUPS[group]
    assert len(pair) == 2
    variants = {}
    rules = []
    for record in pair:
        value = "absent" if "_without_" in record.key else "present"
        fields = RICE.model_copy(update={"species": group, attribute: value})
        variants[record.key] = fields
        reference = REF.model_copy(
            update={"dataset": SR_LEGACY_DATA_TYPE, "external": str(record.fdc_id)}
        )
        rules.append(
            Binding(
                version=1, ref=reference, food_id=record.key, attributes=fields, evidence="a" * 64
            )
        )
    registry = Registry(
        FoodDB(version="F", foods=variants),
        Bindings(version="v1", fooddb_version="F", bindings=tuple(rules), occurrences={}),
    )
    for i, rule in enumerate(rules):
        witness = Attestation(
            ref=rule.ref,
            attributes=rule.attributes,
            checked_binding=1,
            checked_evidence=rule.evidence,
        )
        assert registry.decide(witness).food_id == rule.food_id
        assert registry.decide(
            witness.model_copy(update={"attributes": rules[1 - i].attributes})
        ).reasons == ("incompatible_" + attribute,)
        missing = rule.attributes.model_copy(update={attribute: "unknown"})
        assert registry.decide(witness.model_copy(update={"attributes": missing})).reasons == (
            "unknown_" + attribute,
        )


def test_all_occurrences_one_missing_binding() -> None:
    from tests.edges.test_catalog_capacity import recipes

    refs = tuple(REF.model_copy(update={"external": str(1000000 + p)}) for p in range(294))
    witnesses = tuple(WITNESS.model_copy(update={"ref": ref}) for ref in refs)
    rules = tuple(
        RULE.model_copy(update={"ref": ref, "food_id": f"P-{p}"}) for p, ref in enumerate(refs)
    )
    catalog = FoodDB(version="food", foods={rule.food_id: RICE for rule in rules})
    approved = Bindings(version="v1", fooddb_version="food", bindings=rules, occurrences={})
    complete = Registry(catalog, approved)
    incomplete = Registry(catalog, approved.model_copy(update={"bindings": rules[1:]}))
    resolved = held = 0
    for chosen in recipes():
        for _ in range(3):
            for p in chosen:
                assert complete.decide(witnesses[p]).food_id == f"P-{p}"
                result = incomplete.decide(witnesses[p])
                assert (result.identity == "HOLD") == (p == 0)
                resolved += 1
                held += int(result.identity == "HOLD")
    assert resolved == 43179 and held == 3681


def test_binding_version_is_local_and_cannot_be_rewritten() -> None:
    earlier = make(RULE)
    history = earlier.history({})
    assert make(RULE, version="different").decide(WITNESS).publishable
    changed = RULE.model_copy(update={"evidence": "a" * 64})
    assert make(changed).decide(WITNESS).reasons == ("recheck_required",)
    with pytest.raises(ValueError, match="binding_version_conflict"):
        make(changed).history(history)
    retired = make().history(history)
    with pytest.raises(ValueError, match="binding_version_conflict"):
        earlier.history(retired)
    successor = RULE.model_copy(update={"version": 2})
    assert make(successor).history(retired)
    with pytest.raises(ValueError, match="component_limit"):
        parse_pairs(";".join(["009=1"] * 4097))
