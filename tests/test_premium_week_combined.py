"""HTTP contracts for the combined premium weekly-plan compatibility tests."""

from __future__ import annotations

import os
from collections.abc import Iterator
from typing import TYPE_CHECKING, NamedTuple
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tests._route_patch import find_route_endpoint, patch_endpoint_global

if TYPE_CHECKING:
    from httpx2 import Response

_PATH = "/api/v1/premium/plan/week"


class _MenuCalls(NamedTuple):
    getter: Mock
    builder: Mock


def _build_week(profile: object) -> dict[str, object]:
    """Return fresh menu data with both calculated and explicit daily totals."""
    return {
        "week_start": "2026-03-09",
        "daily_menus": [
            {
                "date": "2026-03-09",
                "meals": [{"kcal": 320}, {"kcal": 180}],
                "estimated_cost": 8,
            },
            # Explicit totals differ from meal sums to catch accidental recalculation.
            *[
                {
                    "date": f"2026-03-{day}",
                    "meals": [{"kcal": 300 + day}],
                    "total_kcal": 500 + day,
                    "daily_cost": day - 1,
                }
                for day in range(10, 16)
            ],
        ],
        "total_cost": 84.0,
        "adherence_score": 0.75,
        "weekly_coverage": {"protein": 0.9},
        "shopping_list": {"oats": 400.0},
    }


@pytest.fixture(autouse=True)
def menu_calls(
    test_environment: None, app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> Iterator[_MenuCalls]:
    """Keep the required key and registered getter in place through client shutdown."""
    endpoint = find_route_endpoint(app=app, path=_PATH, method="POST")
    assert endpoint.__module__ == "app.routers.legacy_premium_weekly_plan"
    assert endpoint.__name__ == "api_weekly_menu"
    original_getter = endpoint.__globals__["get_weekly_menu_builder"]
    previous = {
        key: os.getenv(key) for key in ("API_KEY", "API_KEY_REQUIRED", "VIP_MODULE_ENABLED")
    }
    builder = Mock(side_effect=_build_week)
    getter = Mock(return_value=builder)
    with monkeypatch.context() as patch:
        patch.setenv("API_KEY", "test_key")
        patch.setenv("API_KEY_REQUIRED", "true")
        patch.setenv("VIP_MODULE_ENABLED", "true")
        patch_endpoint_global(
            monkeypatch=patch, endpoint=endpoint, name="get_weekly_menu_builder", value=getter
        )
        yield _MenuCalls(getter, builder)
    assert endpoint.__globals__["get_weekly_menu_builder"] is original_getter
    assert {key: os.getenv(key) for key in previous} == previous


def _assert_week(
    response: Response,
    calls: _MenuCalls,
    *,
    height_cm: float,
    weight_kg: float,
    expected_calls: int = 1,
) -> None:
    from core.targets import UserProfile

    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("application/json")
    assert calls.getter.call_count == expected_calls
    assert calls.builder.call_count == expected_calls
    (profile,) = calls.builder.call_args.args
    assert isinstance(profile, UserProfile)
    assert profile.sex == "male"
    assert profile.age == 30
    assert profile.height_cm == height_cm
    assert profile.weight_kg == weight_kg
    assert profile.activity == "moderate"
    assert profile.goal == "maintain"
    assert profile.diet_flags == set()
    assert profile.medical_conditions == set()

    # Daily costs average 11 even though the separate weekly total divided by seven is 12.
    assert response.json() == {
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


class TestPremiumWeekCombined:
    """Combined tests for premium week functionality."""

    def test_weekly_premium_es_smoke_open_or_protected(
        self, client: TestClient, menu_calls: _MenuCalls
    ) -> None:
        """Smoke test for premium week endpoint in Spanish."""
        payload = {
            "sex": "male",
            "age": 30,
            "height_cm": 175,
            "weight_kg": 70,
            "activity": "moderate",
            "goal": "maintain",
            "diet_flags": [],
            "lang": "es",
        }
        headers = {"X-API-Key": "test_key"}
        response = client.post(_PATH, json=payload, headers=headers)
        _assert_week(response, menu_calls, height_cm=175, weight_kg=70)

    def test_premium_week_endpoint_debug(self, client: TestClient, menu_calls: _MenuCalls) -> None:
        """Accept the English profile with floating-point height and weight."""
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

        response = client.post(
            _PATH,
            json=payload,
            headers={"X-API-Key": "test_key"},
        )
        _assert_week(response, menu_calls, height_cm=175, weight_kg=70)

    def test_premium_week_endpoint_multilingual(
        self, client: TestClient, menu_calls: _MenuCalls
    ) -> None:
        """Accept each language on the same client with one fresh menu per request."""
        test_data = {
            "sex": "male",
            "age": 30,
            "height_cm": 180,
            "weight_kg": 75,
            "activity": "moderate",
            "goal": "maintain",
            "diet_flags": [],
            "lang": "en",
        }
        # sourcery skip: no-loop-in-tests
        for count, lang in enumerate(["en", "ru", "es"], start=1):
            test_data["lang"] = lang
            response = client.post(
                _PATH,
                json=test_data,
                headers={"X-API-Key": "test_key"},
            )
            _assert_week(response, menu_calls, height_cm=180, weight_kg=75, expected_calls=count)

    def test_premium_week_endpoint_validation_errors(
        self, client: TestClient, menu_calls: _MenuCalls
    ) -> None:
        """Test premium week endpoint with validation errors."""
        # Test with missing required fields
        invalid_payload = {
            "sex": "male",
            "age": 30,
            # Missing height_cm and weight_kg
            "activity": "moderate",
            "goal": "maintain",
            "diet_flags": [],
            "lang": "en",
        }
        response = client.post(
            _PATH,
            json=invalid_payload,
            headers={"X-API-Key": "test_key"},
        )
        assert response.status_code == 422, response.text
        assert response.headers["content-type"].startswith("application/json")
        assert response.json() == {"detail": "Invalid weekly plan request payload"}
        menu_calls.getter.assert_not_called()
        menu_calls.builder.assert_not_called()

    def test_premium_week_endpoint_invalid_api_key(
        self, client: TestClient, menu_calls: _MenuCalls
    ) -> None:
        """Test premium week endpoint with invalid API key."""
        payload = {
            "sex": "male",
            "age": 30,
            "height_cm": 175,
            "weight_kg": 70,
            "activity": "moderate",
            "goal": "maintain",
            "diet_flags": [],
            "lang": "en",
        }
        response = client.post(
            _PATH,
            json=payload,
            headers={"X-API-Key": "invalid_key"},
        )
        assert response.status_code == 403, response.text
        assert response.headers["content-type"].startswith("application/json")
        assert response.json() == {"detail": "Invalid API Key"}
        menu_calls.getter.assert_not_called()
        menu_calls.builder.assert_not_called()
