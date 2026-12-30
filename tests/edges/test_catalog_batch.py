"""Frozen CSV controls and mutations for the isolated catalog lane."""

from collections import Counter
from decimal import Decimal
from pathlib import Path

import pytest

from core.food_sources.catalog_batch import (
    Batch,
    Food,
    Ingredient,
    MenuItem,
    Nutrient,
    Portion,
    Recipe,
    candidate,
    controls,
    validate_catalog,
)
from core.food_sources.catalog_snapshot import Pin

DATA = Path(__file__).parents[2] / "data"
DAY = ("oatmeal_breakfast", "chicken_rice_lunch", "tofu_bowl_dinner", "yogurt_snack")
# Frozen before implementation, independently checked against both pinned CSVs.
FIELDS = (
    "B12_ug",
    "Ca_mg",
    "Fe_mg",
    "Folate_ug",
    "Iodine_ug",
    "K_mg",
    "Mg_mg",
    "VitD_IU",
    "carbs_g",
    "fat_g",
    "fiber_g",
    "protein_g",
)
EXPECTED = {
    "chicken_rice_lunch": "0.48 160.9 5.08 258.6 37.0 1221.5 217.3 11.2 45.72 18.04 5.88 57.76",
    "day": "3.45 1361.9 18.44 726.2 88.5 4121.9 671.2 27.7 194.80 45.42 25.58 131.09",
    "lentil_salad_lunch": "0 153.1 9.18 558.6 29.4 1333.9 159.7 0 40.32 11.20 17.04 19.68",
    "oatmeal_breakfast": "1.35 202.4 3.27 71.6 9.7 826.9 149.7 7.5 69.2 5.1 8.6 23.9",
    "salmon_plate_dinner": "4.48 149.3 4.36 287.2 73.6 1580.1 213.3 841.6 41.12 32.88 5.52 39.64",
    "tofu_bowl_dinner": "0 794.6 9.55 350.4 31.6 1390.1 252.0 0 45.8 21.2 7.98 30.11",
    "week": "24.15 9533.3 129.08 5083.4 619.5 28853.3 4698.4 193.9 1363.60 317.94 179.06 917.63",
    "yogurt_snack": "1.62 204 0.54 45.6 10.2 683.4 52.2 9 34.08 1.08 3.12 19.32",
}
SHOPPING = {
    "chicken_rice_lunch": {
        "brown_rice": 180,
        "chicken_breast": 160,
        "olive_oil": 10,
        "spinach": 120,
    },
    "day": {
        "banana": 220,
        "brown_rice": 340,
        "chicken_breast": 160,
        "greek_yogurt": 330,
        "oats": 60,
        "olive_oil": 20,
        "spinach": 270,
        "tofu": 180,
    },
    "lentil_salad_lunch": {"lentils": 180, "olive_oil": 10, "spinach": 120},
    "oatmeal_breakfast": {"banana": 100, "greek_yogurt": 150, "oats": 60},
    "salmon_plate_dinner": {"brown_rice": 160, "olive_oil": 10, "salmon": 160, "spinach": 120},
    "tofu_bowl_dinner": {"brown_rice": 160, "olive_oil": 10, "spinach": 150, "tofu": 180},
    "week": {
        "banana": 1540,
        "brown_rice": 2380,
        "chicken_breast": 1120,
        "greek_yogurt": 2310,
        "oats": 420,
        "olive_oil": 140,
        "spinach": 1890,
        "tofu": 1260,
    },
    "yogurt_snack": {"banana": 120, "greek_yogurt": 180},
}


def test_control_counts_and_unscaled_nutrients() -> None:
    batch = controls(DATA)
    catalog = candidate(batch, None)
    reader = Pin(catalog)
    foods = [row for row in batch.rows if isinstance(row, Food)]
    recipes = {row.key: row for row in batch.rows if isinstance(row, Recipe)}
    assert (len(foods), len(recipes), sum(len(r.ingredients) for r in recipes.values())) == (
        10,
        6,
        20,
    )
    assert sum(n.value == 0 and n.status == "reported" for f in foods for n in f.values) == 26
    assert not any(f.gtin for f in foods)
    for key, values in EXPECTED.items():
        selected = DAY if key == "day" else DAY * 7 if key == "week" else (key,)
        expected = dict(zip(FIELDS, map(Decimal, values.split()), strict=True))
        for field, amount in expected.items():
            assert reader.contribution("pro_control", selected, field) == ("complete", amount)
        basket: Counter[str] = Counter()
        for name in selected:
            for part in recipes[name].ingredients:
                basket[part.food] += int(part.grams)
        assert basket == SHOPPING[key]
        if key in ("oatmeal_breakfast", "day", "week"):
            kcal = (expected["protein_g"] + expected["carbs_g"]) * 4 + expected["fat_g"] * 9
            assert kcal == Decimal(
                {"oatmeal_breakfast": "418.30", "day": "1712.34", "week": "11986.38"}[key]
            )


def test_untrusted_file_cannot_replace_control(tmp_path: Path) -> None:
    (tmp_path / "food_db_new.csv").write_bytes(b"not the version reviewed")
    with pytest.raises(ValueError, match="control_source_changed"):
        controls(tmp_path)
    (tmp_path / "food_db_new.csv").write_bytes(b"")
    with pytest.raises(ValueError, match="control_source_changed"):
        controls(tmp_path)


def test_partial_update_keeps_unrelated_rows_and_blocks_stale_dependencies() -> None:
    original = controls(DATA)
    food, recipe = original.rows[6], original.rows[10]
    assert isinstance(food, Food) and isinstance(recipe, Recipe)
    portion = Portion(
        key="small", name=recipe.name, recipe=recipe.key, grams=Decimal(150), size="S"
    )
    menu = MenuItem(
        key="bowl",
        name=recipe.name,
        chain="sandbox_chain",
        food=food.key,
        serving_size_g=Decimal(60),
    )
    base = Batch(source="synthetic", version=1, rows=(*original.rows, portion, menu))
    first = candidate(base, None)
    duplicate = Batch(source="synthetic", version=2, rows=(food, food, original.rows[1]))
    second = candidate(duplicate, first)
    assert [(r.ordinal, r.result, r.reason) for r in second.outcomes] == [
        (1, "rejected", "duplicate_key"),
        (2, "rejected", "duplicate_key"),
        (3, "unchanged", None),
    ]
    blocked = {food.key, recipe.key, portion.key, menu.key}
    assert {e.row.key for e in second.entries} - {e.row.key for e in second.visible} == blocked
    assert len(first.visible) == 18
    repaired_food = candidate(Batch(source="synthetic", version=3, rows=(food,)), second)
    assert {e.row.key for e in repaired_food.visible} == (
        {e.row.key for e in second.visible} | {food.key}
    )
    assert {key for _, _, key in repaired_food.holds} == {recipe.key, portion.key, menu.key}
    repaired_recipe = candidate(Batch(source="synthetic", version=4, rows=(recipe,)), repaired_food)
    assert {key for _, _, key in repaired_recipe.holds} == {portion.key, menu.key}
    with pytest.raises(ValueError, match="incomplete_holds"):
        validate_catalog(second.model_copy(update={"holds": (("synthetic", "food", food.key),)}))
    third = candidate(Batch(source="synthetic", version=3, rows=(portion, recipe, menu)), second)
    assert [o.reason for o in third.outcomes] == ["missing_dependency"] * 3
    assert len(third.visible) == 14
    fourth = candidate(Batch(source="synthetic", version=4, rows=(food,)), third)
    assert len(fourth.visible) == 15
    fifth = candidate(Batch(source="synthetic", version=5, rows=(portion, recipe, menu)), fourth)
    assert not fifth.holds and len(fifth.visible) == 18
    assert {o.kind for o in fifth.outcomes} == {"recipe", "portion", "menu"}


def test_precision_change_is_an_update_even_when_numbers_compare_equal() -> None:
    food = controls(DATA).rows[0]
    assert isinstance(food, Food) and str(food.price) == "8.5"
    precise = food.model_copy(update={"price": Decimal("8.50")})
    assert precise == food and precise.model_dump_json() != food.model_dump_json()
    first = candidate(Batch(source="synthetic", version=1, rows=(food,)), None)
    changed = candidate(Batch(source="synthetic", version=2, rows=(precise,)), first)
    assert changed.outcomes[0].result == "updated"
    assert changed.entries[0].row.model_dump_json() == precise.model_dump_json()


def test_identity_units_and_statuses() -> None:
    base = controls(DATA)
    oats = base.rows[6]
    assert isinstance(oats, Food)
    measured = Nutrient(
        field="Se_ug", unit="ug", value=Decimal("0.000"), status="measured", method="assay"
    )
    fact = Nutrient(field="B6_mg", unit="mg", value=Decimal("0.1212345678"))
    updated = oats.model_copy(update={"values": (measured, fact)})
    clone = updated.model_copy(update={"key": "other"})
    first = candidate(
        Batch(source="synthetic", version=1, rows=(updated, clone)), candidate(base, None)
    )
    assert len(first.entries) == 18
    assert Pin(first).card("synthetic", "oats").values == (measured, fact)
    assert Pin(first).card("pro_control", "oats") == oats
    wrong = updated.model_copy(update={"values": (fact.model_copy(update={"unit": "ug"}),)})
    with pytest.raises(ValueError, match="unit_or_field_drift"):
        candidate(Batch(source="synthetic", version=2, rows=(wrong,)), first)
    for values, reason in (
        ((measured, measured), "invalid_nutrient_set"),
        ((fact.model_copy(update={"value": None}),), "missing_status"),
        ((measured.model_copy(update={"method": None}),), "measurement_method"),
    ):
        bad = updated.model_copy(update={"values": values})
        rejected = candidate(Batch(source="synthetic", version=2, rows=(bad,)), first)
        assert rejected.outcomes[0].reason == reason
    with pytest.raises(ValueError, match="greater_than"):
        Ingredient(food="oats", grams=Decimal(0))
    with pytest.raises(ValueError, match="literal_error"):
        Batch.model_validate_json(base.model_dump_json().replace("pro_control", "usda"))
    with pytest.raises(ValueError, match="extra_forbidden"):
        Batch.model_validate_json('{"authorized":true,' + base.model_dump_json()[1:])


def test_incomplete_micros_and_unverified_composition() -> None:
    fixed = controls(DATA)
    yogurt = fixed.rows[2]
    recipe = fixed.rows[10]
    assert isinstance(yogurt, Food) and isinstance(recipe, Recipe)
    missing = yogurt.model_copy(
        update={
            "values": tuple(
                (
                    Nutrient(field=n.field, unit=n.unit, value=None, status="missing")
                    if n.field == "VitD_IU"
                    else n
                )
                for n in yogurt.values
            )
        }
    )
    previous = candidate(Batch(source="synthetic", version=1, rows=fixed.rows), None)
    catalog = candidate(Batch(source="synthetic", version=2, rows=(missing,)), previous)
    pin = Pin(catalog)
    assert pin.contribution("synthetic", (recipe.key,), "VitD_IU") == ("partial", Decimal(0))
    assert pin.contribution("synthetic", DAY, "VitD_IU") == ("partial", Decimal("11.2"))
    assert pin.contribution("synthetic", DAY, "B6_mg") == ("missing", None)
    with pytest.raises(ValueError, match="incomplete_nutrition"):
        pin.planner_inputs("synthetic")
    invalid = recipe.model_copy(update={"ingredients": recipe.ingredients * 2})
    result = candidate(Batch(source="synthetic", version=3, rows=(invalid,)), catalog)
    assert result.outcomes[0].reason == "invalid_composition"
    with pytest.raises(ValueError, match="unknown_recipe"):
        Pin(result).contribution("synthetic", (recipe.key,), "VitD_IU")


def test_boundaries_and_independent_graph_validation() -> None:
    fixed = controls(DATA)
    first = candidate(fixed, None)
    food = first.entries[0]
    assert isinstance(food.row, Food)
    for update, reason in (
        ({"generation": 4}, "invalid_revision"),
        ({"entries": (food, food)}, "ambiguous_identity"),
        ({"entries": (food.model_copy(update={"version": 2}),)}, "invalid_entry_version"),
        ({"entries": first.entries[1:]}, "invalid_entry"),
    ):
        with pytest.raises(ValueError, match=reason):
            validate_catalog(first.model_copy(update=update))
    huge = food.row.model_copy(update={"flags": ("я" * 600000,)})
    with pytest.raises(ValueError, match="input_limit"):
        candidate(Batch(source="synthetic", version=1, rows=(huge,)), first)
