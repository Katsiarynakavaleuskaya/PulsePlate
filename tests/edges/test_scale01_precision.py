"""Synthetic portion controls. Expected values are independent of the planner."""

from __future__ import annotations

import asyncio
import json
import math
import os
import random
import subprocess
import sys
from dataclasses import replace
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
from types import ModuleType
from typing import NoReturn, cast

import pytest
from fastapi import Request, Response
from fastapi.testclient import TestClient
from slowapi import Limiter
from slowapi.errors import RateLimitExceeded

from app.routers import premium_week, pro
from app.security import rate_limit
from core import recipe_db_new
from core.food_db_new import MICRO_KEYS, FoodDB
from core.meal_i18n import Language
from core.menu_engine_new import PlateDayTargets, build_plate_day, calculate_day
from core.recipe_db_new import Portion, Recipe, RecipeDB, WeekNutrition
from core.weekly_plan_new import build_week


@pytest.fixture
def sources(tmp_path: Path) -> tuple[FoodDB, RecipeDB]:
    """200 kcal per 100 g plus two entries of the same zero-energy spice."""
    foods = tmp_path / "foods.csv"
    foods.write_text(
        "name,group,per_g,protein_g,fat_g,carbs_g,fiber_g,Fe_mg,Ca_mg,VitD_IU,B12_ug,"
        "Folate_ug,Iodine_ug,K_mg,Mg_mg,flags,price\n"
        "base,food,100,19.964308,4,21.035692,3.01,1,1,1,0.031,1,19.97,1,1,,0\n"
        "trace,spice,100,0,0,0,0,0,0,0,0,0,0,0,0,,50\n",
        encoding="utf-8",
    )
    recipes = tmp_path / "recipes.csv"
    recipes.write_text(
        "name,meal,ingredients,tags\n"
        "one,breakfast,base:100;trace:0.012;trace:0.02,\n"
        "two,lunch,base:100,\n"
        "three,dinner,base:100,\n"
        "four,snack,base:100,\n",
        encoding="utf-8",
    )
    db = FoodDB(str(foods))
    return db, RecipeDB(str(recipes), db)


def _targets(kcal: int = 800) -> PlateDayTargets:
    return {
        "kcal": kcal,
        "macros": {"protein_g": 80.0},
        "micro": {key: 100.0 if key == "Iodine_ug" else 1.0 for key in MICRO_KEYS},
        "water_ml": 2000,
    }


@pytest.mark.parametrize("goal", [120, 200, 240])
def test_scaling_is_proportional_from_original(
    sources: tuple[FoodDB, RecipeDB], monkeypatch: pytest.MonkeyPatch, goal: int
) -> None:
    _, recipes = sources
    original = recipes.recipes[0]
    assert original.ingredients == {"base": 100.0, "trace": 0.032}
    for amount in (0.032, 0.04, 0.08, 0.25, 0.48, 3.6, 10.0):
        recipe = replace(original, ingredients={"base": 100.0, "trace": amount})
        expected = Decimal(str(amount)) * goal / 200
        for seed in (7, 19, 7):
            monkeypatch.setattr(recipe_db_new, "random", random.Random(seed))
            portion = recipes.scale_portion(recipe, goal, "en")
            assert portion.grams == {"base": goal / 2, "trace": expected}
            meal = recipes.scale_recipe_to_kcal(recipe, goal)
            assert meal.kcal == goal
            shown = float(expected) if expected < 1 else float(round(expected, 1))
            assert meal.grams == {"base": goal / 2, "trace": shown}
            assert recipe.ingredients == {"base": 100.0, "trace": amount}


def test_exact_contributions_and_public_day(sources: tuple[FoodDB, RecipeDB]) -> None:
    foods, recipes = sources
    raw = calculate_day(_targets(), [], "en", foods, recipes)
    assert raw.macros["protein_g"] == Decimal("79.857232")
    assert raw.micros["Iodine_ug"] == raw.coverage["Iodine_ug"] == Decimal("79.88")
    assert raw.micros["B12_ug"] == Decimal("0.124")
    day = build_plate_day(_targets(), [], "en", foods, recipes)
    assert day == raw.public_plan()
    assert day.macros["protein_g"] == 79.9
    assert day.micros["Iodine_ug"] == day.coverage["Iodine_ug"] == 79.9
    assert day.micros["B12_ug"] == 0.124
    assert [meal["micros"]["B12_ug"] for meal in day.meals] == [0.031, 0.0434, 0.0372, 0.0124]
    assert [meal["grams"]["base"] for meal in day.meals] == [100, 140, 120, 40]
    assert day.tips == []
    assert day.total_cost == 0
    week = build_week(_targets(), [], "en", foods, recipes)
    assert week["weekly_coverage"]["Iodine_ug"] == 79.9
    assert week["shopping_list"] == {"base": 2800, "trace": 0.224}
    assert week["total_cost"] == 0
    assert json.loads(json.dumps(week, allow_nan=False)) == week
    basket = foods.aggregate_shopping(week["daily_menus"])
    assert basket[1]["name"] == "trace"
    assert basket[1]["price_est"] == 0.11


def test_fractional_meal_targets_preserve_the_entire_day(
    sources: tuple[FoodDB, RecipeDB],
) -> None:
    foods, recipes = sources
    raw = calculate_day(_targets(801), [], "en", foods, recipes)
    assert raw.kcal == 801
    assert [meal.kcal for meal in raw.meals] == [
        Decimal("200.25"),
        Decimal("280.35"),
        Decimal("240.30"),
        Decimal("80.10"),
    ]
    assert [meal.grams["base"] for meal in raw.meals] == [
        Decimal("100.125"),
        Decimal("140.175"),
        Decimal("120.15"),
        Decimal("40.05"),
    ]
    assert raw.coverage["Iodine_ug"] == Decimal("79.97985")
    day = raw.public_plan()
    assert day.kcal == 801
    assert sum(meal["kcal"] for meal in day.meals) == 800
    assert day.meals[0]["grams"]["trace"] == 0.03204


@pytest.mark.parametrize("key", MICRO_KEYS)
@pytest.mark.parametrize("amount", [0.0, 0.00001, 0.031, 0.9999, 1.0, 1.0001])
def test_adaptive_amounts(sources: tuple[FoodDB, RecipeDB], key: str, amount: float) -> None:
    foods, recipes = sources
    foods.items["base"].micros[key] = amount
    recipes.recipes[0].ingredients["trace"] = amount
    day = build_plate_day(_targets(), [], "ru", foods, recipes)
    expected = amount if amount < 1 else round(amount, 1)
    assert day.meals[0]["micros"][key] == expected
    assert day.meals[0]["grams"]["trace"] == expected
    assert day.micros[key] == (amount * 4 if amount < 0.25 else round(amount * 4, 1))


@pytest.mark.parametrize(
    ("iodine", "added"),
    [(19.97, True), (math.nextafter(20.0, 0.0), True), (20.0, False), (20.0001, False)],
)
def test_exact_donor_threshold_and_once_only_contribution(
    sources: tuple[FoodDB, RecipeDB], iodine: float, added: bool
) -> None:
    foods, recipes = sources
    foods.items["base"].micros["Iodine_ug"] = iodine
    foods.items["salmon"] = replace(
        foods.items["base"], name="salmon", per_g=50, micros={"B12_ug": 0.06, "Iodine_ug": 2}
    )
    targets = _targets()
    targets["micro"]["B12_ug"] = 0.1
    day = build_plate_day(targets, [], "en", foods, recipes)
    assert len(day.meals) == 4 + int(added)
    assert day.micros["B12_ug"] == (0.16 if added else 0.124)
    if added:
        assert day.meals[-1]["grams"] == {"salmon": 30.0}
        assert day.meals[-1]["micros"]["B12_ug"] == 0.036
        assert day.kcal == 920


@pytest.mark.parametrize(("goal", "total"), [(800, 840), (801, 841)])
def test_donor_uses_reference_mass_and_whole_kcal_budget(
    sources: tuple[FoodDB, RecipeDB], goal: int, total: int
) -> None:
    foods, recipes = sources
    foods.items["salmon"] = replace(
        foods.items["base"],
        name="salmon",
        per_g=50,
        protein_g=10,
        fat_g=0,
        carbs_g=0,
        fiber_g=0,
        micros={"Iodine_ug": 2},
    )
    targets = _targets(goal)
    targets["micro"]["B12_ug"] = 0.1
    raw = calculate_day(targets, [], "en", foods, recipes)
    assert len(raw.meals) == 5
    donor = raw.meals[-1]
    # For 801 kcal the 5% budget is still 40 whole kcal, even before display rounding.
    assert donor.kcal == 40
    assert donor.grams == {"salmon": 50}
    assert raw.kcal == raw.public_plan().kcal == total


def test_week_uses_unrounded_daily_percentages_and_masses(
    sources: tuple[FoodDB, RecipeDB], monkeypatch: pytest.MonkeyPatch
) -> None:
    foods, recipes = sources
    foods.items["base"].micros["Iodine_ug"] = 19.975
    foods.items["other"] = replace(
        foods.items["base"], name="other", micros={"Iodine_ug": 19.98775}
    )
    ordered = iter(
        replace(
            recipe,
            ingredients={("base" if day < 3 else "other"): 100.0, "trace": 1.02},
        )
        for day in range(7)
        for recipe in recipes.recipes
    )

    def pick(flags: list[str], index: int) -> Recipe:
        return next(ordered)

    monkeypatch.setattr(recipes, "pick_base_recipe", pick)
    week = build_week(_targets(), [], "es", foods, recipes)
    assert [day["coverage"]["Iodine_ug"] for day in week["daily_menus"]] == [79.9] * 3 + [80.0] * 4
    # (3 * 79.90 + 4 * 79.951) / 7 = 79.929..., versus 80.0 from rounded days.
    assert week["weekly_coverage"]["Iodine_ug"] == 79.9
    assert week["shopping_list"]["trace"] == 29.0


@pytest.mark.parametrize(
    ("route", "lang"),
    [("/api/v1/pro/meal/weekly", "ru"), ("/api/v1/premium/plan/week-flexible", "en")],
)
def test_weekly_responses_keep_small_numbers(
    client: TestClient,
    pro_headers: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
    sources: tuple[FoodDB, RecipeDB],
    route: str,
    lang: str,
) -> None:
    foods, recipes = sources
    for module, prefix in ((pro, "_"), (premium_week, "_premium_")):
        for key, db in (("food", foods), ("recipe", recipes)):
            monkeypatch.setattr(module, f"{prefix}{key}_db_cache", db)
            monkeypatch.setattr(module, f"{prefix}{key}_db_cache_source", type(db))
    monkeypatch.setattr(premium_week, "_premium_recipe_db_food_source", foods)
    denied = client.post(route, json={"targets": _targets()})
    assert denied.status_code == 401
    assert denied.headers["content-type"].startswith("application/json")
    assert denied.json()["detail"] == "API key required for PRO tier access"
    first = (800, 0.032, 0.224, 0.124)
    for kcal, trace, basket, daily in (first, first, (1000, 0.04, 0.28, 0.155)):
        payload = {"targets": _targets(kcal), "lang": lang}
        response = client.post(route, json=payload, headers=pro_headers)
        assert response.status_code == 200, response.text
        assert response.headers["content-type"].startswith("application/json")
        week = response.json()
        assert set(week) == {
            "daily_menus",
            "weekly_coverage",
            "shopping_list",
            "total_cost",
            "adherence_score",
            "next_best_action",
        }
        assert set(week["daily_menus"][0]) == {
            "meals",
            "kcal",
            "macros",
            "micros",
            "coverage",
            "tips",
            "total_cost",
        }
        assert set(week["daily_menus"][0]["meals"][0]) == {
            "title",
            "title_translated",
            "grams",
            "kcal",
            "macros",
            "micros",
            "price_est",
        }
        assert week["shopping_list"]["trace"] == basket
        for day in week["daily_menus"]:
            assert day["micros"]["B12_ug"] == daily
            assert day["meals"][0]["grams"]["trace"] == trace
            if kcal == 800:
                assert [m["micros"]["B12_ug"] for m in day["meals"]] == [
                    0.031,
                    0.0434,
                    0.0372,
                    0.0124,
                ]


@pytest.mark.parametrize("value", [False, None, "bad", -1.0, math.inf, math.nan, Fraction(-1)])
def test_invalid_mass_is_not_a_zero_or_a_default(
    sources: tuple[FoodDB, RecipeDB], value: object
) -> None:
    foods, recipes = sources
    recipe = recipes.recipes[0]
    recipe.ingredients["trace"] = cast(float, value)
    with pytest.raises(ValueError, match="nonnegative quantity"):
        recipes.scale_recipe_to_kcal(recipe, 200)
    with pytest.raises(ValueError, match="nonnegative quantity"):
        foods.aggregate_shopping([{"meals": [{"grams": {"trace": value}}]}])


@pytest.mark.parametrize(
    "text", ["bad", "1e-999999", "1e999999", "NaN", "sNaN", "-1", "19.999999999999999"]
)
def test_invalid_csv_entry_cannot_be_hidden_by_a_repeated_ingredient(
    sources: tuple[FoodDB, RecipeDB], tmp_path: Path, text: str
) -> None:
    foods, _ = sources
    path = tmp_path / "invalid.csv"
    path.write_text(
        f"name,meal,ingredients,tags\ninvalid,breakfast,trace:{text};trace:2,\n", encoding="utf-8"
    )
    with pytest.raises(ValueError, match="decimal quantity|CSV quantity"):
        RecipeDB(str(path), foods)


def test_invalid_reference_and_goal_fail_before_scaling(sources: tuple[FoodDB, RecipeDB]) -> None:
    foods, recipes = sources
    with pytest.raises(ValueError, match="Energy goal"):
        recipes.scale_recipe_to_kcal(recipes.recipes[0], 0)
    with pytest.raises(ValueError, match="Energy goal"):
        build_plate_day(_targets(0), [], "en", foods, recipes)
    foods.items["base"].per_g = 0
    with pytest.raises(ValueError, match="reference mass"):
        recipes.scale_recipe_to_kcal(recipes.recipes[0], 200)


@pytest.mark.parametrize(("mass", "goal"), [(5e-324, 1), (1e308, 1000)])
def test_positive_mass_must_fit_the_public_number(
    sources: tuple[FoodDB, RecipeDB], mass: float, goal: int
) -> None:
    _, recipes = sources
    recipe = recipes.recipes[0]
    recipe.ingredients["trace"] = mass
    with pytest.raises(ValueError, match="numeric range"):
        recipes.scale_recipe_to_kcal(recipe, goal)


def test_combined_mass_cannot_round_up_to_a_boundary(
    sources: tuple[FoodDB, RecipeDB], tmp_path: Path
) -> None:
    foods, _ = sources
    path = tmp_path / "lossy.csv"
    path.write_text(
        "name,meal,ingredients,tags\nlossy,breakfast,base:19; base:0.999999999999999,\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="Combined ingredient mass"):
        RecipeDB(str(path), foods)


def test_week_aggregates_meal_estimates_before_rounding(
    sources: tuple[FoodDB, RecipeDB], tmp_path: Path
) -> None:
    class PricedRecipes(RecipeDB):
        def scale_portion(
            self,
            recipe: Recipe,
            kcal_goal: int | Fraction,
            lang: Language,
            *,
            week: WeekNutrition | None = None,
        ) -> Portion:
            portion = super().scale_portion(recipe, kcal_goal, lang, week=week)
            return replace(portion, price_est=0.001)

    foods, _ = sources
    recipes = PricedRecipes(str(tmp_path / "recipes.csv"), foods)
    week = build_week(_targets(), [], "en", foods, recipes)
    assert [day["total_cost"] for day in week["daily_menus"]] == [0.0] * 7
    assert week["total_cost"] == 0.03
    assert week["daily_menus"][0]["meals"][0]["price_est"] == 0.001


@pytest.mark.parametrize(
    ("extra", "expected"),
    [(0.09999999999999999, 1.0), (0.1, 2.0), (0.10000000000000002, 2.0)],
)
def test_basket_rounds_exact_sum_before_converting_to_float(
    sources: tuple[FoodDB, RecipeDB], extra: float, expected: float
) -> None:
    foods, _ = sources
    meals = [{"grams": {"base": 1.4}}, {"grams": {"base": extra}}]
    basket = foods.aggregate_shopping([{"meals": meals}])
    assert basket[0]["grams"] == expected


@pytest.mark.parametrize(
    ("price", "expected"),
    [(2.6749999999999994, 2.67), (2.675, 2.68), (2.6750000000000003, 2.68), (2.685, 2.68)],
)
def test_price_rounds_exact_cents_half_even(
    sources: tuple[FoodDB, RecipeDB], price: float, expected: float
) -> None:
    foods, _ = sources
    foods.items["base"].price = price
    basket = foods.aggregate_shopping([{"meals": [{"grams": {"base": 100}}]}])
    assert basket[0]["price_est"] == expected


@pytest.mark.parametrize(
    ("key", "threshold"),
    [("fiber_g", 5), ("fat_g", 5), ("fat_g", 15), ("protein_g", 20), ("carbs_g", 30)],
)
@pytest.mark.parametrize("offset", [-1, 0, 1])
def test_macro_boundary_is_preserved_even_when_the_label_matches(
    sources: tuple[FoodDB, RecipeDB], key: str, threshold: int, offset: int
) -> None:
    foods, recipes = sources
    exact = Decimal(threshold) + Decimal(offset) / 1000
    # Balance one other macro to keep this synthetic portion at exactly 400 kcal.
    protein = exact if key == "protein_g" else Decimal(20)
    fat = exact if key == "fat_g" else Decimal(4)
    carbs = (400 - protein * 4 - fat * 9) / 4
    if key == "carbs_g":
        carbs = exact
        protein = (400 - carbs * 4 - fat * 9) / 4
    foods.items["base"] = replace(
        foods.items["base"],
        protein_g=float(protein),
        fat_g=float(fat),
        carbs_g=float(carbs),
        fiber_g=float(exact) if key == "fiber_g" else 3.0,
    )
    day = calculate_day(_targets(1600), [], "en", foods, recipes)
    contribution = day.meals[0].macros[key]
    assert contribution == exact
    assert (contribution < threshold) == (offset < 0)
    assert (contribution > threshold) == (offset > 0)
    assert day.public_plan().meals[0]["macros"][key] == threshold


def test_weekly_aliases_share_the_client_budget_before_generation(tmp_path: Path) -> None:
    """Bind a short budget before router imports in an isolated, rate-enabled app."""
    script = """
import json
from unittest.mock import patch
from app.security import rate_limit

assert rate_limit.RATE_LIMIT_WEEKLY_PLAN == "10/minute"
rate_limit.RATE_LIMIT_WEEKLY_PLAN = "2/minute"
from app.main import app
from app.middleware.api_tiers import TEST_KEY_PRO
from app.routers import premium_week, pro
from tests._client import open_test_client

canonical = "/api/v1/pro/meal/weekly"
alias = "/api/v1/premium/plan/week-flexible"
payload = {"targets": {"kcal": 800, "macros": {"protein_g": 80}, "micro": {"Fe_mg": 1}}}
results = []
with (
    open_test_client(app) as client,
    patch.object(pro, "build_week", wraps=pro.build_week) as current,
    patch.object(premium_week, "build_week", wraps=premium_week.build_week) as compatibility,
):
    assert app.state.limiter.enabled
    for index, (first, second) in enumerate(((canonical, alias), (alias, canonical)), start=1):
        headers = {"X-Forwarded-For": f"192.0.2.{index}"}
        denied = client.post(first, json=payload, headers=headers)
        assert denied.status_code == 401
        assert denied.headers["content-type"].startswith("application/json")
        assert denied.json()["detail"] == "API key required for PRO tier access"
        headers["X-API-Key"] = TEST_KEY_PRO
        codes = []
        for position, path in enumerate((first, second, first, second)):
            response = client.post(path, json=payload, headers=headers)
            assert response.headers["content-type"].startswith("application/json")
            codes.append(response.status_code)
            if response.status_code == 200:
                assert response.headers["X-RateLimit-Limit"] == "2"
                assert response.headers["X-RateLimit-Remaining"] == str(1 - position)
            if response.status_code == 429:
                error = response.json()
                assert set(error) == {"detail"} and isinstance(error["detail"], str)
                assert error["detail"]
        results.append([codes, current.call_count, compatibility.call_count])
print(json.dumps(results))
"""
    env = {
        "PATH": os.environ["PATH"],
        "TESTING": "true",
        "RATE_LIMITING_IN_TESTS": "true",
        "RATELIMIT_HEADERS_ENABLED": "true",
        "TRUSTED_PROXIES": "testclient",
        "APP_ENV": "test",
        "ENVIRONMENT": "test",
        "SERVER_SALT": "Aa1!" * 16,
        "DATABASE_URL": f"sqlite:///{tmp_path / 'weekly.db'}",
    }
    result = subprocess.run(
        [sys.executable, "-c", script],
        env=env,
        cwd=Path(__file__).resolve().parents[2],
        capture_output=True,
        text=True,
        check=True,
        timeout=90,
    )
    assert json.loads(result.stdout.strip().splitlines()[-1]) == [
        [[200, 200, 429, 429], 1, 1],
        [[200, 200, 429, 429], 2, 2],
    ]


def test_weekly_quota_openapi(client: TestClient) -> None:
    response = client.get("/openapi.json")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/json")
    schema = response.json()
    paths = schema["paths"]
    operation = paths["/api/v1/pro/meal/weekly"]["post"]
    assert operation["operationId"] == "generate_week_plan_api_v1_pro_meal_weekly_post"
    assert "/api/v1/premium/plan/week-flexible" not in paths
    limit = operation["responses"]["429"]["content"]["application/json"]["schema"]
    assert limit == {"$ref": "#/components/schemas/RateLimitErrorResponse"}
    assert schema["components"]["schemas"]["RateLimitErrorResponse"]["required"] == ["detail"]


def test_weekly_limit_decorator_uses_one_storage_scope(monkeypatch: pytest.MonkeyPatch) -> None:
    limiter = Limiter(key_func=rate_limit.rate_limit_client_key, storage_uri="memory://")
    monkeypatch.setattr(rate_limit, "limiter", limiter)
    shared = rate_limit.limit_if_available("2/minute", shared_scope=rate_limit.WEEKLY_PLAN_SCOPE)

    @shared
    def canonical(request: Request) -> Response:
        return Response(status_code=200)

    @shared
    def bridge(request: Request) -> Response:
        return Response(status_code=200)

    def request_for(path: str) -> Request:
        return Request(
            {
                "type": "http",
                "method": "POST",
                "path": path,
                "client": ("192.0.2.1", 1234),
                "headers": [],
            }
        )

    assert canonical(request_for("/canonical")).status_code == 200
    assert bridge(request_for("/bridge")).status_code == 200
    with pytest.raises(RateLimitExceeded):
        canonical(request_for("/canonical"))


def test_week_rechecks_mutable_inputs_and_keeps_outputs_independent(
    sources: tuple[FoodDB, RecipeDB], monkeypatch: pytest.MonkeyPatch
) -> None:
    foods, recipes = sources
    base = foods.items["base"]
    choose = recipes.pick_base_recipe
    count = 0

    def pick(flags: list[str], index: int) -> Recipe | None:
        nonlocal count
        count += 1
        if count == 5:
            base.micros["B12_ug"] = 0.02
        if count == 9:
            base.per_g = 50.0
        if count == 13:
            recipes.recipes[0].ingredients["trace"] = 0.08
        return choose(flags, index)

    monkeypatch.setattr(recipes, "pick_base_recipe", pick)
    days = build_week(_targets(), [], "en", foods, recipes)["daily_menus"]
    assert days[0]["micros"]["B12_ug"] == 0.124
    assert days[1]["micros"]["B12_ug"] == 0.08
    assert days[2]["meals"][0]["grams"] == {"base": 50.0, "trace": 0.016}
    assert days[3]["meals"][0]["grams"] == {"base": 50.0, "trace": 0.04}
    days[3]["meals"][0]["grams"]["base"] = 0.0
    assert days[4]["meals"][0]["grams"]["base"] == 50.0


def test_cached_number_one_cannot_authorize_a_boolean(
    sources: tuple[FoodDB, RecipeDB], monkeypatch: pytest.MonkeyPatch
) -> None:
    foods, recipes = sources
    foods.items["base"].micros["Fe_mg"] = 1
    choose = recipes.pick_base_recipe

    def pick(flags: list[str], index: int) -> Recipe | None:
        if index == 1:
            foods.items["base"].micros["Fe_mg"] = True
        return choose(flags, index)

    monkeypatch.setattr(recipes, "pick_base_recipe", pick)
    with pytest.raises(ValueError, match="nonnegative quantity"):
        build_week(_targets(), [], "en", foods, recipes)


@pytest.mark.parametrize(
    ("router", "route"),
    [(pro, "/api/v1/pro/meal/weekly"), (premium_week, "/api/v1/premium/plan/week-flexible")],
)
def test_weekly_planner_runs_off_loop_and_preserves_generation_error(
    client: TestClient,
    pro_headers: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
    router: ModuleType,
    route: str,
) -> None:
    observed_event_loops: list[bool] = []

    def fail_generation(**kwargs: object) -> NoReturn:
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            observed_event_loops.append(False)
        else:
            observed_event_loops.append(True)
        raise ValueError("synthetic planner failure")

    monkeypatch.setattr(router, "build_week", fail_generation)
    response = client.post(route, json={"targets": _targets()}, headers=pro_headers)
    assert observed_event_loops == [False]
    assert response.status_code == 500
    assert response.headers["content-type"].startswith("application/json")
    error = response.json()
    assert error["status"] == "error"
    assert error["code"] == "weekly_generation_failed"
    assert error["stage"] == "generation"
    assert error["detail"] == error["message"] == "Failed to generate plan"
    assert "synthetic planner failure" not in response.text


@pytest.mark.parametrize(
    ("fiber", "total", "shown", "sum_of_labels"),
    [(3.76, "15.04", 15.0, 15.2), (1.3504, "5.4016", 5.4, 5.6)],
)
def test_four_portions_scale_the_source_fiber_before_display(
    sources: tuple[FoodDB, RecipeDB], fiber: float, total: str, shown: float, sum_of_labels: float
) -> None:
    foods, recipes = sources
    foods.items["base"].fiber_g = fiber
    recipe = recipes.recipes[0]
    single = recipes.scale_portion(recipe, 200, "en")
    four = recipes.scale_portion(recipe, 800, "en")
    assert four.macros["fiber_g"] == 4 * single.macros["fiber_g"] == Decimal(total)
    assert four.meal().macros["fiber_g"] == shown
    assert 4 * single.meal().macros["fiber_g"] == sum_of_labels
    assert shown != sum_of_labels


def test_same_ingredient_with_distinct_profiles_and_replay(
    sources: tuple[FoodDB, RecipeDB],
) -> None:
    foods, recipes = sources
    foods.items["base"].micros["K_mg"] = 92.736
    recipe = replace(recipes.recipes[0], ingredients={"base": 100.0, "trace": 0.64})
    trace = foods.items["trace"]
    original = replace(trace, micros={**trace.micros, "K_mg": 38758.0})
    revised = replace(trace, micros={**trace.micros, "K_mg": 38800.0})
    week = WeekNutrition()
    portions = []
    for profile in (original, revised, original):
        foods.items["trace"] = profile
        portions.append(recipes.scale_portion(recipe, 200, "en", week=week))
    first, second, replay = portions
    assert first.micros["K_mg"] == Decimal("340.7872")
    assert second.micros["K_mg"] == Decimal("341.056")
    assert second.micros["K_mg"] - first.micros["K_mg"] == Decimal("0.2688")
    assert [portion.meal().micros["K_mg"] for portion in portions] == [340.8, 341.1, 340.8]
    assert replay == first
