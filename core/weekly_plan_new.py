"""
Weekly Plan Generator

RU: Генератор недельного плана питания.
EN: Weekly meal plan generator.

This module generates a 7-day meal plan with nutrient coverage analysis
and shopping list aggregation.
"""

from dataclasses import asdict
from fractions import Fraction
from typing import List

from .food_db_new import MICRO_KEYS, FoodDB, as_number
from .meal_i18n import Language
from .menu_engine_new import PlateDayTargets, calculate_day
from .recipe_db_new import RecipeDB


def build_week(
    targets: PlateDayTargets,
    diet_flags: List[str],
    lang: Language,
    fooddb: FoodDB,
    recipedb: RecipeDB,
) -> dict:
    days = [calculate_day(targets, diet_flags, lang, fooddb, recipedb) for _ in range(7)]
    weekly_cov = {
        key: round(as_number(sum((day.coverage[key] for day in days), Fraction()) / 7), 1)
        for key in MICRO_KEYS
    }
    shopping_inputs = [
        {"meals": [{"grams": portion.grams} for portion in day.meals]} for day in days
    ]
    shopping_list = fooddb.aggregate_shopping(shopping_inputs, lang)
    total_cost = sum((day.cost for day in days), Fraction())
    return {
        "daily_menus": [asdict(day.public_plan()) for day in days],
        "weekly_coverage": weekly_cov,
        "shopping_list": {item["name"]: item["grams"] for item in shopping_list},
        "total_cost": round(as_number(total_cost), 2),
        "adherence_score": 85.0,
    }
