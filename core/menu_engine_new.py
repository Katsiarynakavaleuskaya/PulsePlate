"""
Menu Engine - Daily Plate Algorithm

RU: Движок генерации меню на основе алгоритма тарелки.
EN: Menu generation engine based on plate algorithm.

This module implements the daily plate algorithm that distributes calories
across meals, selects recipes, scales them to kcal goals, and adds boosters
for nutrient deficiencies.
"""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
import math
import warnings
from typing import Any, Dict, List, NotRequired, TypedDict

from .food_db_new import MICRO_KEYS, FoodDB, as_number, display_quantity, quantity
from .meal_i18n import Language, translate_tip
from .recipe_db_new import Portion, RecipeDB, WeekNutrition


@dataclass
class DayPlan:
    meals: List[dict]
    kcal: int
    macros: Dict[str, float]
    micros: Dict[str, float]
    coverage: Dict[str, float]
    tips: List[str]
    total_cost: float = 0.0


class PlateDayTargets(TypedDict):
    """Input targets for day plan generation.

    Required keys:
        kcal: Daily calorie target.

    Optional keys:
        micro: Micronutrient targets keyed by DB or alias names.
        macros: Macronutrient targets in grams.
        water_ml: Daily hydration target in ml.
        activity_week: Weekly activity targets (minutes/sessions).
    """

    kcal: float
    micro: NotRequired[Dict[str, float]]
    macros: NotRequired[Dict[str, float]]
    water_ml: NotRequired[float]
    activity_week: NotRequired[Dict[str, int]]


def _percent(got: Fraction, need: float) -> Fraction:
    return min(Fraction(200), 100 * got / quantity(need)) if need else Fraction()


_DB_MICRO_TO_ALIAS: Dict[str, str] = {
    "Fe_mg": "iron_mg",
    "Ca_mg": "calcium_mg",
    "Mg_mg": "magnesium_mg",
    "K_mg": "potassium_mg",
    "Iodine_ug": "iodine_ug",
    "VitD_IU": "vitamin_d_iu",
    "B12_ug": "b12_ug",
    "Folate_ug": "folate_ug",
}


def _coerce_float(value: Any) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return None
    try:
        f = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(f):
        return None
    return f


def _normalize_micro_targets(micro_targets: Any) -> Dict[str, float]:
    """Normalize micronutrient target keys to DB format expected by MICRO_KEYS.

    Accepts either DB keys (Fe_mg/Ca_mg/...) or WHO/alias keys (iron_mg/calcium_mg/...).
    """
    if not isinstance(micro_targets, dict):
        return {}

    normalized: Dict[str, float] = {}
    # Prefer DB keys when present; otherwise fall back to alias keys.
    for db_key in MICRO_KEYS:
        raw = micro_targets.get(db_key)
        if raw is None:
            alias_key = _DB_MICRO_TO_ALIAS.get(db_key)
            if alias_key is not None:
                raw = micro_targets.get(alias_key)
        value = _coerce_float(raw)
        if value is not None and value >= 0:
            normalized[db_key] = value
    return normalized


@dataclass(slots=True)
class CalculatedDay:
    """Carry exact weekly inputs separately from the serializable day."""

    meals: list[Portion]
    kcal: Fraction
    macros: dict[str, Fraction]
    micros: dict[str, Fraction]
    coverage: dict[str, Fraction]
    tips: list[str]
    cost: Fraction

    def public_plan(self) -> DayPlan:
        out_meals = []
        for portion in self.meals:
            meal = portion.meal()
            item: dict[str, object] = {
                "title": meal.title,
                "title_translated": meal.title_translated,
                "grams": meal.grams,
                "kcal": meal.kcal,
                "macros": meal.macros,
                "micros": meal.micros,
            }
            if portion.price_est is not None:
                item["price_est"] = portion.price_est
            out_meals.append(item)
        return DayPlan(
            meals=out_meals,
            kcal=round(self.kcal),
            macros={key: as_number(value, 1) for key, value in self.macros.items()},
            micros={key: display_quantity(value) for key, value in self.micros.items()},
            coverage={key: as_number(value, 1) for key, value in self.coverage.items()},
            tips=list(self.tips),
            total_cost=as_number(self.cost, 2),
        )


def _booster(
    donor: str, fooddb: FoodDB, lang: Language, budget: int, remaining: Fraction
) -> Portion | None:
    food = fooddb.get_food(donor)
    if food is None or remaining <= 0:
        return None
    reference = _coerce_float(food.per_g)
    if reference is None or reference <= 0:
        return None
    per_g = quantity(reference)
    macros = {
        "protein_g": quantity(food.protein_g),
        "fat_g": quantity(food.fat_g),
        "carbs_g": quantity(food.carbs_g),
        "fiber_g": quantity(food.fiber_g),
    }
    energy = (macros["protein_g"] + macros["carbs_g"]) * 4 + macros["fat_g"] * 9
    if not energy:
        return None
    grams = min(Fraction(200), max(Fraction(30), budget * per_g / energy))
    grams = min(grams, remaining * per_g / energy)
    ratio = grams / per_g
    kcal = energy * ratio
    if round(kcal) <= 0 or grams < 5:
        return None
    return Portion(
        title=f"booster_{donor}",
        title_translated=f"booster_{fooddb.get_translated_food_name(donor, lang)}",
        grams={donor: grams},
        kcal=kcal,
        macros={key: value * ratio for key, value in macros.items()},
        micros={key: quantity(food.micros.get(key, 0.0)) * ratio for key in MICRO_KEYS},
    )


def calculate_day(
    targets: PlateDayTargets,
    diet_flags: List[str],
    lang: Language,
    fooddb: FoodDB,
    recipedb: RecipeDB,
    *,
    week: WeekNutrition | None = None,
) -> CalculatedDay:
    """Accumulate exact contributions, then independently project the public day."""
    micro_targets = _normalize_micro_targets(targets.get("micro", {}))
    goal = quantity(targets["kcal"])
    if not goal:
        raise ValueError("Energy goal must be positive")
    meals: list[Portion] = []
    total_kcal = Fraction()
    cost = Fraction()
    macros = dict.fromkeys(("protein_g", "fat_g", "carbs_g", "fiber_g"), Fraction())
    micros = dict.fromkeys(MICRO_KEYS, Fraction())

    def add(portion: Portion) -> None:
        nonlocal total_kcal, cost
        meals.append(portion)
        total_kcal += portion.kcal
        if portion.price_est is not None:
            cost += quantity(portion.price_est)
        for key in macros:
            macros[key] += portion.macros[key]
        for key in micros:
            micros[key] += portion.micros.get(key, Fraction())

    def coverage() -> dict[str, Fraction]:
        return {key: _percent(value, micro_targets.get(key, 0.0)) for key, value in micros.items()}

    for index, share in enumerate((25, 35, 30, 10)):
        recipe = recipedb.pick_base_recipe(diet_flags, index)
        if recipe is None:
            continue
        kcal_goal = goal * share / 100
        if week is not None and type(recipedb) is RecipeDB:
            portion = recipedb.scale_portion(recipe, kcal_goal, lang, week=week)
        elif hasattr(recipedb, "scale_portion"):
            portion = recipedb.scale_portion(recipe, kcal_goal, lang)
        else:
            # Older providers expose only a Meal. Keep supplied values and optional estimates.
            meal = recipedb.scale_recipe_to_kcal(recipe, int(kcal_goal), lang, prefer_fiber=True)
            kcal = _coerce_float(meal.kcal)
            if kcal is None or kcal <= 0:
                reason = "non-numeric" if kcal is None else "non-positive"
                warnings.warn(
                    f"Skipping meal with {reason} kcal from scaler", RuntimeWarning, stacklevel=2
                )
                continue
            portion = Portion(
                title=meal.title,
                title_translated=meal.title_translated,
                grams={key: quantity(value) for key, value in meal.grams.items()},
                kcal=quantity(kcal),
                macros={key: quantity(value) for key, value in meal.macros.items()},
                micros={key: quantity(value) for key, value in meal.micros.items()},
                price_est=_coerce_float(getattr(meal, "price_est", None)),
            )
        if portion.kcal:
            add(portion)

    tips: list[str] = []
    budget = int(goal / 20)
    tolerance = round(goal * 15 / 100)
    # Preserve the original decision order against the pre-booster coverage snapshot.
    for key, percent in coverage().items():
        if percent >= 80:
            continue
        donor = fooddb.pick_booster_for(key, diet_flags)
        if not donor:
            continue
        remaining = tolerance - max(Fraction(), total_kcal - goal)
        extra = _booster(donor, fooddb, lang, budget, remaining)
        if extra is not None:
            add(extra)
            tips.append(translate_tip(lang, f"low_{key}", donor))

    return CalculatedDay(meals, total_kcal, macros, micros, coverage(), tips, cost)


def build_plate_day(
    targets: PlateDayTargets,
    diet_flags: List[str],
    lang: Language,
    fooddb: FoodDB,
    recipedb: RecipeDB,
) -> DayPlan:
    """Build a public day without exposing the internal aggregation inputs."""
    return calculate_day(targets, diet_flags, lang, fooddb, recipedb).public_plan()
