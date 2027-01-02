"""
Food Database Parser

RU: Парсер базы данных продуктов из CSV.
EN: Parser for food database from CSV.

This module provides functionality to parse the food database CSV file
and provide nutrient lookup functionality.
"""

from __future__ import annotations

import csv
import math
import sys
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from typing import Dict, List, Optional

from .meal_i18n import Language, translate_food

MICRO_KEYS = [
    "Fe_mg",
    "Ca_mg",
    "VitD_IU",
    "B12_ug",
    "Folate_ug",
    "Iodine_ug",
    "K_mg",
    "Mg_mg",
]


def quantity(value: float | Fraction) -> Fraction:
    """Use the source number's decimal representation, never a binary float ratio."""
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float, Fraction))
        or value < 0
        or value > sys.float_info.max
        or (isinstance(value, float) and not math.isfinite(value))
    ):
        raise ValueError("Expected a finite nonnegative quantity")
    if isinstance(value, Fraction):
        return value
    if isinstance(value, int) or (value.is_integer() and value < 2**53):
        return Fraction(int(value))
    return Fraction(str(value))


def csv_number(text: str) -> float:
    """Validate range before using a CSV number in the existing float source model."""
    try:
        value = Decimal(text)
    except InvalidOperation as exc:
        raise ValueError("Expected a decimal quantity") from exc
    if not value.is_finite() or value < 0:
        raise ValueError("CSV quantity outside numeric range")
    number = float(value)
    if not math.isfinite(number) or Decimal(str(number)) != value:
        raise ValueError("CSV quantity cannot be represented without losing precision")
    return number


def as_number(value: Fraction, digits: int | None = None) -> float:
    """Round exact ties to even before converting the presentation value to float."""
    if not value:
        return 0.0
    presented = value if digits is None or value.denominator == 1 else round(value, digits)
    try:
        number = float(presented)
    except OverflowError as exc:
        raise ValueError("Quantity exceeds numeric range") from exc
    if not number and not float(value):
        raise ValueError("Quantity below numeric range")
    return number


def display_quantity(value: Fraction, digits: int = 1) -> float:
    """Preserve trace amounts in their existing unit."""
    return as_number(value, None if value < 1 else digits)


@dataclass
class FoodItem:
    name: str
    group: str
    per_g: float
    protein_g: float
    fat_g: float
    carbs_g: float
    fiber_g: float
    micros: Dict[str, float]
    flags: List[str]
    price: float


class FoodDB:
    """RU: Хранилище продуктов (100 г). EN: Simple 100g-based food database."""

    def __init__(self, path: str) -> None:
        self.items: Dict[str, FoodItem] = {}
        with open(path, newline="", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                micros = {k: csv_number(row.get(k) or "0") for k in MICRO_KEYS}
                flags = [x.strip() for x in (row.get("flags", "") or "").split(";") if x.strip()]
                self.items[row["name"]] = FoodItem(
                    name=row["name"],
                    group=row["group"],
                    per_g=csv_number(row["per_g"]),
                    protein_g=csv_number(row["protein_g"]),
                    fat_g=csv_number(row["fat_g"]),
                    carbs_g=csv_number(row["carbs_g"]),
                    fiber_g=csv_number(row["fiber_g"]),
                    micros=micros,
                    flags=flags,
                    price=csv_number(row.get("price") or "0"),
                )

    def get_food(self, name: str) -> FoodItem:
        return self.items[name]

    def get_translated_food_name(self, name: str, lang: Language) -> str:
        """Get translated food name for the specified language."""
        translated_name: str = translate_food(lang, name)
        return translated_name

    def pick_booster_for(self, micro: str, diet_flags: List[str]) -> Optional[str]:
        """RU: Выбрать продукт-донор для микро с учетом флагов диеты.
        EN: Pick a donor food for given micro respecting diet flags.
        """
        donors = {
            "Fe_mg": ["lentils", "spinach", "tofu", "chicken_breast"],
            "Ca_mg": ["greek_yogurt", "tofu", "spinach"],
            "VitD_IU": ["salmon", "eggs?"],
            "B12_ug": ["salmon", "chicken_breast", "greek_yogurt"],
            "Folate_ug": ["spinach", "lentils"],
            "Iodine_ug": ["salmon"],  # и/или йодированная соль (тут пропускаем)
            "K_mg": ["banana", "spinach", "potato?"],
            "Mg_mg": ["oats", "spinach", "lentils"],
        }
        for candidate in donors.get(micro, []):
            item = self.items.get(candidate)
            if not item:
                continue
            if self._compatible(item.flags, diet_flags):
                return candidate
        return None

    def _compatible(self, food_flags: List[str], diet_flags: List[str]) -> bool:
        # RU: очень простой фильтр — подойдет для MVP
        if "VEG" in diet_flags and "OMNI" in food_flags:
            return False
        if "PESC" in diet_flags and "OMNI" in food_flags:
            return False
        if "GF" in diet_flags and "GF" not in food_flags:
            return False
        return True

    def aggregate_shopping(self, days: List[dict], lang: Language = "en") -> List[dict]:
        basket: Dict[str, Fraction] = {}
        for d in days:
            for meal in d["meals"]:
                for name, grams in meal["grams"].items():
                    basket[name] = basket.get(name, Fraction()) + quantity(grams)
        out = []
        for name, grams in sorted(basket.items()):
            price = 0.0
            if name in self.items and self.items[name].price:
                # RU: цена за 100 г → масштабируем
                price = as_number(quantity(self.items[name].price) * grams / 100, 2)
            # Add translated name to shopping list
            translated_name = self.get_translated_food_name(name, lang)
            out.append(
                {
                    "name": name,
                    "name_translated": translated_name,
                    "grams": display_quantity(grams, 0),
                    "price_est": price,
                }
            )
        return out
