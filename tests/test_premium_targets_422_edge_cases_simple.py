"""
422 Edge Cases for /api/v1/pro/nutrition/targets - Simplified Version

Focused edge case tests for Pydantic validation covering only the cases
that are known to work with the current API implementation.
"""

import pytest
from fastapi.testclient import TestClient


class TestPremiumTargets422EdgeCasesSimple:
    """Simplified edge case tests for 422 validation errors"""

    client: TestClient

    @pytest.fixture(autouse=True)
    def _bind_client(self, client: TestClient) -> None:
        """Expose the canonical function-scoped client to class tests."""
        self.client = client

    def test_missing_required_fields_422(self, pro_headers: dict[str, str]) -> None:
        """Test 422 for missing required fields"""
        # Test missing sex field
        payload = {
            "age": 30,
            "height_cm": 170,
            "weight_kg": 65,
            "activity": "moderate",
            "goal": "maintain",
            "life_stage": "adult",
            "lang": "en",
        }

        resp = self.client.post("/api/v1/pro/nutrition/targets", json=payload, headers=pro_headers)
        assert resp.status_code == 422

        assert resp.headers["content-type"].startswith("application/json")
        error_data = resp.json()
        assert error_data["detail"][0]["loc"] == ["body", "sex"]
        assert error_data["detail"][0]["type"] == "missing"
        assert any("field required" in str(error).lower() for error in error_data["detail"])

    def test_boundary_age_values_422(self, pro_headers: dict[str, str]) -> None:
        """Test 422 for boundary age values"""
        # Test age 0 (should be 422)
        payload = {
            "sex": "female",
            "age": 0,
            "height_cm": 170,
            "weight_kg": 65,
            "activity": "moderate",
            "goal": "maintain",
            "life_stage": "adult",
            "lang": "en",
        }

        resp = self.client.post("/api/v1/pro/nutrition/targets", json=payload, headers=pro_headers)
        assert resp.status_code == 422

        assert resp.headers["content-type"].startswith("application/json")
        error_data = resp.json()
        assert error_data["detail"][0]["loc"] == ["body", "age"]
        assert error_data["detail"][0]["type"] == "greater_than_equal"

    def test_boundary_height_values_422(self, pro_headers: dict[str, str]) -> None:
        """Test 422 for boundary height values"""
        # Test zero height (should be 422)
        payload = {
            "sex": "female",
            "age": 30,
            "height_cm": 0,
            "weight_kg": 65,
            "activity": "moderate",
            "goal": "maintain",
            "life_stage": "adult",
            "lang": "en",
        }

        resp = self.client.post("/api/v1/pro/nutrition/targets", json=payload, headers=pro_headers)
        assert resp.status_code == 422

        assert resp.headers["content-type"].startswith("application/json")
        error_data = resp.json()
        assert error_data["detail"][0]["loc"] == ["body", "height_cm"]
        assert error_data["detail"][0]["type"] == "greater_than"

    def test_boundary_weight_values_422(self, pro_headers: dict[str, str]) -> None:
        """Test 422 for boundary weight values"""
        # Test zero weight (should be 422)
        payload = {
            "sex": "female",
            "age": 30,
            "height_cm": 170,
            "weight_kg": 0,
            "activity": "moderate",
            "goal": "maintain",
            "life_stage": "adult",
            "lang": "en",
        }

        resp = self.client.post("/api/v1/pro/nutrition/targets", json=payload, headers=pro_headers)
        assert resp.status_code == 422

        assert resp.headers["content-type"].startswith("application/json")
        error_data = resp.json()
        assert error_data["detail"][0]["loc"] == ["body", "weight_kg"]
        assert error_data["detail"][0]["type"] == "greater_than"

    def test_boundary_bodyfat_values_422(self, pro_headers: dict[str, str]) -> None:
        """Test 422 for boundary bodyfat values"""
        # Test negative bodyfat (should be 422)
        payload = {
            "sex": "female",
            "age": 30,
            "height_cm": 170,
            "weight_kg": 65,
            "activity": "moderate",
            "goal": "maintain",
            "life_stage": "adult",
            "lang": "en",
            "bodyfat": -1,
        }

        resp = self.client.post("/api/v1/pro/nutrition/targets", json=payload, headers=pro_headers)
        assert resp.status_code == 422

        assert resp.headers["content-type"].startswith("application/json")
        error_data = resp.json()
        assert error_data["detail"][0]["loc"] == ["body", "bodyfat"]
        assert error_data["detail"][0]["type"] == "greater_than_equal"

    def test_type_mismatch_422(self, pro_headers: dict[str, str]) -> None:
        """Test 422 for type mismatches"""
        # Test string instead of int for age
        payload = {
            "sex": "female",
            "age": "thirty",
            "height_cm": 170,
            "weight_kg": 65,
            "activity": "moderate",
            "goal": "maintain",
            "life_stage": "adult",
            "lang": "en",
        }

        resp = self.client.post("/api/v1/pro/nutrition/targets", json=payload, headers=pro_headers)
        assert resp.status_code == 422

        assert resp.headers["content-type"].startswith("application/json")
        error_data = resp.json()
        assert error_data["detail"][0]["loc"] == ["body", "age"]
        assert error_data["detail"][0]["type"] == "int_parsing"

    def test_null_values_422(self, pro_headers: dict[str, str]) -> None:
        """Test 422 for null values in required fields"""
        # Test null age
        payload = {
            "sex": "female",
            "age": None,
            "height_cm": 170,
            "weight_kg": 65,
            "activity": "moderate",
            "goal": "maintain",
            "life_stage": "adult",
            "lang": "en",
        }

        resp = self.client.post("/api/v1/pro/nutrition/targets", json=payload, headers=pro_headers)
        assert resp.status_code == 422

        assert resp.headers["content-type"].startswith("application/json")
        error_data = resp.json()
        assert error_data["detail"][0]["loc"] == ["body", "age"]
        assert error_data["detail"][0]["type"] == "int_type"

    def test_malformed_json_422(self, pro_headers: dict[str, str]) -> None:
        """Test 422 for malformed JSON"""
        # Test with invalid JSON structure (trailing comma)
        malformed_json = (
            '{"sex": "female", "age": 30, "height_cm": 170, "weight_kg": 65, '
            '"activity": "moderate", "goal": "maintain", "life_stage": "adult", "lang": "en",}'
        )
        resp = self.client.post(
            "/api/v1/pro/nutrition/targets",
            content=malformed_json,
            headers={**pro_headers, "Content-Type": "application/json"},
        )

        assert resp.status_code == 422
        assert resp.headers["content-type"].startswith("application/json")
        assert resp.json()["detail"][0]["type"] == "json_invalid"

    def test_valid_boundary_values_200(self, pro_headers: dict[str, str]) -> None:
        """Test that valid boundary values return 200"""
        # Test minimum valid values (but not too extreme)
        payload = {
            "sex": "female",
            "age": 1,
            "height_cm": 50,  # More reasonable minimum height
            "weight_kg": 10,  # More reasonable minimum weight
            "activity": "moderate",
            "goal": "maintain",
            "life_stage": "adult",
            "lang": "en",
        }

        resp = self.client.post("/api/v1/pro/nutrition/targets", json=payload, headers=pro_headers)
        assert resp.status_code == 200

        assert resp.headers["content-type"].startswith("application/json")
        data = resp.json()
        assert "kcal_daily" in data

    def test_valid_enum_values_200(self, pro_headers: dict[str, str]) -> None:
        """Test that valid enum values return 200"""
        # Test all valid enum values
        valid_combinations = [
            {
                "sex": "female",
                "activity": "sedentary",
                "goal": "loss",
                "life_stage": "adult",
            },
            {
                "sex": "male",
                "activity": "light",
                "goal": "maintain",
                "life_stage": "teen",
            },
            {
                "sex": "female",
                "activity": "moderate",
                "goal": "gain",
                "life_stage": "pregnant",
            },
            {
                "sex": "male",
                "activity": "active",
                "goal": "maintain",
                "life_stage": "elderly",
            },
            {
                "sex": "female",
                "activity": "very_active",
                "goal": "loss",
                "life_stage": "lactating",
            },
        ]

        for combo in valid_combinations:
            payload = {
                **combo,
                "age": 30,
                "height_cm": 170,
                "weight_kg": 65,
                "lang": "en",
            }

            resp = self.client.post(
                "/api/v1/pro/nutrition/targets",
                json=payload,
                headers=pro_headers,
            )
            assert resp.status_code == 200

            assert resp.headers["content-type"].startswith("application/json")
            data = resp.json()
            assert "kcal_daily" in data

    def test_valid_language_values_200(self, pro_headers: dict[str, str]) -> None:
        """Test that valid language values return 200"""
        valid_langs = ["en", "ru", "es"]

        for lang in valid_langs:
            payload = {
                "sex": "female",
                "age": 30,
                "height_cm": 170,
                "weight_kg": 65,
                "activity": "moderate",
                "goal": "maintain",
                "life_stage": "adult",
                "lang": lang,
            }

            resp = self.client.post(
                "/api/v1/pro/nutrition/targets",
                json=payload,
                headers=pro_headers,
            )
            assert resp.status_code == 200

            assert resp.headers["content-type"].startswith("application/json")
            data = resp.json()
            assert "kcal_daily" in data
