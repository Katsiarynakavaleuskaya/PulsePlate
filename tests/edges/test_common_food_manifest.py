"""Independent identity control from USDA SR Legacy 2018-04 food.csv, published 2019-04-01."""

from types import MappingProxyType

from core.food_apis.common_food_manifest import (
    CHOICE_REQUIRED_KEYS,
    COMMON_FOOD_GROUPS,
    COMMON_FOODS_MANIFEST,
    COMMON_FOODS_MANIFEST_VERSION,
    SR_LEGACY_DATA_TYPE,
    SR_LEGACY_PUBLICATION_DATE,
)


def test_common_food_record_identities_match_the_reviewed_source() -> None:
    expected = {
        "spinach": 168462,
        "sweet_potato": 168482,
        "quinoa": 168917,
        "brown_rice": 169704,
        "broccoli": 170379,
        "carrots": 170393,
        "tomatoes": 170457,
        "almonds": 170567,
        "greek_yogurt": 170894,
        "milk_2pct_with_added_vitamins_a_d": 171267,
        "eggs": 171287,
        "olive_oil": 171413,
        "chicken_breast": 171477,
        "avocado": 171705,
        "milk_2pct_without_added_vitamins_a_d": 172205,
        "lentils_boiled_without_salt": 172421,
        "tofu": 172475,
        "black_beans_boiled_without_salt": 173735,
        "oats": 173904,
        "banana": 173944,
        "salmon": 175168,
        "black_beans_boiled_with_salt": 175237,
        "lentils_boiled_with_salt": 175254,
    }
    assert COMMON_FOODS_MANIFEST_VERSION == "common-foods-manifest.v2"
    assert SR_LEGACY_DATA_TYPE == "SR Legacy"
    assert SR_LEGACY_PUBLICATION_DATE == "2019-04-01"
    assert isinstance(COMMON_FOOD_GROUPS, MappingProxyType)
    assert isinstance(COMMON_FOODS_MANIFEST, MappingProxyType)
    assert all(isinstance(records, tuple) for records in COMMON_FOOD_GROUPS.values())
    assert len(COMMON_FOOD_GROUPS) == 20
    assert sum(map(len, COMMON_FOOD_GROUPS.values())) == 23
    assert len(set(COMMON_FOODS_MANIFEST.values())) == 23
    assert dict(COMMON_FOODS_MANIFEST) == expected


def test_variants_have_neither_a_flat_alias_nor_an_automatic_choice() -> None:
    choices = {
        "milk": {
            "milk_2pct_with_added_vitamins_a_d",
            "milk_2pct_without_added_vitamins_a_d",
        },
        "lentils": {"lentils_boiled_with_salt", "lentils_boiled_without_salt"},
        "black_beans": {"black_beans_boiled_with_salt", "black_beans_boiled_without_salt"},
    }
    assert CHOICE_REQUIRED_KEYS == set(choices).union(*choices.values())
    for group, records in COMMON_FOOD_GROUPS.items():
        assert {record.key for record in records} == choices.get(group, {group})
        if group in choices:
            assert group not in COMMON_FOODS_MANIFEST
        else:
            assert group not in CHOICE_REQUIRED_KEYS
