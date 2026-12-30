"""PRO nutrition, retired routes and retained weekly compatibility contracts."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.middleware.api_tiers import TEST_KEY_PRO
from app.routers import pro_nutrition_contracts
from app.security.web_session import WEB_SESSION_COOKIE_NAME


def _pro_headers() -> dict[str, str]:
    return {"X-API-Key": TEST_KEY_PRO}


@pytest.mark.parametrize(
    ("endpoint", "response_field"),
    [("bmr", "bmr"), ("targets", "kcal_daily"), ("plate", "kcal"), ("gaps", "gaps")],
)
def test_pro_nutrition_configured_header_and_web_session(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    endpoint: str,
    response_field: str,
) -> None:
    """Web exchanges a configured PRO key once, then sends only its session cookie."""
    configured = "configured-nutrition-pro"
    monkeypatch.setenv("APP_ENV", "local")
    monkeypatch.delenv("ENVIRONMENT", raising=False)
    monkeypatch.setenv("ALLOW_DEV_API_KEY", "false")
    monkeypatch.setenv("ALLOW_ANONYMOUS_API_KEYS", "false")
    monkeypatch.setenv("SUBSCRIPTION_DB_ENABLED", "false")
    monkeypatch.setenv("API_KEY", "test_key")
    monkeypatch.setenv("PRO_API_KEYS", configured)
    monkeypatch.delenv("VIP_API_KEYS", raising=False)
    monkeypatch.setenv("SERVER_SALT", "StrongServerSaltForTests123456789!")
    monkeypatch.setenv("WEB_SESSION_TTL_SECONDS", "3600")
    monkeypatch.setenv("FEATURE_PREMIUM_NUTRITION", "true")
    path = f"/api/v1/pro/nutrition/{endpoint}"
    profile: dict[str, object] = {
        "sex": "female",
        "age": 25,
        "height_cm": 165.0,
        "weight_kg": 60.0,
        "activity": "light",
        "lang": "en",
    }
    if endpoint != "bmr":
        profile.update(goal="maintain", life_stage="adult")
    payload = (
        {
            "user_profile": profile,
            "consumed_nutrients": {"protein_g": 10.0, "iron_mg": 1.0, "calcium_mg": 100.0},
        }
        if endpoint == "gaps"
        else profile
    )
    missing = client.post(path, json={})
    assert missing.status_code == 401
    assert missing.headers["www-authenticate"] == "ApiKey"
    assert missing.headers["content-type"].startswith("application/json")
    assert missing.json() == {"detail": "API key required for PRO tier access"}

    legacy = client.post(path, json=payload, headers={"X-API-Key": "test_key"})
    assert legacy.status_code == 403
    assert legacy.headers["content-type"].startswith("application/json")
    assert legacy.json() == {"detail": "API key does not have PRO tier access"}

    headers = {"X-API-Key": configured}
    direct = client.post(path, json=payload, headers=headers)
    assert direct.status_code == 200
    assert direct.headers["content-type"].startswith("application/json")
    assert direct.json()[response_field]

    exchange = client.post("/api/v1/pro/session/exchange", headers=headers)
    assert exchange.status_code == 200
    assert exchange.headers["content-type"].startswith("application/json")
    assert exchange.json()["auth_source"] == "header"
    assert WEB_SESSION_COOKIE_NAME in client.cookies
    session = client.get("/api/v1/pro/session")
    assert session.status_code == 200
    assert session.headers["content-type"].startswith("application/json")
    assert session.json()["auth_source"] == "cookie"
    assert session.json()["tier"] == "PRO"

    browser = client.post(path, json=payload)
    assert "X-API-Key" not in browser.request.headers
    assert "cookie" in browser.request.headers
    assert browser.status_code == 200
    assert browser.headers["content-type"].startswith("application/json")
    assert browser.json() == direct.json()

    invalid = client.post(path, json={})
    assert invalid.status_code == 422
    assert invalid.headers["content-type"].startswith("application/json")
    assert invalid.json()["detail"]
    rejected = client.post(path, json={}, headers={"X-API-Key": "wrong-key"})
    assert rejected.status_code == 403
    assert rejected.headers["content-type"].startswith("application/json")
    assert rejected.json() == legacy.json()


@pytest.mark.parametrize(
    ("path", "endpoint"),
    [
        ("/api/v1/premium/bmr", "bmr"),
        ("/api/v1/premium/targets", "targets"),
        ("/api/v1/premium/plate", "plate"),
        ("/api/v1/premium/gaps", "gaps"),
        ("/premium_bmr", "bmr"),
        ("/premium_targets", "targets"),
    ],
)
def test_retired_nutrition_post_is_ordinary_404(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    pro_headers: dict[str, str],
    vip_headers: dict[str, str],
    path: str,
    endpoint: str,
) -> None:
    monkeypatch.setenv("APP_ENV", "local")
    monkeypatch.delenv("ENVIRONMENT", raising=False)
    monkeypatch.setenv("API_KEY", "test_key")
    monkeypatch.setenv("SUBSCRIPTION_DB_ENABLED", "false")
    monkeypatch.setenv("SERVER_SALT", "StrongServerSaltForTests123456789!")
    monkeypatch.setenv("WEB_SESSION_TTL_SECONDS", "3600")
    monkeypatch.setenv("FEATURE_PREMIUM_NUTRITION", "true")
    calls: list[object] = []

    def unexpected(request: object, **kwargs: object) -> None:
        calls.append(request)
        raise AssertionError("Retired paths cannot enter nutrition services")

    for name in (
        "generate_who_targets_response",
        "calculate_bmr_response",
        "generate_plate_response",
        "analyze_nutrient_gaps_response",
    ):
        monkeypatch.setattr(pro_nutrition_contracts, name, unexpected)

    profile: dict[str, object] = {
        "sex": "female",
        "age": 25,
        "height_cm": 165.0,
        "weight_kg": 60.0,
        "activity": "light",
    }
    if endpoint != "bmr":
        profile["goal"] = "maintain"
    payload = (
        {"user_profile": profile, "consumed_nutrients": {"iron_mg": 1.0}}
        if endpoint == "gaps"
        else profile
    )

    def assert_missing(headers: dict[str, str]) -> None:
        response = client.post(path, headers=headers, json=payload, follow_redirects=False)
        assert response.status_code == 404
        assert "location" not in response.headers
        assert "www-authenticate" not in response.headers
        assert response.headers["content-type"].startswith("application/json")
        assert response.json() == {"detail": "Not Found"}
        assert calls == []

    for headers in (
        {},
        {"X-API-Key": "test_key"},
        {"X-API-Key": "wrong"},
        pro_headers,
        vip_headers,
    ):
        assert_missing(headers)
    for paid in (pro_headers, vip_headers):
        exchange = client.post("/api/v1/pro/session/exchange", headers=paid)
        assert exchange.status_code == 200
        assert WEB_SESSION_COOKIE_NAME in client.cookies
        assert_missing({})
        assert_missing({"X-API-Key": "wrong"})
        client.cookies.clear()
    monkeypatch.setenv("FEATURE_PREMIUM_NUTRITION", "false")
    assert_missing({})
    assert_missing(pro_headers)


def test_pro_targets_next_best_action(client: TestClient, pro_headers: dict[str, str]) -> None:
    payload = {
        "sex": "female",
        "age": 25,
        "height_cm": 165.0,
        "weight_kg": 60.0,
        "activity": "light",
        "goal": "maintain",
        "life_stage": "adult",
        "lang": "en",
    }
    response = client.post("/api/v1/pro/nutrition/targets", json=payload, headers=pro_headers)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/json")
    action = response.json()["next_best_action"]
    assert action["type"] == "open_daily_plate"
    assert action["recommended_surface"] == "pro_daily_plate"
    assert action["trigger_reason"] == "targets_ready"
    assert action["why_now"] == "targets_ready_apply_meal_by_meal"


def test_premium_weekly_matches_pro_weekly(client: TestClient) -> None:
    payload = {
        "targets": {
            "kcal": 2000,
            "macros": {
                "protein_g": 110.0,
                "fat_g": 70.0,
                "carbs_g": 220.0,
                "fiber_g": 30.0,
            },
            "micro": {"vitamin_c_mg": 90.0, "iron_mg": 14.0},
            "water_ml": 0,
            "activity_week": {
                "moderate_aerobic_min": 150,
                "vigorous_aerobic_min": 75,
                "strength_sessions": 2,
                "steps_daily": 8000,
            },
        },
        "diet_flags": [],
        "lang": "en",
    }

    r_premium = client.post(
        "/api/v1/premium/plan/week-flexible",
        json=payload,
        headers=_pro_headers(),
    )
    assert r_premium.status_code == 200, r_premium.text

    r_pro = client.post("/api/v1/pro/meal/weekly", json=payload, headers=_pro_headers())
    assert r_pro.status_code == 200, r_pro.text

    assert r_premium.headers.get("content-type", "").startswith("application/json")
    assert r_pro.headers.get("content-type", "").startswith("application/json")
    premium_payload = r_premium.json()
    pro_payload = r_pro.json()
    assert premium_payload["next_best_action"]["type"] == "upgrade_for_export"
    assert premium_payload["next_best_action"]["recommended_surface"] == "vip_export"
    assert premium_payload["next_best_action"]["trigger_reason"] == "weekly_plan_ready"
    assert premium_payload["next_best_action"]["why_now"] == "weekly_plan_ready_export_and_share"
    assert premium_payload["next_best_action"] == pro_payload["next_best_action"]


def test_premium_weekly_profile_derived_matches_pro_weekly(client: TestClient) -> None:
    payload = {
        "sex": "female",
        "age": 34,
        "height_cm": 168,
        "weight_kg": 64,
        "activity": "active",
        "goal": "maintain",
        "diet_flags": [],
        "lang": "en",
    }

    r_premium = client.post(
        "/api/v1/premium/plan/week-flexible",
        json=payload,
        headers=_pro_headers(),
    )
    assert r_premium.status_code == 200, r_premium.text

    r_pro = client.post("/api/v1/pro/meal/weekly", json=payload, headers=_pro_headers())
    assert r_pro.status_code == 200, r_pro.text

    assert r_premium.headers.get("content-type", "").startswith("application/json")
    assert r_pro.headers.get("content-type", "").startswith("application/json")
    premium_payload = r_premium.json()
    pro_payload = r_pro.json()
    assert premium_payload["next_best_action"]["type"] == "upgrade_for_export"
    assert premium_payload["next_best_action"]["recommended_surface"] == "vip_export"
    assert premium_payload["next_best_action"]["trigger_reason"] == "weekly_plan_ready"
    assert premium_payload["next_best_action"]["why_now"] == "weekly_plan_ready_export_and_share"
    assert premium_payload["next_best_action"] == pro_payload["next_best_action"]


@pytest.mark.parametrize(
    ("field", "value", "error_type"),
    [
        ("age", 0, "greater_than_equal"),
        ("goal", "invalid_goal", "literal_error"),
        ("unexpected_field", "value", "extra_forbidden"),
    ],
)
def test_pro_targets_validation_envelope(
    client: TestClient,
    pro_headers: dict[str, str],
    field: str,
    value: object,
    error_type: str,
) -> None:
    payload: dict[str, object] = {
        "age": 25,
        "sex": "female",
        "height_cm": 165.0,
        "weight_kg": 60.0,
        "activity": "light",
        "goal": "maintain",
        "life_stage": "adult",
        "lang": "en",
    }
    payload[field] = value
    response = client.post("/api/v1/pro/nutrition/targets", json=payload, headers=pro_headers)
    assert response.status_code == 422
    assert response.headers["content-type"].startswith("application/json")
    errors = response.json()["detail"]
    assert len(errors) == 1
    assert errors[0]["loc"] == ["body", field]
    assert errors[0]["type"] == error_type


@pytest.mark.parametrize(
    "endpoint_path",
    [
        "/api/v1/premium/bmr",
        "/api/v1/premium/gaps",
        "/api/v1/premium/targets",
        "/api/v1/premium/plate",
        "/api/v1/premium/plan/week",
        "/api/v1/premium/plan/week-flexible",
    ],
)
def test_premium_endpoints_hidden_from_openapi(client: TestClient, endpoint_path: str) -> None:
    """Assert deprecated premium aliases are hidden from canonical OpenAPI schema."""
    r = client.get("/openapi.json")
    assert r.status_code == 200
    assert r.headers.get("content-type", "").startswith("application/json")
    spec = r.json()
    assert endpoint_path not in spec["paths"], f"{endpoint_path} must be hidden from OpenAPI"


def test_openapi_prunes_premium_week_components_after_path_filtering(client: TestClient) -> None:
    """Assert hidden premium-week contracts do not leak orphaned schema components."""
    response = client.get("/openapi.json")
    assert response.status_code == 200, response.text
    assert response.headers.get("content-type", "").startswith("application/json")

    spec = response.json()
    components = spec.get("components") or {}
    schemas = components.get("schemas") or {}

    assert "/api/v1/pro/meal/weekly" in spec.get("paths", {})
    assert "/api/v1/premium/plan/week-flexible" not in spec.get("paths", {})
    assert "PremiumWeekPlanRequest" not in schemas
    assert "PremiumWeekPlanResponse" not in schemas

    weekly_response = schemas.get("WeeklyMealPlanResponse") or {}
    daily_menus = (weekly_response.get("properties") or {}).get("daily_menus") or {}
    daily_menu_items = daily_menus.get("items") or {}
    assert daily_menu_items.get("$ref") == "#/components/schemas/WeeklyMealPlanDayMenu"
