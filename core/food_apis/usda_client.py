"""
USDA FoodData Central API Client

RU: Клиент для работы с API USDA FoodData Central.
EN: Client for USDA FoodData Central API integration.

This module provides access to the USDA's comprehensive nutrition database
with detailed macro and micronutrient information for foods.

API Documentation: https://fdc.nal.usda.gov/api-guide
Data License: Public Domain (CC0 1.0 Universal)
"""

from __future__ import annotations

import asyncio
import logging
import math
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction
from typing import Any, Dict, List, Mapping, NamedTuple, Optional

import httpx

from core.units import iu_vitd_from_ug

from ._provider_logging import private_provider_request
from ._testing import is_test_runtime

logger = logging.getLogger(__name__)


def _log_network_error(context: str, exc: Exception) -> None:
    if is_test_runtime():
        logger.info("External HTTP blocked in tests: %s", context)
        return
    logger.error("USDA request failed; operation=%s; category=%s", context, type(exc).__name__)


class _Nutrient(NamedTuple):
    number: int
    field: str
    unit: str


# FDC Foundation Foods, 2026-10-29, nutrient.csv. IDs identify the nutrient;
# the /foods filter and abridged rows instead use its nutrient number.
_NUTRIENTS = {
    1003: _Nutrient(203, "protein_g", "g"),
    1004: _Nutrient(204, "fat_g", "g"),
    1005: _Nutrient(205, "carbs_g", "g"),
    1008: _Nutrient(208, "kcal", "kcal"),
    1079: _Nutrient(291, "fiber_g", "g"),
    1087: _Nutrient(301, "calcium_mg", "mg"),
    1089: _Nutrient(303, "iron_mg", "mg"),
    1090: _Nutrient(304, "magnesium_mg", "mg"),
    1092: _Nutrient(306, "potassium_mg", "mg"),
    1095: _Nutrient(309, "zinc_mg", "mg"),
    1100: _Nutrient(314, "iodine_ug", "ug"),
    1103: _Nutrient(317, "selenium_ug", "ug"),
    1106: _Nutrient(320, "vitamin_a_ug", "ug"),
    1110: _Nutrient(324, "vitamin_d_iu", "iu"),
    1114: _Nutrient(328, "vitamin_d_iu", "ug"),
    1162: _Nutrient(401, "vitamin_c_mg", "mg"),
    1165: _Nutrient(404, "thiamin_mg", "mg"),
    1166: _Nutrient(405, "riboflavin_mg", "mg"),
    1167: _Nutrient(406, "niacin_mg", "mg"),
    1175: _Nutrient(415, "b6_mg", "mg"),
    1177: _Nutrient(417, "folate_ug", "ug"),
    1178: _Nutrient(418, "b12_ug", "ug"),
}
_ID_BY_NUMBER = {spec.number: key for key, spec in _NUTRIENTS.items()}
_FDC_BASE_URL = "https://api.nal.usda.gov/fdc/v1"

# Only independently documented (FDC ID, data type, publication date) records
# may use nearest-whole-µg reconciliation on the same 100 g basis. FDC does
# not document this precision globally. Never accept a precision hint from JSON.
_WHOLE_UG_VITAMIN_D: frozenset[tuple[int, str, str]] = frozenset()


def _positive_id(raw: object) -> int | None:
    if isinstance(raw, str) and raw.isascii() and raw.isdecimal():
        try:
            raw = int(raw)
        except ValueError:
            return None
    return raw if type(raw) is int and raw > 0 else None


def _nutrient_id(row: Mapping[str, object]) -> int | None:
    """Require agreement of all supplied identifiers, numbers and units."""
    nested = row.get("nutrient", {})
    if not isinstance(nested, Mapping):
        return None
    # Top-level id belongs to the measurement in FoodNutrient, not the nutrient.
    ids = {
        _positive_id(source[key])
        for source, key in ((row, "nutrientId"), (nested, "id"))
        if key in source
    }
    for source in (row, nested):
        for key in ("number", "nutrientNumber"):
            if key in source:
                number = _positive_id(source[key])
                ids.add(_ID_BY_NUMBER.get(number) if number is not None else None)
    if len(ids) != 1:
        return None
    nutrient_id = ids.pop()
    if nutrient_id is None or nutrient_id not in _NUTRIENTS:
        return None
    expected = _NUTRIENTS[nutrient_id].unit
    for source in (row, nested):
        for key in ("unitName", "unit"):
            if key in source:
                unit = source[key]
                if not isinstance(unit, str):
                    return None
                unit = unit.strip().casefold()
                if unit in ("μg", "mcg"):
                    unit = "ug"
                if unit != expected:
                    return None
    return nutrient_id


def _amount(raw: object) -> Decimal:
    """Keep the source decimal exact until duplicates and units have been reconciled."""
    if isinstance(raw, bool) or not isinstance(raw, (int, float, str)):
        raise ValueError("Invalid nutrient amount")
    text = str(raw)
    # Bound both coefficient length and magnitude before constructing any Fraction.
    if len(text) > 128 or "_" in text or not text.isascii():
        raise ValueError("Invalid nutrient amount")
    value = Decimal(text)
    if not value.is_finite() or value < 0:
        raise ValueError("Invalid nutrient amount")
    if value.is_zero():
        return Decimal(0)  # Drop even a very large exponent on a genuine zero.
    # Decimal orders of magnitude at the binary64 subnormal and overflow limits.
    if not -324 <= value.adjusted() <= 308:
        raise ValueError("Nutrient amount outside float range")
    projected = float(value)
    if not math.isfinite(projected) or projected == 0:
        raise ValueError("Nutrient amount outside float range")
    return value


def _vitamin_d_iu(ug: Decimal | None, iu: Decimal | None, *, whole_ug: bool) -> float | None:
    if ug is None:
        return float(iu) if iu is not None else None
    # Use the canonical factor and round just once at the final float boundary.
    scale = Fraction(iu_vitd_from_ug(1))
    reported_ug = Fraction(ug)
    converted = reported_ug * scale
    if iu is None:
        return float(converted)
    direct = Fraction(iu)
    if converted == direct:
        return float(iu)
    if whole_ug and reported_ug.denominator == 1 and abs(converted - direct) < scale / 2:
        return float(iu)
    logger.warning("USDA vitamin D representations disagree")
    return None


@dataclass
class USDAFoodItem:
    """
    RU: Элемент из базы данных USDA с полной питательной информацией.
    EN: USDA food item with complete nutritional information.
    """

    fdc_id: int
    description: str
    food_category: Optional[str]
    nutrients_per_100g: Dict[str, float]  # Nutrient name -> amount per 100g
    data_type: str  # "Foundation", "SR Legacy", "Survey (FNDDS)", "Branded"
    publication_date: Optional[str]
    brand_owner: Optional[str] = None
    brand_name: Optional[str] = None
    gtin_upc: Optional[str] = None

    def to_menu_engine_format(self) -> Dict[str, Any]:
        """
        RU: Конвертирует в формат для menu_engine.
        EN: Converts to menu_engine format.
        """
        return {
            "name": self.description,
            "nutrients_per_100g": self.nutrients_per_100g,
            "cost_per_100g": 1.0,  # Default cost - can be overridden
            "tags": self._generate_tags(),
            "availability_regions": ["US", "BY", "RU"],  # Assume global availability
            "source": "USDA FoodData Central",
            "fdc_id": self.fdc_id,
        }

    def _generate_tags(self) -> List[str]:
        """Generate diet tags based on food description and nutrients."""
        tags = []
        description_lower = self.description.lower()

        # Vegetarian/Vegan detection
        animal_keywords = [
            "chicken",
            "beef",
            "pork",
            "fish",
            "salmon",
            "tuna",
            "meat",
            "egg",
        ]
        if not any(keyword in description_lower for keyword in animal_keywords):
            tags.append("VEG")

        # Check if likely vegan (no dairy either)
        dairy_keywords = ["milk", "cheese", "yogurt", "butter", "cream"]
        if "VEG" in tags and not any(keyword in description_lower for keyword in dairy_keywords):
            tags.append("VEGAN")

        # Gluten-free approximation (this would need more sophisticated logic)
        gluten_keywords = ["wheat", "bread", "pasta", "cereal", "flour"]
        if not any(keyword in description_lower for keyword in gluten_keywords):
            tags.append("GF")

        return tags


class USDAClient:
    """
    RU: Клиент для работы с USDA FoodData Central API.
    EN: Client for USDA FoodData Central API.

    Provides methods to search foods and get detailed nutrition information.
    Official API guide limit is 1,000 requests/hour per IP. DEMO_KEY is much
    lower at 30 requests/hour and 50 requests/day, so CI must stay offline.
    """

    BASE_URL = _FDC_BASE_URL
    DEFAULT_RATE_LIMIT_PER_HOUR = 1000
    DEMO_KEY_RATE_LIMIT_PER_HOUR = 30
    DEMO_KEY_RATE_LIMIT_PER_DAY = 50
    DEFAULT_SEARCH_DATA_TYPES = ("Foundation", "SR Legacy")

    def __init__(self, api_key: Optional[str] = None) -> None:
        """
        Initialize USDA client.

        Args:
            api_key: Optional API key. If None, will use demo key with limitations.
        """
        self.api_key = (
            api_key or "DEMO_KEY"
        )  # nosec B105: USDA public DEMO_KEY fallback for API demos (remove-by: 2027-06-30, ref: ledger-phase2-nosec-migration)
        self.client = httpx.AsyncClient()

        self.nutrient_mapping = {key: spec.field for key, spec in _NUTRIENTS.items()}

    def _headers(self) -> dict[str, str]:
        """Keep the data.gov credential out of request URLs and HTTP diagnostics."""
        if self.BASE_URL != _FDC_BASE_URL:
            raise ValueError("Unexpected USDA endpoint")
        return {"X-Api-Key": self.api_key}

    async def search_foods(self, query: str, page_size: int = 25) -> List[USDAFoodItem]:
        """
        RU: Поиск продуктов по названию.
        EN: Search foods by name.

        Args:
            query: Search query (e.g., "chicken breast")
            page_size: Number of results to return (max 200)

        Returns:
            List of USDAFoodItem objects
        """
        try:
            url = f"{self.BASE_URL}/foods/search"
            # FDC postFoodsSearch keeps the search text out of URL diagnostics.
            payload = {
                "query": query,
                "pageSize": min(page_size, 200),
                "dataType": list(self.DEFAULT_SEARCH_DATA_TYPES),
                "sortBy": "dataType.keyword",
                "sortOrder": "asc",
            }

            with private_provider_request():
                response = await self.client.post(url, json=payload, headers=self._headers())
            response.raise_for_status()
            data = response.json(parse_float=str)

            foods = []
            for food_data in data.get("foods", []):
                food_item = self._parse_food_item(food_data)
                if food_item:
                    foods.append(food_item)

            logger.info(
                "USDA request succeeded; operation=search_foods; result_count=%d",
                len(foods),
            )
            return foods

        except Exception as e:
            _log_network_error("USDA search foods", e)
            return []

    async def get_food_details(self, fdc_id: int) -> Optional[USDAFoodItem]:
        """
        RU: Получить детальную информацию о продукте по FDC ID.
        EN: Get detailed food information by FDC ID.

        Args:
            fdc_id: FoodData Central ID

        Returns:
            USDAFoodItem or None if not found
        """
        if type(fdc_id) is not int or fdc_id <= 0:
            return None
        try:
            url = f"{self.BASE_URL}/food/{fdc_id}"
            with private_provider_request():
                response = await self.client.get(url, headers=self._headers())
            response.raise_for_status()
            data = response.json(parse_float=str)

            item = self._parse_food_item(data)
            accepted = item is not None and item.fdc_id == fdc_id
            logger.info(
                "USDA request succeeded; operation=get_food_details; result_count=%d",
                int(accepted),
            )
            return item if accepted else None

        except Exception as e:
            _log_network_error("USDA food details", e)
            return None

    async def get_multiple_foods(self, fdc_ids: List[int]) -> List[USDAFoodItem]:
        """
        RU: Получить информацию о нескольких продуктах одним запросом.
        EN: Get information about multiple foods in one request.

        Args:
            fdc_ids: List of FoodData Central IDs

        Returns:
            List of USDAFoodItem objects
        """
        selected = fdc_ids[:20]
        if not selected or any(type(key) is not int or key <= 0 for key in selected):
            return []
        try:
            url = f"{self.BASE_URL}/foods"
            payload = {
                "fdcIds": selected,
                "format": "abridged",
                "nutrients": list(_ID_BY_NUMBER),
            }

            with private_provider_request():
                response = await self.client.post(url, json=payload, headers=self._headers())
            response.raise_for_status()
            data = response.json(parse_float=str)

            foods = []
            for food_data in data:
                food_item = self._parse_food_item(food_data)
                if food_item and food_item.fdc_id in selected:
                    foods.append(food_item)

            logger.info(
                "USDA request succeeded; operation=get_multiple_foods; "
                "result_count=%d; batch_count=%d",
                len(foods),
                len(selected),
            )
            return foods

        except Exception as e:
            _log_network_error("USDA multiple foods", e)
            return []

    def _parse_nutrients(self, rows: object, *, whole_ug: bool) -> dict[str, float]:
        """Group by measurement identity before reconciling and counting output fields."""
        if not isinstance(rows, list):
            return {}
        values: dict[int, Decimal] = {}
        conflicts: set[str] = set()
        for row in rows:
            if not isinstance(row, Mapping):
                continue
            nutrient_id = _nutrient_id(row)
            if nutrient_id is None:
                continue
            for key in ("value", "amount"):
                if row.get(key) is None:
                    continue
                amount = _amount(row[key])
                if values.setdefault(nutrient_id, amount) != amount:
                    conflicts.add(self.nutrient_mapping[nutrient_id])

        ug = values.pop(1114, None)
        iu = values.pop(1110, None)
        result = {
            self.nutrient_mapping[key]: float(value)
            for key, value in values.items()
            if self.nutrient_mapping[key] not in conflicts
        }
        if "vitamin_d_iu" in conflicts:
            logger.warning("USDA vitamin D duplicate amounts disagree")
        else:
            vitamin_d = _vitamin_d_iu(ug, iu, whole_ug=whole_ug)
            if vitamin_d is not None:
                result["vitamin_d_iu"] = vitamin_d
        return result

    def _parse_food_item(self, food_data: object | None) -> Optional[USDAFoodItem]:
        """
        RU: Парсит данные продукта из API ответа.
        EN: Parse food item from API response.
        """
        if not isinstance(food_data, Mapping):
            return None

        try:
            # Extract basic info
            fdc_id_raw = food_data.get("fdcId")
            fdc_id = _positive_id(fdc_id_raw)
            if fdc_id is None:
                return None
            description_raw = food_data.get("description")
            description = description_raw if isinstance(description_raw, str) else "Unknown Food"
            data_type_raw = food_data.get("dataType")
            data_type = data_type_raw if isinstance(data_type_raw, str) else "Unknown"
            publication_date_raw = food_data.get("publicationDate") or food_data.get(
                "publishedDate"
            )
            publication_date = (
                publication_date_raw if isinstance(publication_date_raw, str) else None
            )

            # Extract food category
            food_category = None
            if "foodCategory" in food_data:
                food_category_data = food_data["foodCategory"]
                if isinstance(food_category_data, dict):
                    food_category = food_category_data.get("description")
                elif isinstance(food_category_data, str):
                    food_category = food_category_data
            if food_category is None:
                branded_category = food_data.get("brandedFoodCategory")
                if isinstance(branded_category, str):
                    food_category = branded_category

            brand_owner_raw = food_data.get("brandOwner")
            brand_name_raw = food_data.get("brandName")
            gtin_upc_raw = food_data.get("gtinUpc") or food_data.get("gtinUPC")
            brand_owner = brand_owner_raw if isinstance(brand_owner_raw, str) else None
            brand_name = brand_name_raw if isinstance(brand_name_raw, str) else None
            gtin_upc = gtin_upc_raw if isinstance(gtin_upc_raw, str) else None

            nutrients_per_100g = self._parse_nutrients(
                food_data.get("foodNutrients"),
                whole_ug=(fdc_id, data_type, publication_date or "") in _WHOLE_UG_VITAMIN_D,
            )
            if len(nutrients_per_100g) < 3:
                logger.warning("USDA item rejected; insufficient nutrient data")
                return None

            return USDAFoodItem(
                fdc_id=fdc_id,
                description=description,
                food_category=food_category,
                nutrients_per_100g=nutrients_per_100g,
                data_type=data_type,
                publication_date=publication_date,
                brand_owner=brand_owner,
                brand_name=brand_name,
                gtin_upc=gtin_upc,
            )

        except Exception as e:
            logger.warning(
                "USDA item parse failed; operation=parse_food_item; category=%s", type(e).__name__
            )
            return None

    async def close(self) -> None:
        """Close the HTTP client."""
        try:
            await self.client.aclose()
        except RuntimeError as e:
            # Mirror OFFClient.close: suppress only when the loop is already closed.
            # (This can happen during interpreter shutdown / pytest teardown.)
            error_msg = str(e).lower()
            if "event loop" in error_msg and "closed" in error_msg:
                logger.debug("RuntimeError during USDA client close (event loop closed)")
                return
            raise


# Convenience functions for common foods
async def get_common_foods_database() -> Dict[str, USDAFoodItem]:
    """
    RU: Получает базу часто используемых продуктов из USDA.
    EN: Gets database of commonly used foods from USDA.

    Returns a dictionary of common foods with standardized names.
    """
    client = USDAClient()

    try:
        # Common foods with their likely USDA descriptions
        common_searches = {
            "chicken_breast": "chicken breast meat only cooked roasted",
            "salmon": "salmon atlantic farmed cooked dry heat",
            "lentils": "lentils mature seeds cooked boiled",
            "spinach": "spinach raw",
            "oats": "cereals oats regular and quick unenriched dry",
            "broccoli": "broccoli raw",
            "brown_rice": "rice brown long-grain cooked",
            "quinoa": "quinoa cooked",
            "almonds": "nuts almonds",
            "greek_yogurt": "yogurt greek plain nonfat",
            "eggs": "egg whole raw fresh",
            "sweet_potato": "sweet potato raw unprepared",
            "avocado": "avocados raw all commercial varieties",
            "banana": "bananas raw",
            "black_beans": "beans black mature seeds cooked boiled",
        }

        foods_db = {}

        for standard_name, search_query in common_searches.items():
            try:
                search_results = await client.search_foods(search_query, page_size=5)
                if search_results:
                    # Take the first result (usually most relevant)
                    best_match = search_results[0]
                    foods_db[standard_name] = best_match
                    logger.info("USDA common food found")

                # Small delay to be respectful to the API
                await asyncio.sleep(0.1)

            except Exception as e:
                logger.error("USDA common food request failed; category=%s", type(e).__name__)
                continue

        return foods_db

    finally:
        await client.close()


if __name__ == "__main__":  # pragma: no cover
    # Test the USDA client
    async def test_usda_client() -> None:
        client = USDAClient()

        try:
            # Test search
            print("Testing USDA search for 'chicken breast'...")
            results = await client.search_foods("chicken breast", page_size=3)

            for result in results:
                print(f"\nFound: {result.description}")
                print(f"FDC ID: {result.fdc_id}")
                print(f"Category: {result.food_category}")
                print(f"Key nutrients: {list(result.nutrients_per_100g.keys())}")

                # Show some key nutrition values
                nutrients = result.nutrients_per_100g
                print(f"Protein: {nutrients.get('protein_g', 'N/A')}g")
                print(f"Iron: {nutrients.get('iron_mg', 'N/A')}mg")
                print(f"Calcium: {nutrients.get('calcium_mg', 'N/A')}mg")

        finally:
            await client.close()

    # Run test
    asyncio.run(test_usda_client())
