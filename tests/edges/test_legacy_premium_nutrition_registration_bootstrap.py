"""Retired nutrition route inventory and canonical PRO delegation contracts."""

from __future__ import annotations

import asyncio
from collections import Counter

import pytest
from fastapi.testclient import TestClient

import app.main as app_main
from app.routers import pro_nutrition_contracts
from app.effective_routes import (
    is_api_route_candidate,
    iter_effective_route_candidates,
    route_methods,
    route_path,
)
from app.schemas.bmr import BMRRequest, BMRResponse
from app.schemas.premium_contracts import (
    NutrientGapsRequest,
    NutrientGapsResponse,
    PlateRequest,
    PlateResponse,
    WHOTargetsRequest,
    WHOTargetsResponse,
)
from tests.helpers.module_resolve import resolve_module


def test_bootstrap_exposes_only_canonical_nutrition_posts() -> None:
    routes = Counter(
        (method, route_path(route))
        for route in iter_effective_route_candidates(app_main.app.routes)
        if is_api_route_candidate(route)
        for method in route_methods(route)
    )
    for endpoint in ("bmr", "targets", "plate", "gaps"):
        assert routes["POST", f"/api/v1/pro/nutrition/{endpoint}"] == 1
        assert routes["POST", f"/api/v1/premium/{endpoint}"] == 0
    assert routes["POST", "/premium_bmr"] == 0
    assert routes["POST", "/premium_targets"] == 0
    assert routes["POST", "/api/v1/premium/plan/week"] == 1


def _who_targets_response() -> WHOTargetsResponse:
    return resolve_module("app.schemas.premium_contracts").WHOTargetsResponse(
        kcal_daily=1900,
        macros={"protein_g": 95, "fat_g": 63, "carbs_g": 238, "fiber_g": 28},
        water_ml=2200,
        priority_micros={"iron_mg": 18.0},
        activity_weekly={"minutes": 150},
        calculation_date="2026-07-06",
        warnings=[],
        ui_labels=resolve_module("app.schemas.premium_contracts").build_who_targets_ui_labels("en"),
    )


def test_pro_nutrition_plate_wrapper_delegates_to_canonical_service(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    req = resolve_module("app.schemas.premium_contracts").PlateRequest(
        sex="female",
        age=34,
        height_cm=168,
        weight_kg=62,
        activity="light",
        goal="maintain",
    )
    expected = resolve_module("app.schemas.premium_contracts").PlateResponse(
        kcal=1900,
        macros={"protein_g": 95, "fat_g": 63, "carbs_g": 238},
        portions={"vegetables": 0.5, "protein": 0.25, "grains": 0.25},
        layout=[],
        meals=[],
    )
    captured: dict[str, object] = {}

    async def _fake_service(
        received: PlateRequest,
    ) -> PlateResponse:
        captured["request"] = received
        return expected

    monkeypatch.setattr(
        pro_nutrition_contracts,
        "generate_plate_response",
        _fake_service,
    )

    response = asyncio.run(pro_nutrition_contracts.pro_nutrition_plate(req))

    assert response is expected
    assert captured["request"] is req


@pytest.mark.parametrize("field_name", ["height_cm", "weight_kg"])
def test_pro_plate_rejects_raw_non_finite_measurement_with_exact_422(
    client: TestClient,
    field_name: str,
    pro_headers: dict[str, str],
) -> None:
    height_cm = "1e309" if field_name == "height_cm" else "168"
    weight_kg = "1e309" if field_name == "weight_kg" else "62"
    raw_payload = (
        '{"sex":"female","age":34,'
        f'"height_cm":{height_cm},"weight_kg":{weight_kg},'
        '"activity":"light","goal":"maintain"}'
    )

    response = client.post(
        "/api/v1/pro/nutrition/plate",
        content=raw_payload,
        headers={
            **pro_headers,
            "Content-Type": "application/json",
        },
    )

    assert response.status_code == 422
    assert response.headers.get("content-type", "").startswith("application/json")
    detail = response.json()["detail"]
    assert len(detail) == 1
    assert detail[0]["loc"] == ["body", field_name]
    assert detail[0]["type"] == "float_parsing"


def test_pro_nutrition_bmr_wrapper_delegates_to_canonical_service(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    req = resolve_module("app.schemas.bmr").BMRRequest(
        weight_kg=70,
        height_cm=175,
        age=35,
        sex="male",
        activity="moderate",
    )
    expected = resolve_module("app.schemas.bmr").BMRResponse(
        bmr={"mifflin": 1650.0},
        tdee={"mifflin": 2557.5},
        activity_level="moderate",
        recommended_intake={
            "maintenance": 2557.5,
            "weight_loss": 2046.0,
            "weight_gain": 3069.0,
        },
        formulas_used=["mifflin"],
        notes=[],
    )
    captured: dict[str, object] = {}

    async def _fake_canonical_service(
        received: BMRRequest,
    ) -> BMRResponse:
        captured["request"] = received
        return expected

    monkeypatch.setattr(
        pro_nutrition_contracts,
        "calculate_bmr_response",
        _fake_canonical_service,
    )

    response = asyncio.run(pro_nutrition_contracts.pro_nutrition_bmr(req))

    assert response is expected
    assert captured["request"] is req


def test_pro_nutrition_targets_wrapper_delegates_to_canonical_service(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    payload = {
        "sex": "female",
        "age": 34,
        "height_cm": 168,
        "weight_kg": 62,
        "activity": "light",
    }
    expected = _who_targets_response()
    captured: dict[str, object] = {}

    def _fake_service(
        received: WHOTargetsRequest,
    ) -> WHOTargetsResponse:
        captured["request"] = received
        return expected

    monkeypatch.setattr(
        pro_nutrition_contracts,
        "generate_who_targets_response",
        _fake_service,
    )

    request = WHOTargetsRequest.model_validate(payload)
    response = asyncio.run(pro_nutrition_contracts.pro_nutrition_targets(request))

    assert response is expected
    assert captured["request"] is request


def test_pro_nutrition_gaps_wrapper_delegates_to_canonical_service(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    req = resolve_module("app.schemas.premium_contracts").NutrientGapsRequest(
        consumed_nutrients={"iron_mg": 10.0},
        user_profile=resolve_module("app.schemas.premium_contracts").WHOTargetsRequest(
            sex="female",
            age=34,
            height_cm=168,
            weight_kg=62,
            activity="light",
        ),
    )
    expected = resolve_module("app.schemas.premium_contracts").NutrientGapsResponse(
        gaps={"iron_mg": {"status": "low", "delta": -8.0}},
        food_recommendations=["lentils"],
        adherence_score=0.85,
    )
    captured: dict[str, object] = {}

    def _fake_service(
        received: NutrientGapsRequest,
    ) -> NutrientGapsResponse:
        captured["request"] = received
        return expected

    monkeypatch.setattr(
        pro_nutrition_contracts,
        "analyze_nutrient_gaps_response",
        _fake_service,
    )

    response = asyncio.run(pro_nutrition_contracts.pro_nutrition_gaps(req))

    assert response is expected
    assert captured["request"] is req
