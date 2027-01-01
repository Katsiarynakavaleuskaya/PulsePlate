"""
Recipe Database Parser

RU: Парсер базы данных рецептов из CSV.
EN: Parser for recipe database from CSV.

This module provides functionality to parse the recipe database CSV file
and provide recipe scaling functionality.
"""

from __future__ import annotations

import csv
import random
from dataclasses import dataclass
from fractions import Fraction
from functools import lru_cache
from typing import Dict, List, Optional, Sequence, TypedDict

from .food_db_new import MICRO_KEYS, FoodDB, as_number, csv_number, display_quantity, quantity
from .meal_i18n import Language, translate_recipe


class NutritionData(TypedDict):
    kcal: Fraction
    macros: Dict[str, Fraction]
    micros: Dict[str, Fraction]


class WeekNutrition:
    """Keep validated numeric conversions and base compositions within one week."""

    def __init__(self) -> None:
        # Separate type keys prevent True from reusing the entry for 1.
        self.exact = lru_cache(maxsize=256, typed=True)(quantity)
        self.bases: dict[tuple[tuple[Fraction, ...], ...], NutritionData] = {}


@dataclass
class Recipe:
    name: str
    meal: str
    ingredients: Dict[str, float]  # grams
    tags: List[str]


@dataclass
class Meal:
    title: str
    title_translated: str
    grams: Dict[str, float]
    kcal: int
    macros: Dict[str, float]
    micros: Dict[str, float]


@dataclass(slots=True)
class Portion:
    """One unformatted contribution, shared by the recipe and day computations."""

    title: str
    title_translated: str
    grams: dict[str, Fraction]
    kcal: Fraction
    macros: dict[str, Fraction]
    micros: dict[str, Fraction]
    price_est: float | None = None

    def meal(self) -> Meal:
        return Meal(
            title=self.title,
            title_translated=self.title_translated,
            grams={key: display_quantity(value) for key, value in self.grams.items()},
            kcal=round(self.kcal),
            macros={key: as_number(value, 1) for key, value in self.macros.items()},
            micros={key: display_quantity(value) for key, value in self.micros.items()},
        )


class RecipeDB:
    def __init__(self, path: str, fooddb: FoodDB) -> None:
        self.fooddb = fooddb
        self.recipes: List[Recipe] = []
        self._recipe_by_name: Dict[str, Recipe] = {}
        with open(path, newline="", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                amounts: dict[str, Fraction] = {}
                for pair in row["ingredients"].split(";"):
                    name, grams = pair.split(":")
                    key = name.strip()
                    amounts[key] = amounts.get(key, Fraction()) + quantity(csv_number(grams))
                ings = {key: as_number(value) for key, value in amounts.items()}
                if any(quantity(ings[key]) != value for key, value in amounts.items()):
                    raise ValueError("Combined ingredient mass would lose precision")
                tags = [x.strip() for x in (row.get("tags", "") or "").split(";") if x.strip()]
                recipe = Recipe(row["name"], row["meal"], ings, tags)
                self.recipes.append(recipe)
                self._recipe_by_name[recipe.name] = recipe

    def pick_base_recipe(self, diet_flags: List[str], meal_index: int) -> Optional[Recipe]:
        # breakfast/lunch/dinner/snack by index
        meal_map = ["breakfast", "lunch", "dinner", "snack"]
        target = meal_map[meal_index % len(meal_map)]
        candidates = [
            r for r in self.recipes if r.meal == target and self._compatible(r.tags, diet_flags)
        ]
        if not candidates:
            # fallback: любой с совместимыми флагами
            candidates = [r for r in self.recipes if self._compatible(r.tags, diet_flags)]
        if not candidates:
            return None
        return random.choice(
            candidates
        )  # nosec B311: non-crypto recipe variety (remove-by: 2027-06-30, ref: ledger-phase2-nosec-migration)

    def _compatible(self, recipe_flags: List[str], diet_flags: List[str]) -> bool:
        if "VEG" in diet_flags and "OMNI" in recipe_flags:
            return False
        if "PESC" in diet_flags and "OMNI" in recipe_flags:
            return False
        if "GF" in diet_flags and "GF" not in recipe_flags:
            return False
        return True

    def _nutrition_for(
        self, grams_map: Dict[str, float], week: WeekNutrition | None = None
    ) -> NutritionData:
        exact = week.exact if week is not None else quantity
        # Capture every numeric input on each selection, including repeated ingredients.
        rows = []
        for name, grams in grams_map.items():
            food = self.fooddb.get_food(name)
            reference = exact(food.per_g)
            if not reference:
                raise ValueError("Food reference mass must be positive")
            rows.append(
                (
                    exact(grams),
                    reference,
                    exact(food.protein_g),
                    exact(food.fat_g),
                    exact(food.carbs_g),
                    exact(food.fiber_g),
                    *(exact(food.micros.get(key, 0.0)) for key in MICRO_KEYS),
                )
            )
        snapshot = tuple(rows)
        if week is not None and snapshot in week.bases:
            return week.bases[snapshot]
        macros = dict.fromkeys(("protein_g", "fat_g", "carbs_g", "fiber_g"), Fraction())
        micros = dict.fromkeys(MICRO_KEYS, Fraction())
        for amount, per_g, protein, fat, carbs, fiber, *values in snapshot:
            ratio = amount / per_g
            macros["protein_g"] += protein * ratio
            macros["fat_g"] += fat * ratio
            macros["carbs_g"] += carbs * ratio
            macros["fiber_g"] += fiber * ratio
            for key, value in zip(MICRO_KEYS, values, strict=True):
                micros[key] += value * ratio
        kcal = (macros["protein_g"] + macros["carbs_g"]) * 4 + macros["fat_g"] * 9
        base: NutritionData = {"kcal": kcal, "macros": macros, "micros": micros}
        if week is not None:
            # At most four selections per day for seven days. Scaled maps are always fresh.
            week.bases[snapshot] = base
        return base

    def get_recipe_by_id(self, recipe_id: int | str) -> Optional[Recipe]:
        """Return a recipe by its identifier.

        The CSV does not provide an explicit numeric id, so we treat the recipe
        name as the primary identifier. Tests may also reference recipes by
        positional index, so we accept integers as index lookups too.
        """

        # Fast path: lookup by canonical recipe name
        key = str(recipe_id).strip()
        recipe = self._recipe_by_name.get(key)
        if recipe is not None:
            return recipe

        # Allow numeric lookups by index (string digits or int)
        try:
            idx = int(recipe_id)
        except (TypeError, ValueError):
            return None
        if 0 <= idx < len(self.recipes):
            return self.recipes[idx]
        return None

    def search_recipes(
        self,
        query: str = "",
        *,
        tags: Optional[Sequence[str]] = None,
        limit: Optional[int] = None,
    ) -> List[Recipe]:
        """Search recipes by name substring and optional tag filters."""

        normalized_query = (query or "").strip().lower()
        normalized_tags = {t.lower() for t in (tags or []) if t}

        def matches(recipe: Recipe) -> bool:
            if normalized_query and normalized_query not in recipe.name.lower():
                return False
            if normalized_tags:
                recipe_tags = {t.lower() for t in recipe.tags}
                if not normalized_tags.issubset(recipe_tags):
                    return False
            return True

        results = [r for r in self.recipes if matches(r)]
        if limit is None or limit < 0:
            return results
        return results[:limit]

    def get_all_recipes(self) -> List[Recipe]:
        """Return a shallow copy of all recipes for read-only iteration."""

        return list(self.recipes)

    def scale_recipe_to_kcal(
        self,
        recipe: Recipe,
        kcal_goal: int,
        lang: Language = "en",
        prefer_fiber: bool = True,
    ) -> Meal:
        """Return the public meal for the same proportional calculation used by the day."""
        return self.scale_portion(recipe, kcal_goal, lang).meal()

    def scale_portion(
        self,
        recipe: Recipe,
        kcal_goal: int | Fraction,
        lang: Language,
        *,
        week: WeekNutrition | None = None,
    ) -> Portion:
        """Scale all masses and linear nutrient contributions once from the original."""
        goal = quantity(kcal_goal)
        if not goal:
            raise ValueError("Energy goal must be positive")
        base = self._nutrition_for(recipe.ingredients, week)
        # Keep a zero-energy recipe unchanged. The day skips it as a main meal.
        alpha = goal / base["kcal"] if base["kcal"] else Fraction(1)
        return Portion(
            title=recipe.name,
            title_translated=translate_recipe(lang, recipe.name),
            grams={key: quantity(value) * alpha for key, value in recipe.ingredients.items()},
            kcal=base["kcal"] * alpha,
            macros={key: value * alpha for key, value in base["macros"].items()},
            micros={key: value * alpha for key, value in base["micros"].items()},
        )
