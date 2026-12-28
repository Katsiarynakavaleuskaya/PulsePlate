"""HTTP and model contracts for the legacy premium weekly plan."""

from __future__ import annotations

import os
from collections.abc import Callable, Iterator, Mapping
from copy import deepcopy
from typing import TYPE_CHECKING, NamedTuple
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError

from tests._route_patch import find_route_endpoint, patch_endpoint_global

if TYPE_CHECKING:
    from httpx2 import Response

    from app.services.legacy_premium_weekly_plan import WeeklyMenuBuilder
    from core.menu_engine import WeekMenu
    from core.targets import UserProfile

_PATH = "/api/v1/premium/plan/week"


class _MenuCalls(NamedTuple):
    getter: Mock
    builder: Mock
    original_getter: Callable[[], WeeklyMenuBuilder | None]


def _controlled_week(profile: UserProfile) -> dict[str, object]:
    """Exercise fallback fields on day one and explicit totals on the remaining days."""
    return {
        "week_start": "2026-03-09",
        "daily_menus": [
            {
                "date": "2026-03-09",
                "meals": [{"kcal": 320}, {"kcal": 180}],
                "estimated_cost": 8,
            },
            *[
                {
                    "date": f"2026-03-{day}",
                    "meals": [{"kcal": 300 + day}],
                    "total_kcal": 500 + day,
                    "daily_cost": day - 1,
                    "estimated_cost": 20,
                }
                for day in range(10, 16)
            ],
        ],
        "total_cost": 84.0,
        "adherence_score": 0.75,
        "weekly_coverage": {"protein": 0.9},
        "shopping_list": {"oats": 400.0},
    }


@pytest.fixture
def menu_calls(
    test_environment: None, app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> Iterator[_MenuCalls]:
    """Keep the test key and the route's getter in place until the client shuts down."""
    endpoint = find_route_endpoint(app=app, path=_PATH, method="POST")
    assert endpoint.__module__ == "app.routers.legacy_premium_weekly_plan"
    assert endpoint.__name__ == "api_weekly_menu"
    original = endpoint.__globals__["get_weekly_menu_builder"]
    previous = {
        key: os.getenv(key) for key in ("API_KEY", "API_KEY_REQUIRED", "VIP_MODULE_ENABLED")
    }
    builder = Mock(side_effect=_controlled_week)
    getter = Mock(return_value=builder)
    with monkeypatch.context() as patch:
        patch.setenv("API_KEY", "test_key")
        patch.setenv("API_KEY_REQUIRED", "true")
        patch.setenv("VIP_MODULE_ENABLED", "true")
        patch_endpoint_global(
            monkeypatch=patch, endpoint=endpoint, name="get_weekly_menu_builder", value=getter
        )
        yield _MenuCalls(getter, builder, original)
    assert endpoint.__globals__["get_weekly_menu_builder"] is original
    assert {key: os.getenv(key) for key in previous} == previous


def _assert_success(
    response: Response, calls: _MenuCalls, payload: Mapping[str, object]
) -> dict[str, object]:
    from core.targets import UserProfile

    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("application/json")
    calls.getter.assert_called_once_with()
    calls.builder.assert_called_once()
    (profile,) = calls.builder.call_args.args
    assert not calls.builder.call_args.kwargs
    assert isinstance(profile, UserProfile)
    assert profile.sex == payload["sex"]
    assert isinstance(profile.age, int) and not isinstance(profile.age, bool)
    assert profile.age == payload["age"]
    assert profile.height_cm == payload["height_cm"]
    assert profile.weight_kg == payload["weight_kg"]
    assert profile.activity == payload["activity"]
    assert profile.goal == ("loss" if payload["goal"] == "lose" else payload["goal"])
    assert profile.life_stage == "adult"
    assert profile.diet_flags == set()
    assert profile.medical_conditions == set()
    data = response.json()
    assert isinstance(data, dict)
    return data


def _assert_controlled_week(
    response: Response, calls: _MenuCalls, payload: Mapping[str, object]
) -> None:
    data = _assert_success(response, calls, payload)
    # Daily costs sum to 77. The independently supplied weekly total is 84.
    assert data == {
        "week_summary": {"week_start": "2026-03-09", "total_days": 7, "avg_daily_cost": 11.0},
        "daily_menus": [
            {
                "date": date,
                "meals": [{"kcal": kcal} for kcal in meals],
                "total_kcal": total,
                "daily_cost": cost,
            }
            for date, meals, total, cost in (
                ("2026-03-09", (320, 180), 500, 8),
                ("2026-03-10", (310,), 510, 9),
                ("2026-03-11", (311,), 511, 10),
                ("2026-03-12", (312,), 512, 11),
                ("2026-03-13", (313,), 513, 12),
                ("2026-03-14", (314,), 514, 13),
                ("2026-03-15", (315,), 515, 14),
            )
        ],
        "total_cost": 84.0,
        "adherence_score": 0.75,
        "weekly_coverage": {"protein": 0.9},
        "shopping_list": {"oats": 400.0},
    }


def _capture_real_week(calls: _MenuCalls) -> list[WeekMenu]:
    """Observe the original getter and preserve a snapshot before FitChef serializes the menu."""
    from core.menu_engine import WeekMenu, make_weekly_menu

    snapshots: list[WeekMenu] = []

    def get_builder() -> Mock:
        builder = calls.original_getter()
        assert builder is not None
        assert builder is make_weekly_menu

        def build(profile: UserProfile) -> WeekMenu:
            week = builder(profile)
            assert isinstance(week, WeekMenu)
            snapshots.append(deepcopy(week))
            return week

        calls.builder.side_effect = build
        return calls.builder

    calls.getter.side_effect = get_builder
    return snapshots


def _assert_real_week(data: dict[str, object], week: WeekMenu) -> None:
    days = week.daily_menus
    assert [day.date for day in days] == [f"day_{number}" for number in range(1, 8)]
    for day in days:
        assert day.meals
        for meal in day.meals:
            assert isinstance(meal["title"], str) and meal["title"]
            assert isinstance(meal["kcal"], (int, float)) and not isinstance(meal["kcal"], bool)
            assert isinstance(meal["ingredients"], list)
            assert isinstance(meal["detailed_nutrients"], dict)
    assert data == {
        "week_summary": {
            "week_start": week.week_start,
            "total_days": 7,
            "avg_daily_cost": round(sum(day.estimated_cost for day in days) / 7, 2),
        },
        "daily_menus": [
            {
                "date": day.date,
                "meals": day.meals,
                "total_kcal": sum(meal["kcal"] for meal in day.meals),
                "daily_cost": day.estimated_cost,
            }
            for day in days
        ],
        "weekly_coverage": week.weekly_coverage,
        "shopping_list": week.shopping_list,
        "total_cost": week.total_cost,
        "adherence_score": week.adherence_score,
    }


def _assert_invalid_payload(response: Response, calls: _MenuCalls) -> None:
    assert response.status_code == 422, response.text
    assert response.headers["content-type"].startswith("application/json")
    assert response.json() == {"detail": "Invalid weekly plan request payload"}
    calls.getter.assert_not_called()
    calls.builder.assert_not_called()


def _assert_invalid_profile_field(
    payload: Mapping[str, object],
    loc: tuple[str] | tuple[str, int],
    invalid_value: str,
    replacement: str | list[str],
) -> None:
    from app.schemas.legacy_premium_weekly_plan import LegacyWeekPlanRequest
    from app.schemas.vip import WeeklyPlanRequest

    with pytest.raises(ValidationError) as exc:
        LegacyWeekPlanRequest.model_validate(payload)
    (error,) = exc.value.errors()
    assert error["loc"] == loc
    assert error["input"] == invalid_value

    repaired = LegacyWeekPlanRequest.model_validate({**payload, loc[0]: replacement})
    WeeklyPlanRequest.model_validate(repaired.model_dump(exclude_none=True))


def _assert_invalid_target(targets: object, field: str, key: str) -> None:
    from app.schemas.nutrition_targets import TargetsIn

    with pytest.raises(ValidationError) as exc:
        TargetsIn.model_validate(targets)
    (error,) = exc.value.errors()
    assert error["loc"] == (field,)
    assert error["type"] == "value_error"
    assert error["msg"] == f"Value error, {field}[{key}] must be a finite number >= 0"


@pytest.mark.usefixtures("menu_calls")
class TestPremiumWeekCoverageCombined:
    """Check the HTTP response and where each request stopped."""

    def test_premium_week_plan_creation(self, client: TestClient, menu_calls: _MenuCalls) -> None:
        """Test basic premium week plan creation."""
        payload = {
            "sex": "male",
            "age": 30,
            "height_cm": 175.0,
            "weight_kg": 70.0,
            "activity": "moderate",
            "goal": "maintain",
            "lang": "en",
            "diet_flags": [],
        }

        response = client.post(_PATH, json=payload, headers={"X-API-Key": "test_key"})
        _assert_controlled_week(response, menu_calls, payload)

    def test_premium_week_plan_creation_female(
        self, client: TestClient, menu_calls: _MenuCalls
    ) -> None:
        """Test premium week plan creation for female."""
        payload = {
            "sex": "female",
            "age": 25,
            "height_cm": 165.0,
            "weight_kg": 60.0,
            "activity": "moderate",
            "goal": "maintain",
            "lang": "en",
            "diet_flags": [],
        }

        response = client.post(_PATH, json=payload, headers={"X-API-Key": "test_key"})
        _assert_controlled_week(response, menu_calls, payload)

    def test_premium_week_plan_creation_athlete(
        self, client: TestClient, menu_calls: _MenuCalls
    ) -> None:
        """Test premium week plan creation for athlete."""
        payload = {
            "sex": "male",
            "age": 28,
            "height_cm": 180.0,
            "weight_kg": 80.0,
            "activity": "very_active",
            "goal": "gain",
            "lang": "en",
            "diet_flags": [],
        }

        response = client.post(_PATH, json=payload, headers={"X-API-Key": "test_key"})
        _assert_controlled_week(response, menu_calls, payload)

    def test_premium_week_plan_creation_pregnant(
        self, client: TestClient, menu_calls: _MenuCalls
    ) -> None:
        """Reject a life stage supplied as a diet flag."""
        payload = {
            "sex": "female",
            "age": 30,
            "height_cm": 170.0,
            "weight_kg": 65.0,
            "activity": "moderate",
            "goal": "maintain",
            "lang": "en",
            "diet_flags": ["pregnant"],
        }

        response = client.post(_PATH, json=payload, headers={"X-API-Key": "test_key"})
        _assert_invalid_payload(response, menu_calls)
        _assert_invalid_profile_field(payload, ("diet_flags", 0), "pregnant", [])

    def test_premium_week_plan_creation_russian(
        self, client: TestClient, menu_calls: _MenuCalls
    ) -> None:
        """Accept the Russian language request."""
        payload = {
            "sex": "male",
            "age": 35,
            "height_cm": 175.0,
            "weight_kg": 75.0,
            "activity": "moderate",
            "goal": "maintain",
            "lang": "ru",
            "diet_flags": [],
        }

        response = client.post(_PATH, json=payload, headers={"X-API-Key": "test_key"})
        _assert_controlled_week(response, menu_calls, payload)

    def test_premium_week_plan_creation_spanish(
        self, client: TestClient, menu_calls: _MenuCalls
    ) -> None:
        """Accept the Spanish language request."""
        payload = {
            "sex": "female",
            "age": 32,
            "height_cm": 160.0,
            "weight_kg": 55.0,
            "activity": "moderate",
            "goal": "maintain",
            "lang": "es",
            "diet_flags": [],
        }

        response = client.post(_PATH, json=payload, headers={"X-API-Key": "test_key"})
        _assert_controlled_week(response, menu_calls, payload)

    def test_premium_week_plan_creation_edge_ages(
        self, client: TestClient, menu_calls: _MenuCalls
    ) -> None:
        """Accept an 18-year-old profile."""
        payload_min = {
            "sex": "male",
            "age": 18,
            "height_cm": 175.0,
            "weight_kg": 70.0,
            "activity": "moderate",
            "goal": "maintain",
            "lang": "en",
            "diet_flags": [],
        }

        response = client.post(_PATH, json=payload_min, headers={"X-API-Key": "test_key"})
        _assert_controlled_week(response, menu_calls, payload_min)

    def test_premium_week_plan_creation_validation_errors(
        self, client: TestClient, menu_calls: _MenuCalls
    ) -> None:
        """Reject a profile missing height and weight."""
        invalid_payload = {
            "sex": "male",
            "age": 30,
            # Missing height_cm and weight_kg
            "activity": "moderate",
            "goal": "maintain",
            "lang": "en",
            "diet_flags": [],
        }

        response = client.post(_PATH, json=invalid_payload, headers={"X-API-Key": "test_key"})
        _assert_invalid_payload(response, menu_calls)

    def test_premium_week_plan_creation_malformed_json(
        self, client: TestClient, menu_calls: _MenuCalls
    ) -> None:
        """Reject invalid field types and values in syntactically valid JSON."""
        invalid_payload = {
            "sex": "invalid_sex",
            "age": "not_a_number",
            "height_cm": "not_a_number",
            "weight_kg": "not_a_number",
            "activity": "invalid_activity",
            "goal": "invalid_goal",
            "lang": "en",
            "diet_flags": [],
        }

        response = client.post(_PATH, json=invalid_payload, headers={"X-API-Key": "test_key"})
        _assert_invalid_payload(response, menu_calls)

    def test_premium_week_plan_creation_truly_malformed_json(
        self, client: TestClient, menu_calls: _MenuCalls
    ) -> None:
        """Report the parser error at the end of an unfinished list."""
        malformed_json = (
            '{"sex": "male", "age": 30, "height_cm": 175.0, '
            '"weight_kg": 70.0, "activity": "moderate", '
            '"goal": "maintain", "lang": "en", "diet_flags": ['
        )

        response = client.post(
            _PATH,
            content=malformed_json,
            headers={"X-API-Key": "test_key", "Content-Type": "application/json"},
        )
        assert response.status_code == 422, response.text
        assert response.headers["content-type"].startswith("application/json")
        assert response.json() == {
            "detail": [
                {
                    "type": "json_invalid",
                    "loc": ["body", len(malformed_json)],
                    "msg": "JSON decode error",
                    "input": {},
                    "ctx": {"error": "Expecting value"},
                }
            ]
        }
        menu_calls.getter.assert_not_called()
        menu_calls.builder.assert_not_called()

    def test_premium_week_plan_creation_high_weight(
        self, client: TestClient, menu_calls: _MenuCalls
    ) -> None:
        """Test premium week plan creation with high weight."""
        payload = {
            "sex": "male",
            "age": 30,
            "height_cm": 175.0,
            "weight_kg": 150.0,  # High weight
            "activity": "moderate",
            "goal": "maintain",
            "lang": "en",
            "diet_flags": [],
        }

        response = client.post(_PATH, json=payload, headers={"X-API-Key": "test_key"})
        _assert_controlled_week(response, menu_calls, payload)

    def test_premium_week_plan_creation_low_weight(
        self, client: TestClient, menu_calls: _MenuCalls
    ) -> None:
        """Test premium week plan creation with low weight."""
        payload = {
            "sex": "female",
            "age": 25,
            "height_cm": 165.0,
            "weight_kg": 40.0,  # Low weight
            "activity": "moderate",
            "goal": "maintain",
            "lang": "en",
            "diet_flags": [],
        }

        response = client.post(_PATH, json=payload, headers={"X-API-Key": "test_key"})
        _assert_controlled_week(response, menu_calls, payload)

    def test_premium_week_plan_creation_tall_person(
        self, client: TestClient, menu_calls: _MenuCalls
    ) -> None:
        """Test premium week plan creation for tall person."""
        payload = {
            "sex": "male",
            "age": 30,
            "height_cm": 200.0,  # Tall person
            "weight_kg": 90.0,
            "activity": "moderate",
            "goal": "maintain",
            "lang": "en",
            "diet_flags": [],
        }

        response = client.post(_PATH, json=payload, headers={"X-API-Key": "test_key"})
        _assert_controlled_week(response, menu_calls, payload)

    def test_premium_week_plan_creation_short_person(
        self, client: TestClient, menu_calls: _MenuCalls
    ) -> None:
        """Test premium week plan creation for short person."""
        payload = {
            "sex": "female",
            "age": 25,
            "height_cm": 140.0,  # Short person
            "weight_kg": 45.0,
            "activity": "moderate",
            "goal": "maintain",
            "lang": "en",
            "diet_flags": [],
        }

        response = client.post(_PATH, json=payload, headers={"X-API-Key": "test_key"})
        _assert_controlled_week(response, menu_calls, payload)

    def test_premium_week_plan_creation_teen(
        self, client: TestClient, menu_calls: _MenuCalls
    ) -> None:
        """Test premium week plan creation for teenager."""
        payload = {
            "sex": "male",
            "age": 16,
            "height_cm": 170.0,
            "weight_kg": 60.0,
            "activity": "moderate",
            "goal": "maintain",
            "lang": "en",
            "diet_flags": [],
        }

        response = client.post(_PATH, json=payload, headers={"X-API-Key": "test_key"})
        _assert_controlled_week(response, menu_calls, payload)

    def test_premium_week_plan_creation_elderly(
        self, client: TestClient, menu_calls: _MenuCalls
    ) -> None:
        """Activity "low" is invalid even when age 75 is allowed."""
        payload = {
            "sex": "female",
            "age": 75,
            "height_cm": 160.0,
            "weight_kg": 65.0,
            "activity": "low",
            "goal": "maintain",
            "lang": "en",
            "diet_flags": [],
        }

        response = client.post(_PATH, json=payload, headers={"X-API-Key": "test_key"})
        _assert_invalid_payload(response, menu_calls)
        _assert_invalid_profile_field(payload, ("activity",), "low", "light")

    def test_premium_week_plan_creation_high_activity(
        self, client: TestClient, menu_calls: _MenuCalls
    ) -> None:
        """Test premium week plan creation with high activity level."""
        payload = {
            "sex": "male",
            "age": 30,
            "height_cm": 175.0,
            "weight_kg": 70.0,
            "activity": "very_active",
            "goal": "maintain",
            "lang": "en",
            "diet_flags": [],
        }

        response = client.post(_PATH, json=payload, headers={"X-API-Key": "test_key"})
        _assert_controlled_week(response, menu_calls, payload)

    def test_premium_week_plan_creation_low_activity(
        self, client: TestClient, menu_calls: _MenuCalls
    ) -> None:
        """Reject "low" as an activity level."""
        payload = {
            "sex": "female",
            "age": 30,
            "height_cm": 165.0,
            "weight_kg": 60.0,
            "activity": "low",
            "goal": "maintain",
            "lang": "en",
            "diet_flags": [],
        }

        response = client.post(_PATH, json=payload, headers={"X-API-Key": "test_key"})
        _assert_invalid_payload(response, menu_calls)
        _assert_invalid_profile_field(payload, ("activity",), "low", "light")

    def test_premium_week_plan_creation_weight_loss_goal(
        self, client: TestClient, menu_calls: _MenuCalls
    ) -> None:
        """Normalize the legacy "lose" goal to "loss"."""
        payload = {
            "sex": "male",
            "age": 30,
            "height_cm": 175.0,
            "weight_kg": 80.0,
            "activity": "moderate",
            "goal": "lose",
            "lang": "en",
            "diet_flags": [],
        }

        response = client.post(_PATH, json=payload, headers={"X-API-Key": "test_key"})
        _assert_controlled_week(response, menu_calls, payload)

    def test_premium_week_plan_creation_weight_gain_goal(
        self, client: TestClient, menu_calls: _MenuCalls
    ) -> None:
        """Test premium week plan creation with weight gain goal."""
        payload = {
            "sex": "male",
            "age": 30,
            "height_cm": 175.0,
            "weight_kg": 60.0,
            "activity": "moderate",
            "goal": "gain",
            "lang": "en",
            "diet_flags": [],
        }

        response = client.post(_PATH, json=payload, headers={"X-API-Key": "test_key"})
        _assert_controlled_week(response, menu_calls, payload)

    def test_week_plan_missing_all_fields_line_140(
        self, client: TestClient, menu_calls: _MenuCalls
    ) -> None:
        """Reject a request without a profile or targets."""
        payload: dict[str, object] = {}

        response = client.post(_PATH, json=payload, headers={"X-API-Key": "test_key"})
        _assert_invalid_payload(response, menu_calls)

    def test_week_plan_valid_request(self, client: TestClient, menu_calls: _MenuCalls) -> None:
        """Serialize the original WeekMenu returned by the real generator."""
        payload = {
            "sex": "male",
            "age": 30,
            "height_cm": 175.0,
            "weight_kg": 70.0,
            "activity": "moderate",
            "goal": "maintain",
            "lang": "en",
            "diet_flags": [],
        }

        snapshots = _capture_real_week(menu_calls)
        response = client.post(_PATH, json=payload, headers={"X-API-Key": "test_key"})
        data = _assert_success(response, menu_calls, payload)
        (week,) = snapshots
        _assert_real_week(data, week)

    def test_week_plan_targets_only_returns_422(
        self, client: TestClient, menu_calls: _MenuCalls
    ) -> None:
        """Reject targets without profile fields inside the VIP alias."""
        payload: dict[str, object] = {
            "targets": {
                "kcal": 2000.0,
                "protein": 80.0,
                "carbs": 250.0,
                "fat": 70.0,
                "fiber": 30.0,
            },
            "lang": "en",
            "diet_flags": [],
        }

        response = client.post(_PATH, json=payload, headers={"X-API-Key": "test_key"})
        assert response.status_code == 422, response.text
        assert response.headers["content-type"].startswith("application/json")
        assert response.json() == {
            "detail": (
                "Targets-based weekly plans are not supported on this endpoint. "
                "Provide full profile data or use /api/v1/premium/plan/week-flexible."
            )
        }
        menu_calls.getter.assert_called_once_with()
        menu_calls.builder.assert_not_called()

    def test_week_plan_with_macros_validation(
        self, client: TestClient, menu_calls: _MenuCalls
    ) -> None:
        """The supplied macros lack both kcal and micro."""
        payload = {
            "sex": "male",
            "age": 30,
            "height_cm": 175.0,
            "weight_kg": 70.0,
            "activity": "moderate",
            "goal": "maintain",
            "lang": "en",
            "diet_flags": [],
            "targets": {
                "macros": {
                    "protein_g": 100.0,
                    "fat_g": 60.0,
                    "carbs_g": 200.0,
                }
            },
        }

        response = client.post(_PATH, json=payload, headers={"X-API-Key": "test_key"})
        _assert_invalid_payload(response, menu_calls)

    def test_week_plan_with_micros_validation(
        self, client: TestClient, menu_calls: _MenuCalls
    ) -> None:
        """The supplied micro values lack both kcal and macros."""
        payload = {
            "sex": "male",
            "age": 30,
            "height_cm": 175.0,
            "weight_kg": 70.0,
            "activity": "moderate",
            "goal": "maintain",
            "lang": "en",
            "diet_flags": [],
            "targets": {
                "micro": {
                    "vitamin_c_mg": 90.0,
                    "iron_mg": 14.0,
                }
            },
        }

        response = client.post(_PATH, json=payload, headers={"X-API-Key": "test_key"})
        _assert_invalid_payload(response, menu_calls)

    def test_week_plan_with_invalid_macros(
        self, client: TestClient, menu_calls: _MenuCalls
    ) -> None:
        """Reject a negative protein target."""
        payload = {
            "sex": "male",
            "age": 30,
            "height_cm": 175.0,
            "weight_kg": 70.0,
            "activity": "moderate",
            "goal": "maintain",
            "lang": "en",
            "diet_flags": [],
            "targets": {
                "kcal": 2000,
                "macros": {
                    "protein_g": -10.0,  # Invalid negative value
                    "fat_g": 60.0,
                    "carbs_g": 200.0,
                },
                "micro": {"vitamin_c_mg": 90.0},
                "water_ml": 2000,
            },
        }

        response = client.post(_PATH, json=payload, headers={"X-API-Key": "test_key"})
        _assert_invalid_payload(response, menu_calls)
        _assert_invalid_target(payload["targets"], "macros", "protein_g")

    def test_week_plan_with_invalid_micros(
        self, client: TestClient, menu_calls: _MenuCalls
    ) -> None:
        """Reject a negative vitamin C target."""
        payload = {
            "sex": "male",
            "age": 30,
            "height_cm": 175.0,
            "weight_kg": 70.0,
            "activity": "moderate",
            "goal": "maintain",
            "lang": "en",
            "diet_flags": [],
            "targets": {
                "kcal": 2000,
                "macros": {"protein_g": 100.0, "fat_g": 60.0, "carbs_g": 200.0},
                "micro": {
                    "vitamin_c_mg": -90.0,  # Invalid negative value
                    "iron_mg": 14.0,
                },
                "water_ml": 2000,
            },
        }

        response = client.post(_PATH, json=payload, headers={"X-API-Key": "test_key"})
        _assert_invalid_payload(response, menu_calls)
        _assert_invalid_target(payload["targets"], "micro", "vitamin_c_mg")

    def test_week_plan_with_negative_macros(
        self, client: TestClient, menu_calls: _MenuCalls
    ) -> None:
        """Reject all-negative macro targets."""
        payload = {
            "sex": "male",
            "age": 30,
            "height_cm": 175.0,
            "weight_kg": 70.0,
            "activity": "moderate",
            "goal": "maintain",
            "lang": "en",
            "diet_flags": [],
            "targets": {
                "kcal": 2000,
                "macros": {
                    "protein_g": -50.0,
                    "fat_g": -30.0,
                    "carbs_g": -100.0,
                },
                "micro": {"vitamin_c_mg": 90.0},
                "water_ml": 2000,
            },
        }

        response = client.post(_PATH, json=payload, headers={"X-API-Key": "test_key"})
        _assert_invalid_payload(response, menu_calls)
        _assert_invalid_target(payload["targets"], "macros", "protein_g")

    def test_week_plan_with_negative_micros(
        self, client: TestClient, menu_calls: _MenuCalls
    ) -> None:
        """Reject all-negative micro targets."""
        payload = {
            "sex": "male",
            "age": 30,
            "height_cm": 175.0,
            "weight_kg": 70.0,
            "activity": "moderate",
            "goal": "maintain",
            "lang": "en",
            "diet_flags": [],
            "targets": {
                "kcal": 2000,
                "macros": {"protein_g": 100.0, "fat_g": 60.0, "carbs_g": 200.0},
                "micro": {
                    "vitamin_c_mg": -50.0,
                    "iron_mg": -10.0,
                },
                "water_ml": 2000,
            },
        }

        response = client.post(_PATH, json=payload, headers={"X-API-Key": "test_key"})
        _assert_invalid_payload(response, menu_calls)
        _assert_invalid_target(payload["targets"], "micro", "vitamin_c_mg")

    def test_week_plan_with_non_numeric_macros(
        self, client: TestClient, menu_calls: _MenuCalls
    ) -> None:
        """Reject a nonnumeric protein target."""
        payload = {
            "sex": "male",
            "age": 30,
            "height_cm": 175.0,
            "weight_kg": 70.0,
            "activity": "moderate",
            "goal": "maintain",
            "lang": "en",
            "diet_flags": [],
            "targets": {
                "kcal": 2000,
                "macros": {
                    "protein_g": "not-a-number",
                },
                "micro": {"vitamin_c_mg": 90.0},
                "water_ml": 2000,
            },
        }

        response = client.post(_PATH, json=payload, headers={"X-API-Key": "test_key"})
        _assert_invalid_payload(response, menu_calls)
        _assert_invalid_target(payload["targets"], "macros", "protein_g")

    def test_week_plan_with_non_numeric_micros(
        self, client: TestClient, menu_calls: _MenuCalls
    ) -> None:
        """Reject a nonnumeric vitamin C target."""
        payload = {
            "sex": "male",
            "age": 30,
            "height_cm": 175.0,
            "weight_kg": 70.0,
            "activity": "moderate",
            "goal": "maintain",
            "lang": "en",
            "diet_flags": [],
            "targets": {
                "kcal": 2000,
                "macros": {"protein_g": 100.0, "fat_g": 60.0, "carbs_g": 200.0},
                "micro": {
                    "vitamin_c_mg": "not-a-number",
                },
                "water_ml": 2000,
            },
        }

        response = client.post(_PATH, json=payload, headers={"X-API-Key": "test_key"})
        _assert_invalid_payload(response, menu_calls)
        _assert_invalid_target(payload["targets"], "micro", "vitamin_c_mg")


def test_targets_in_macros_type_validation_direct() -> None:
    """Reject just the nonnumeric protein value, with all required fields present."""
    _assert_invalid_target(
        {"kcal": 2000, "macros": {"protein_g": "not-a-number"}, "micro": {"vitamin_c_mg": 90}},
        "macros",
        "protein_g",
    )


def test_targets_in_micro_type_validation_direct() -> None:
    """Reject just the nonnumeric vitamin C value, with all required fields present."""
    _assert_invalid_target(
        {"kcal": 2000, "macros": {"protein_g": 100}, "micro": {"vitamin_c_mg": "not-a-number"}},
        "micro",
        "vitamin_c_mg",
    )


@pytest.mark.usefixtures("menu_calls")
def test_week_plan_validator_accepts_low_numeric_values(
    client: TestClient, menu_calls: _MenuCalls
) -> None:
    """The schema accepts age one and positive height and weight."""
    payload = {
        "sex": "male",
        "age": 1,
        "height_cm": 50.0,
        "weight_kg": 3.0,
        "activity": "sedentary",
        "goal": "maintain",
        "lang": "en",
        "diet_flags": [],
    }
    response = client.post(_PATH, json=payload, headers={"X-API-Key": "test_key"})
    _assert_controlled_week(response, menu_calls, payload)
