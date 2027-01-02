"""
Weekly Plan Generator

RU: Генератор недельного плана питания.
EN: Weekly meal plan generator.

This module generates a 7-day meal plan with nutrient coverage analysis
and shopping list aggregation.
"""

from fractions import Fraction
from typing import List

from .food_db_new import MICRO_KEYS, FoodDB, as_number
from .meal_i18n import Language
from .menu_engine_new import PlateDayTargets, calculate_day
from .recipe_db_new import RecipeDB, WeekNutrition


def build_week(
    targets: PlateDayTargets,
    diet_flags: List[str],
    lang: Language,
    fooddb: FoodDB,
    recipedb: RecipeDB,
) -> dict:
    week = WeekNutrition()
    days = [calculate_day(targets, diet_flags, lang, fooddb, recipedb, week=week) for _ in range(7)]
    weekly_cov = {
        key: as_number(sum((day.coverage[key] for day in days), Fraction()) / 7, 1)
        for key in MICRO_KEYS
    }
    shopping_inputs = [
        {"meals": [{"grams": portion.grams} for portion in day.meals]} for day in days
    ]
    shopping_list = fooddb.aggregate_shopping(shopping_inputs, lang)
    total_cost = sum((day.cost for day in days), Fraction())
    daily_menus = []
    for day in days:
        plan = day.public_plan()
        daily_menus.append(
            {
                "meals": plan.meals,
                "kcal": plan.kcal,
                "macros": plan.macros,
                "micros": plan.micros,
                "coverage": plan.coverage,
                "tips": plan.tips,
                "total_cost": plan.total_cost,
            }
        )
    return {
        "daily_menus": daily_menus,
        "weekly_coverage": weekly_cov,
        "shopping_list": {item["name"]: item["grams"] for item in shopping_list},
        "total_cost": as_number(total_cost, 2),
        "adherence_score": 85.0,
    }
