"""Fast-lane coverage for USDA/FDC parser compatibility branches."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterator
from contextlib import contextmanager
import json
import logging
from pathlib import Path
from unittest.mock import patch

import httpx
import pytest

import core.food_apis.usda_client as usda_client
from core.food_apis.unified_db import UnifiedFoodItem
from core.food_apis.usda_client import USDAClient
from core.food_sources.usda import USDAAdapter


def _close_client(client: USDAClient) -> None:
    asyncio.run(client.close())


def test_usda_client_normalizes_current_fdc_payload_variants() -> None:
    client = USDAClient()
    try:
        food_item = client._parse_food_item(
            {
                "fdcId": 2650000,
                "description": "Example branded cereal",
                "dataType": "Branded",
                "publishedDate": "2026-04-01",
                "brandedFoodCategory": "Breakfast Cereals",
                "brandOwner": "Example Foods LLC",
                "brandName": "EXAMPLE",
                "gtinUPC": "00011122233344",
                "foodNutrients": [
                    {"nutrient": {"id": "1003"}, "amount": "8.0"},
                    {"nutrientId": 1004, "value": 2.5},
                    {"nutrientId": "1005", "value": "0"},
                    {"nutrientId": "1008", "value": "160"},
                    {"nutrientId": "999999", "value": "ignored"},
                    {"nutrientId": "not-an-id", "value": "5.0"},
                ],
            }
        )

        assert food_item is not None
        assert food_item.fdc_id == 2650000
        assert food_item.description == "Example branded cereal"
        assert food_item.data_type == "Branded"
        assert food_item.publication_date == "2026-04-01"
        assert food_item.food_category == "Breakfast Cereals"
        assert food_item.brand_owner == "Example Foods LLC"
        assert food_item.brand_name == "EXAMPLE"
        assert food_item.gtin_upc == "00011122233344"
        assert food_item.nutrients_per_100g == {
            "protein_g": 8.0,
            "fat_g": 2.5,
            "carbs_g": 0.0,
            "kcal": 160.0,
        }
    finally:
        _close_client(client)


def test_usda_client_rejects_malformed_or_sparse_fdc_payloads() -> None:
    client = USDAClient()
    try:
        assert client._parse_food_item(None) is None
        assert client._parse_food_item("not-a-mapping") is None
        assert client._parse_food_item({"fdcId": True}) is None
        assert client._parse_food_item({"fdcId": "not-an-int"}) is None

        malformed_amount = {
            "fdcId": "2650001",
            "description": 123,
            "dataType": None,
            "foodCategory": {"description": "Foundation Foods"},
            "foodNutrients": [
                {"nutrientId": "1003", "value": "8.0"},
                {"nutrientId": "1004", "value": "bad-value"},
                {"nutrientId": "1005", "value": "0"},
                {"nutrientId": "1008", "value": "160"},
            ],
        }
        assert client._parse_food_item(malformed_amount) is None

        sparse_amount = {
            "fdcId": "2650002",
            "foodCategory": "Foundation Foods",
            "foodNutrients": [
                {"nutrientId": "1003"},
                {"nutrient": {"id": True}, "amount": "9"},
                {"nutrient": "bad-shape", "amount": "10"},
            ],
        }
        assert client._parse_food_item(sparse_amount) is None
    finally:
        _close_client(client)


# NUTR-01 independent reference, USDA Foundation Foods 2026-10-29, nutrient.csv
# SHA-256 226ba937d1a73e8c87bd7fdcdd577524699bef4025c9232ee474b7d3083498ff.
# Each input tuple is (nutrient ID, nutrient number, unit, quantity per 100 g).
_REFERENCE = (
    (1003, 203, "G", 20),
    (1004, 204, "g", 5),
    (1005, 205, "g", "0"),
    (1008, 208, "KCAL", 125),
    (1175, 415, "MG", 0.4),
    (1177, 417, "µg", 80),
    (1103, 317, "mcg", 30),
    (1114, 328, "UG", 10),
)
_EXPECTED = {
    "protein_g": 20.0,
    "fat_g": 5.0,
    "carbs_g": 0.0,
    "kcal": 125.0,
    "b6_mg": 0.4,
    "folate_ug": 80.0,
    "selenium_ug": 30.0,
    "vitamin_d_iu": 400.0,
}


@contextmanager
def _offline_client(handler: Callable[[httpx.Request], httpx.Response]) -> Iterator[USDAClient]:
    transport = httpx.AsyncClient(transport=httpx.MockTransport(handler), trust_env=False)
    with patch.object(httpx, "AsyncClient", return_value=transport):
        client = USDAClient(api_key="synthetic-fdc-key")
    client.BASE_URL = "https://testserver/fdc/v1"
    with patch.object(usda_client, "_FDC_BASE_URL", client.BASE_URL):
        try:
            yield client
        finally:
            _close_client(client)


def _food(rows: list[dict[str, object]], fdc_id: int = 101) -> dict[str, object]:
    return {"fdcId": fdc_id, "description": "Example", "foodNutrients": rows}


def _macros() -> list[dict[str, object]]:
    return [{"nutrientId": i, "value": v} for i, _, _, v in _REFERENCE[:4]]


def test_usda_nutrient_parity_and_provenance_through_three_api_methods() -> None:
    """N01–04, N11–14, N16–17: one synthetic food, three independent wire formats."""
    calls: list[tuple[str, str]] = []

    def respond(request: httpx.Request) -> httpx.Response:
        assert request.headers["X-Api-Key"] == "synthetic-fdc-key"
        assert "api_key" not in request.url.params
        path = request.url.path
        calls.append((request.method, path))
        rows: list[dict[str, object]] = []
        for nutrient_id, number, unit, amount in _REFERENCE:
            if path.endswith("/search"):
                row: dict[str, object] = {
                    "nutrientId": nutrient_id,
                    "nutrientNumber": str(number),
                    "value": amount,
                    "unitName": unit,
                }
            elif path.endswith("/101"):
                row = {
                    "id": 1140,  # Food nutrient row ID, not the nested nutrient ID.
                    "nutrient": {"id": str(nutrient_id), "number": number, "unitName": unit},
                    "amount": amount,
                }
            else:
                row = {"number": number, "unitName": unit, "amount": amount}
            rows.append(row)
        food = {**_food(rows), "publicationDate": "2026-04-01"}
        if path.endswith("/search"):
            assert not request.url.query
            assert json.loads(request.content) == {
                "query": "test product",
                "pageSize": 200,
                "dataType": ["Foundation", "SR Legacy"],
                "sortBy": "dataType.keyword",
                "sortOrder": "asc",
            }
            return httpx.Response(200, json={"foods": [food]})
        return httpx.Response(200, json=[food] if request.method == "POST" else food)

    with _offline_client(respond) as client:
        search = asyncio.run(client.search_foods("test product", page_size=201))
        details = asyncio.run(client.get_food_details(101))
        batch = asyncio.run(client.get_multiple_foods([101]))

    assert calls == [
        ("POST", "/fdc/v1/foods/search"),
        ("GET", "/fdc/v1/food/101"),
        ("POST", "/fdc/v1/foods"),
    ]
    assert details is not None
    assert len(search) == len(batch) == 1
    for item in (search[0], details, batch[0]):
        assert item.nutrients_per_100g == _EXPECTED
        unified = UnifiedFoodItem.from_usda_item(item)
        assert unified.nutrients_per_100g == _EXPECTED
        assert unified.source_id == "101"
        assert unified.nutrition_provenance == dict.fromkeys(_EXPECTED, "usda")
        assert unified.nutrition_inputs[0]["record_id"] == "101"
        assert unified.nutrition_inputs[0]["version_ref"] == "2026-04-01"


def test_usda_batch_sends_unique_numbers_and_retains_valid_neighbors() -> None:
    bodies: list[dict[str, list[int] | str]] = []

    def respond(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        return httpx.Response(200, json=[_food([], 1), _food(_macros(), 3), _food(_macros(), 2)])

    with _offline_client(respond) as client:
        assert asyncio.run(client.get_multiple_foods([])) == []
        results = asyncio.run(client.get_multiple_foods(list(range(1, 22))))
    assert len(bodies) == 1
    body = bodies[0]
    assert body["fdcIds"] == list(range(1, 21))
    assert body["format"] == "abridged"
    numbers = body["nutrients"]
    assert isinstance(numbers, list)
    assert len(numbers) == len(set(numbers)) <= 25
    expected: tuple[int, ...] = (203, 204, 205, 208, 291, 301, 303, 304, 306, 309, 314)
    expected += (317, 320, 324, 328, 401, 404, 405, 406, 415, 417, 418)
    assert sorted(numbers) == list(expected)
    assert sorted(item.fdc_id for item in results) == [2, 3]


@pytest.mark.parametrize(
    ("rows", "expected"),
    [
        ([(1110, 400)], 400.0),
        ([(1114, 1.13)], 45.2),
        ([(1110, 45.2)], 45.2),
        ([(1114, 1.13), (1110, 45.2)], 45.2),
        ([(1114, "1.13000000000000001"), (1110, "45.2")], None),
        ([(1114, "0e-999999999"), (1110, "0e+999999999")], 0.0),
        ([(1114, 10), (1110, 400)], 400.0),
        ([(1114, 10), (1110, 390)], None),
        ([(1114, 10), (1110, 200)], None),
        ([(1114, 0)], 0.0),
        ([(1114, None)], None),
        ([(1110, 400), (1110, 300), (1110, 400)], None),
        ([(1114, 10), (1114, 10)], 400.0),
    ],
)
def test_usda_vitamin_d_order_independence(
    rows: list[tuple[int, float | str | None]], expected: float | None
) -> None:
    """N05–10, N18: no precision inferred from JSON or repeated observations."""
    nutrients: list[dict[str, object]] = [
        {"nutrientId": i, "value": v, "unitName": "IU" if i == 1110 else "ug"} for i, v in rows
    ]
    for order in (nutrients, nutrients[::-1]):
        food = _food([*_macros(), *order])
        with _offline_client(lambda _: httpx.Response(200, json=food)) as client:
            item = asyncio.run(client.get_food_details(101))
        assert item is not None
        expected_values = {k: _EXPECTED[k] for k in ("protein_g", "fat_g", "carbs_g", "kcal")}
        if expected is not None:
            expected_values["vitamin_d_iu"] = expected
        assert UnifiedFoodItem.from_usda_item(item).nutrients_per_100g == expected_values


def test_usda_cross_check_foundation_profiles_and_sr_legacy_fortification() -> None:
    """Independent excerpts from USDA Foundation 2026-10-29 and SR Legacy 2018-04."""

    def profile(fdc_id: int, date: str, values: dict[int, float]) -> dict[str, object]:
        rows: list[dict[str, object]] = [{"nutrientId": i, "value": v} for i, v in values.items()]
        return {**_food(rows, fdc_id), "publicationDate": date}

    milk = {1003: 3.3, 1004: 1.98, 1005: 4.8, 1008: 50.0}
    profiles = [
        profile(
            746778,
            "2019-12-16",
            {1175: 0.061, 1177: 2, 1103: 1.8, 1114: 1.13, 1110: 45.2},
        ),
        profile(747447, "2019-12-16", {1175: 0.191, 1177: 65, 1103: 1.6}),
        profile(171267, "2019-04-01", {**milk, 1106: 55, 1110: 49, 1114: 1.2}),
        profile(172205, "2019-04-01", {**milk, 1106: 28, 1110: 1, 1114: 0}),
    ]
    with _offline_client(lambda _: httpx.Response(200, json=profiles)) as client:
        items = asyncio.run(client.get_multiple_foods([746778, 747447, 171267, 172205]))
    nutrients = {item.fdc_id: item.nutrients_per_100g for item in items}
    assert nutrients[746778] == {
        "b6_mg": 0.061,
        "folate_ug": 2.0,
        "selenium_ug": 1.8,
        "vitamin_d_iu": 45.2,
    }
    assert nutrients[747447] == {"b6_mg": 0.191, "folate_ug": 65.0, "selenium_ug": 1.6}
    for fdc_id, vitamin_a in ((171267, 55), (172205, 28)):
        assert nutrients[fdc_id] == {
            "protein_g": 3.3,
            "fat_g": 1.98,
            "carbs_g": 4.8,
            "kcal": 50.0,
            "vitamin_a_ug": vitamin_a,
        }


def test_usda_csv_vitamin_d_regression(tmp_path: Path) -> None:
    """N15: the standalone CSV feed already reports the same reference result."""
    csv_path = tmp_path / "fdc.csv"
    csv_path.write_text("description,vitd_ug\nTest,10\n", encoding="utf-8")
    (record,) = USDAAdapter(str(csv_path)).normalize()
    assert record.VitD_IU == 400.0


@pytest.mark.parametrize("unit", ["ug", "UG", "μg", "µg", "mcg"])
def test_usda_number_only_unit_aliases_and_independent_micros(unit: str) -> None:
    rows: list[dict[str, object]] = [
        {"number": "415", "amount": 0.4, "unitName": "mg"},
        {"number": 417, "amount": 80, "unitName": unit},
        {"nutrientNumber": "317", "value": 30, "unitName": unit},
        {"number": 314, "amount": 10, "unitName": unit},
        {"number": 418, "amount": 2, "unitName": unit},
        {"number": 406, "amount": 1.1, "unitName": "MG"},
        {"number": 208, "amount": 125, "unitName": "kcal"},
    ]
    expected = {
        "b6_mg": 0.4,
        "folate_ug": 80,
        "selenium_ug": 30,
        "iodine_ug": 10,
        "b12_ug": 2,
        "niacin_mg": 1.1,
        "kcal": 125,
    }
    with _offline_client(lambda _: httpx.Response(200, json=_food(rows))) as client:
        for index, field in enumerate(("b6_mg", "folate_ug", "selenium_ug")):
            item = asyncio.run(client.get_food_details(101))
            assert item is not None and item.nutrients_per_100g == expected
            rows[index]["value" if index == 2 else "amount"] = 1
            expected[field] = 1
        item = asyncio.run(client.get_food_details(101))
        assert item is not None and item.nutrients_per_100g == expected


@pytest.mark.parametrize(
    "row",
    [
        {"nutrientId": 1140},
        {"nutrientId": 1179},
        {"nutrientId": 1186},  # Folic acid
        {"nutrientId": 1187},  # Folate, food
        {"nutrientId": 1190, "nutrientNumber": "435"},  # Folate, DFE
        {"nutrientId": 1175, "nutrientNumber": 417},
        {"nutrientId": 1175, "number": "unknown"},
        {"nutrientId": "unknown", "number": 415},
        {"nutrientId": 9999, "number": 415},
        {"nutrientId": True, "number": 415},
        {"nutrientId": 1175, "nutrient": {"id": 1177}},
        {"nutrientId": 1175, "nutrient": {"number": 417}},
        {"nutrientId": 1175, "unitName": "ug"},
        {"nutrient": {"id": 1177, "unitName": "mg"}},
        {"nutrientId": 1114, "unitName": "IU"},
        {"nutrientId": 1110, "unitName": "ug"},
        {"nutrientId": 415},
        {"number": 1175},
        {"id": 1175},
        {"nutrientId": "11_75"},
        {"nutrientId": "1" * 5000},
        {"nutrientId": 1175.0},
        {"nutrientId": 1175, "unitName": False},
    ],
)
def test_usda_never_guesses_conflicting_or_unknown_identities(row: dict[str, object]) -> None:
    food = _food([*_macros(), {**row, "value": 11}])
    with _offline_client(lambda _: httpx.Response(200, json=food)) as client:
        item = asyncio.run(client.get_food_details(101))
    assert item is not None
    assert item.nutrients_per_100g == {
        "protein_g": 20,
        "fat_g": 5,
        "carbs_g": 0,
        "kcal": 125,
    }


@pytest.mark.parametrize(
    "amount",
    [
        True,
        False,
        -1,
        "-1",
        "NaN",
        "Infinity",
        "-Infinity",
        1e308,
        "oops",
        "1_000",
        "-1e-999",
        "1e-999",
        "1e-999999999",
        "1e+999999999",
        "1e-324",
        "1.9e308",
        "1" * 129,
        {},
        [],
    ],
)
def test_usda_rejects_malformed_mapped_amounts_and_conversion_overflow(amount: object) -> None:
    food = _food([*_macros(), {"nutrientId": 1114, "value": amount}])
    with _offline_client(lambda _: httpx.Response(200, json=food)) as client:
        assert asyncio.run(client.get_food_details(101)) is None


def test_usda_admission_counts_unique_fields_after_conflicts() -> None:
    """N18–20: a duplicate or discarded field cannot satisfy the third-key threshold."""
    pair = _macros()[:2]
    d_ug: dict[str, object] = {"nutrientId": 1114, "value": 10}
    d_iu: dict[str, object] = {"nutrientId": 1110, "value": 390}
    b6: dict[str, object] = {"nutrientId": 1175, "value": 0.4}
    foods = [
        _food(pair + pair, 1),
        _food([*pair, d_ug, d_iu], 2),
        _food([*pair, b6, {**b6, "value": 1}, b6], 3),
        _food([*pair, b6, b6], 4),
        {"fdcId": 5, "foodNutrients": [*pair, "malformed"]},
        {"fdcId": 8},
        {"fdcId": 6, "foodNutrients": None},
        _food([*pair, b6, {"nutrientId": 9999, "value": "ignored"}], 7),
    ]
    with _offline_client(lambda _: httpx.Response(200, json=foods)) as client:
        items = asyncio.run(client.get_multiple_foods(list(range(1, 9))))
    assert [item.fdc_id for item in items] == [4, 7]
    assert all(
        item.nutrients_per_100g == {"protein_g": 20, "fat_g": 5, "b6_mg": 0.4} for item in items
    )


def test_usda_diagnostics_do_not_expose_queries_credentials_or_raw_values(
    caplog: pytest.LogCaptureFixture,
) -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/search"):
            if json.loads(request.content)["query"] == "private-success":
                return httpx.Response(200, json={"foods": [_food(_macros())]})
            raise httpx.ConnectError(f"private-transport-detail {request.url}")
        if request.method == "POST":
            return httpx.Response(200, content=b"not-json")
        bad = _food([*_macros(), {"nutrientId": 1003, "value": "private-payload"}])
        return httpx.Response(200, json=bad)

    caplog.set_level(logging.INFO, logger="core.food_apis.usda_client")
    caplog.set_level(logging.INFO, logger="httpx")
    with (
        patch("core.food_apis.usda_client.is_test_runtime", return_value=False),
        _offline_client(respond) as client,
    ):
        assert len(asyncio.run(client.search_foods("private-success"))) == 1
        assert asyncio.run(client.search_foods("private-query")) == []
        assert asyncio.run(client.get_food_details(101)) is None
        assert asyncio.run(client.get_multiple_foods([101])) == []
    records = [r for r in caplog.records if r.name == "core.food_apis.usda_client"]
    assert records
    assert "synthetic-fdc-key" not in caplog.text
    assert "private-" not in caplog.text
    for record in records:
        assert record.exc_info is None
        assert "private-" not in record.getMessage()
        assert "synthetic-fdc-key" not in record.getMessage()


@pytest.mark.parametrize(
    ("date", "iu", "expected"),
    [
        ("2026-04-01", 390, 390),
        ("2026-04-01", 380, None),  # Tie policy not documented.
        ("2026-04-01", 420, None),
        ("2026-04-01", 200, None),
        ("2026-04-02", 390, None),
    ],
)
def test_usda_d_rounding_requires_verified_record_and_version(
    date: str, iu: int, expected: int | None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """N08: synthetic precision authority applies to this record and revision only."""
    monkeypatch.setattr(
        usda_client, "_WHOLE_UG_VITAMIN_D", frozenset({(101, "Foundation", "2026-04-01")})
    )
    pair: list[dict[str, object]] = [
        {"nutrientId": 1114, "value": 10},
        {"nutrientId": 1110, "value": iu},
    ]
    for order in (pair, pair[::-1]):
        food = {
            **_food([*_macros(), *order]),
            "dataType": "Foundation",
            "publicationDate": date,
            "precision": "whole_ug",  # The payload cannot grant rounding permission.
        }
        with _offline_client(lambda _: httpx.Response(200, json=food)) as client:
            item = asyncio.run(client.get_food_details(101))
        assert item is not None
        if expected is None:
            assert "vitamin_d_iu" not in item.nutrients_per_100g
        else:
            assert item.nutrients_per_100g["vitamin_d_iu"] == expected


def test_usda_rejects_unknown_destinations_and_mismatched_records() -> None:
    calls: list[str] = []

    def respond(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.host)
        neighbor = _food(_macros(), 1 if request.url.path.endswith("/True") else 102)
        return httpx.Response(200, json=[neighbor] if request.method == "POST" else neighbor)

    with _offline_client(respond) as client:
        assert asyncio.run(client.get_food_details(101)) is None
        assert asyncio.run(client.get_multiple_foods([101])) == []
        assert asyncio.run(client.get_multiple_foods([True])) == []
        assert asyncio.run(client.get_food_details(True)) is None
        client.BASE_URL = "https://localhost/fdc/v1"
        assert asyncio.run(client.get_food_details(101)) is None
    assert calls == ["testserver", "testserver"]


@pytest.mark.parametrize("exponent", ["1e-999", "-1e-999"])
def test_usda_json_underflow_cannot_become_a_measured_zero(exponent: str) -> None:
    """Exercise raw number tokens before a JSON decoder has rounded them to zero."""
    bad = _food([*_macros(), {"nutrientId": 1175, "value": "TOKEN"}], 1)
    good = _food([*_macros(), {"nutrientId": 1175, "value": 0.0}], 2)

    def respond(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        payload: object
        if path.endswith("/search"):
            payload = {"foods": [bad, good]}
        elif path.endswith("/foods"):
            payload = [bad, good]
        else:
            payload = bad if path.endswith("/1") else good
        raw = json.dumps(payload).replace('"TOKEN"', exponent)
        return httpx.Response(200, content=raw, headers={"Content-Type": "application/json"})

    with _offline_client(respond) as client:
        assert asyncio.run(client.get_food_details(1)) is None
        valid = asyncio.run(client.get_food_details(2))
        search = asyncio.run(client.search_foods("example"))
        batch = asyncio.run(client.get_multiple_foods([1, 2]))
    assert valid is not None and valid.fdc_id == 2
    assert valid.nutrients_per_100g["b6_mg"] == 0.0
    assert search == batch == [valid]


@pytest.mark.parametrize("quoted", [True, False])
def test_usda_decimal_duplicates_resolve_before_float_projection(quoted: bool) -> None:
    """Only equal source decimals count once, even at the three-field threshold."""
    first: dict[str, object] = {"nutrientId": 1175, "value": "0.1"}
    distinct: dict[str, object] = {"nutrientId": 1175, "value": "0.10000000000000001"}
    equal: dict[str, object] = {"nutrientId": 1175, "value": "0.10"}
    pair = _macros()[:2]
    foods = [
        _food([*pair, first, distinct], 1),
        _food([*_macros(), distinct, first], 2),
        _food([*pair, first, equal], 3),
        _food([*pair, first, distinct, first], 4),
    ]
    raw = json.dumps(foods)
    if not quoted:
        for amount in ("0.1", "0.10", "0.10000000000000001"):
            raw = raw.replace(json.dumps(amount), amount)
    with _offline_client(lambda _: httpx.Response(200, content=raw)) as client:
        items = asyncio.run(client.get_multiple_foods([1, 2, 3, 4]))
    assert [item.fdc_id for item in items] == [2, 3]
    assert items[0].nutrients_per_100g == {
        "protein_g": 20,
        "fat_g": 5,
        "carbs_g": 0,
        "kcal": 125,
    }
    assert items[1].nutrients_per_100g == {"protein_g": 20, "fat_g": 5, "b6_mg": 0.1}
