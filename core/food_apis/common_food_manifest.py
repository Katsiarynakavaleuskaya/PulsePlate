"""Exact USDA SR Legacy identities for the weekly common-food snapshot.

Source: https://fdc.nal.usda.gov/fdc-datasets/FoodData_Central_sr_legacy_food_csv_2018-04.zip
SHA-256: b80817294b8850530aaedf2e515c02593b1824f763a0ff356e5c2081643e6fd0
Only food.csv identities are pinned. Nutrient values are not supplied here.
"""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType
from typing import Final, NamedTuple


class CommonFoodRecord(NamedTuple):
    """An individually selectable record. Group order never determines a default."""

    key: str
    fdc_id: int


COMMON_FOODS_MANIFEST_VERSION: Final = "common-foods-manifest.v2"
SR_LEGACY_PUBLICATION_DATE: Final = "2019-04-01"
SR_LEGACY_DATA_TYPE: Final = "SR Legacy"

COMMON_FOOD_GROUPS: Final[Mapping[str, tuple[CommonFoodRecord, ...]]] = MappingProxyType(
    {
        "chicken_breast": (CommonFoodRecord("chicken_breast", 171477),),
        "salmon": (CommonFoodRecord("salmon", 175168),),
        "lentils": (
            CommonFoodRecord("lentils_boiled_without_salt", 172421),
            CommonFoodRecord("lentils_boiled_with_salt", 175254),
        ),
        "spinach": (CommonFoodRecord("spinach", 168462),),
        "oats": (CommonFoodRecord("oats", 173904),),
        "broccoli": (CommonFoodRecord("broccoli", 170379),),
        "brown_rice": (CommonFoodRecord("brown_rice", 169704),),
        "quinoa": (CommonFoodRecord("quinoa", 168917),),
        "almonds": (CommonFoodRecord("almonds", 170567),),
        "greek_yogurt": (CommonFoodRecord("greek_yogurt", 170894),),
        "eggs": (CommonFoodRecord("eggs", 171287),),
        "sweet_potato": (CommonFoodRecord("sweet_potato", 168482),),
        "avocado": (CommonFoodRecord("avocado", 171705),),
        "banana": (CommonFoodRecord("banana", 173944),),
        "black_beans": (
            CommonFoodRecord("black_beans_boiled_without_salt", 173735),
            CommonFoodRecord("black_beans_boiled_with_salt", 175237),
        ),
        "tofu": (CommonFoodRecord("tofu", 172475),),
        "olive_oil": (CommonFoodRecord("olive_oil", 171413),),
        "milk": (
            CommonFoodRecord("milk_2pct_with_added_vitamins_a_d", 171267),
            CommonFoodRecord("milk_2pct_without_added_vitamins_a_d", 172205),
        ),
        "carrots": (CommonFoodRecord("carrots", 170393),),
        "tomatoes": (CommonFoodRecord("tomatoes", 170457),),
    }
)
COMMON_FOODS_MANIFEST: Final[Mapping[str, int]] = MappingProxyType(
    {record.key: record.fdc_id for group in COMMON_FOOD_GROUPS.values() for record in group}
)
CHOICE_REQUIRED_KEYS: Final = frozenset(
    key
    for group, records in COMMON_FOOD_GROUPS.items()
    if len(records) > 1
    for key in (group, *(record.key for record in records))
)
