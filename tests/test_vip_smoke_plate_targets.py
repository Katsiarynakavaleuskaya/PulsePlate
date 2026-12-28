import pytest
from fastapi.testclient import TestClient


def test_vip_plate_and_targets_smoke(
    client: TestClient,
    vip_headers: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("FEATURE_PREMIUM_NUTRITION", "true")
    monkeypatch.setenv("API_KEY", "test-key")
    monkeypatch.setenv("APP_ENV", "test")

    plate_payload = {
        "sex": "male",
        "age": 30,
        "height_cm": 180.0,
        "weight_kg": 80.0,
        "activity": "moderate",
        "goal": "maintain",
    }
    r1 = client.post("/api/v1/pro/nutrition/plate", json=plate_payload, headers=vip_headers)
    assert r1.status_code == 200

    targets_payload = {
        "sex": "male",
        "age": 30,
        "height_cm": 180.0,
        "weight_kg": 80.0,
        "activity": "moderate",
        "goal": "maintain",
        "life_stage": "adult",
    }
    r2 = client.post("/api/v1/pro/nutrition/targets", json=targets_payload, headers=vip_headers)
    assert r2.status_code == 200

    # Admin status path to execute scheduler branch
    r3 = client.get("/api/v1/admin/status", headers={"X-API-Key": "test-key"})
    assert r3.status_code in (200, 503)
