"""Open Food Facts API Client.

RU: Клиент для работы с API Open Food Facts.
EN: Client for Open Food Facts API integration.

This module provides access to the Open Food Facts database with product information,
nutritional data, ingredients, and packaging information.

API Documentation: https://world.openfoodfacts.org/data
Data License: Open Database License (ODbL)
"""

from __future__ import annotations

import asyncio
import logging
import math
import re
from dataclasses import dataclass, field
from typing import Any, Mapping

import httpx

from ..off_nutrition import NutritionInput, resolve_nutrition
from ._provider_logging import private_provider_request
from ._testing import is_test_runtime
from ..test_guards import EXTERNAL_HTTP_BLOCKED_IN_TESTS_MESSAGE

logger = logging.getLogger(__name__)


# Availability flag for OpenFoodFacts API. Can be toggled in tests via mock.patch() to
# skip network calls. Callers should use fallback/mock implementations when False.
OFF_AVAILABLE: bool = True


@dataclass
class OFFFoodItem:
    """Open Food Facts food item with complete information.

    RU: Элемент из базы данных Open Food Facts с полной информацией.
    EN: Open Food Facts food item with complete information.
    """

    code: str  # Barcode
    product_name: str
    categories: list[str]
    nutrients_per_100g: dict[str, float]
    ingredients_text: str | None
    brands: str | None
    labels: list[str]
    countries: list[str]
    packaging: list[str]
    image_url: str | None
    last_modified_t: int  # Unix timestamp
    nutrition_inputs: list[dict[str, object]] = field(default_factory=list)
    nutrition_provenance: dict[str, str] = field(default_factory=dict)
    nutrition_nutrient_confidence: dict[str, float] = field(default_factory=dict)
    nutrition_confidence: float = 0.0

    def to_menu_engine_format(self) -> dict[str, Any]:
        """Convert to menu_engine format.

        RU: Конвертирует в формат для menu_engine.
        EN: Converts to menu_engine format.
        """
        return {
            "name": self.product_name,
            "nutrients_per_100g": self.nutrients_per_100g,
            "cost_per_100g": 1.5,  # Default cost - can be overridden
            "tags": self._generate_tags(),
            "availability_regions": self.countries,
            "source": "Open Food Facts",
            "source_id": self.code,
            "nutrition_inputs": self.nutrition_inputs,
            "nutrition_provenance": self.nutrition_provenance,
            "nutrition_nutrient_confidence": self.nutrition_nutrient_confidence,
            "nutrition_confidence": self.nutrition_confidence,
        }

    def _generate_tags(self) -> list[str]:
        """Generate diet tags based on labels and categories."""
        tags = []

        # Convert labels and categories to lowercase for matching
        all_labels = [label.lower() for label in self.labels]
        all_categories = [cat.lower() for cat in self.categories]

        # Organic
        if any("organic" in label or "bio" in label for label in all_labels):
            tags.append("ORGANIC")

        # Vegetarian/Vegan detection
        if any("vegetarian" in label for label in all_labels):
            tags.append("VEG")

        if any("vegan" in label for label in all_labels):
            tags.append("VEGAN")

        # Gluten-free
        # Gluten-free
        gluten_free_labels = ["gluten-free", "sans gluten", "gluten free"]
        if any(label in gluten_free_labels for label in all_labels):
            tags.append("GF")

        # Low cost
        if any("discount" in cat or "value" in cat for cat in all_categories):
            tags.append("LOW_COST")

        return tags


class OFFClient:
    """Client for Open Food Facts API.

    RU: Клиент для работы с Open Food Facts API.
    EN: Client for Open Food Facts API.

    Provides methods to search products and get detailed information.
    Rate limits: 100 requests/minute for anonymous users, higher for API accounts.
    """

    BASE_URL = "https://world.openfoodfacts.org/api/v2"

    def __init__(self) -> None:
        """Initialize Open Food Facts client."""
        # Underlying async HTTP client
        self.client = httpx.AsyncClient()

        # Common nutrient mappings (Open Food Facts nutrient names to our standard names)
        self.nutrient_mapping = {
            # Macronutrients
            "proteins_100g": "protein_g",
            "fat_100g": "fat_g",
            "carbohydrates_100g": "carbs_g",
            "fiber_100g": "fiber_g",
            "energy-kcal_100g": "kcal",
            # Minerals (mg)
            "calcium_100g": "calcium_mg",
            "iron_100g": "iron_mg",
            "magnesium_100g": "magnesium_mg",
            "zinc_100g": "zinc_mg",
            "potassium_100g": "potassium_mg",
            # Trace elements (μg)
            "selenium_100g": "selenium_ug",
            "iodine_100g": "iodine_ug",
            # Vitamins
            "vitamin-a_100g": "vitamin_a_ug",
            "vitamin-d_100g": "vitamin_d_iu",
            "vitamin-c_100g": "vitamin_c_mg",
            "folates_100g": "folate_ug",
            "vitamin-b12_100g": "b12_ug",
            # B-vitamins
            "vitamin-b1_100g": "thiamin_mg",
            "vitamin-b2_100g": "riboflavin_mg",
            "vitamin-pp_100g": "niacin_mg",
            "vitamin-b6_100g": "b6_mg",
        }

    async def search_products(
        self, query: str, page_size: int = 25, *, strict: bool = False
    ) -> list[OFFFoodItem]:
        """Search products by name.

        RU: Поиск продуктов по названию.
        EN: Search products by name.

        Args:
            query: Search query (e.g., "chocolate")
            page_size: Number of results to return (max 100)
            strict: For enrichment, raise a sanitized error on failure so only
                a confirmed empty product list is treated as a cacheable miss.

        Returns:
            List of OFFFoodItem objects
        """
        try:
            url = f"{self.BASE_URL}/search"
            params: dict[str, int | str] = {
                "search_terms": query,
                "page_size": min(page_size, 100),
                "json": "true",
                "fields": (
                    "code,product_name,nutriments,categories,ingredients_text,"
                    "brands,labels,countries,packaging,image_url,last_modified_t"
                ),
            }

            with private_provider_request():
                response = await self.client.get(url, params=params)
            response.raise_for_status()
            data = response.json()

            rows = data.get("products")
            if not isinstance(rows, list):
                raise ValueError("Invalid OFF product list")
            products = []
            for product_data in rows:
                food_item = self._parse_product_item(product_data)
                if food_item and (not strict or food_item.nutrients_per_100g):
                    products.append(food_item)
            if strict and rows and not products:
                raise ValueError("No usable OFF enrichment rows")

            logger.info(
                "OFF request succeeded; operation=search_products; result_count=%d",
                len(products),
            )
            return products

        except Exception as exc:
            # RU: Блокировка сети в тестах — ожидаемая ветка (guard), не ошибка.
            # EN: Network blocked in tests is expected (guard), avoid ERROR noise in CI.
            error_msg = str(exc)
            # RU: Проверяем строку из network guard в tests/conftest.py (fixture _block_external_network_in_ci).
            # EN: Check for string from network guard in tests/conftest.py (fixture _block_external_network_in_ci).
            if EXTERNAL_HTTP_BLOCKED_IN_TESTS_MESSAGE in error_msg and is_test_runtime():
                logger.debug(
                    "OFF request blocked; operation=search_products; category=%s",
                    type(exc).__name__,
                )
            else:
                logger.error(
                    "OFF request failed; operation=search_products; category=%s",
                    type(exc).__name__,
                )
            if not strict:
                return []

        # Raise outside the handler so the original request cannot leak via __context__.
        raise RuntimeError("OFF enrichment unavailable")

    async def get_product_details(self, barcode: str) -> OFFFoodItem | None:
        """Get detailed product information by barcode.

        RU: Получить детальную информацию о продукте по штрихкоду.
        EN: Get detailed product information by barcode.

        Args:
            barcode: Product barcode

        Returns:
            OFFFoodItem or None if not found
        """
        try:
            url = f"{self.BASE_URL}/product/{barcode}"
            params = {
                "fields": (
                    "code,product_name,nutriments,categories,ingredients_text,"
                    "brands,labels,countries,packaging,image_url,last_modified_t"
                )
            }

            with private_provider_request():
                response = await self.client.get(url, params=params)
            response.raise_for_status()
            data = response.json()

            if data.get("status") == 1:  # Product found
                food_item = self._parse_product_item(data.get("product", {}))
                logger.info(
                    "OFF request succeeded; operation=get_product_details; result_count=%d",
                    int(food_item is not None),
                )
                return food_item

        except Exception as exc:
            # RU: Блокировка сети в тестах — ожидаемая ветка (guard), не ошибка.
            # EN: Network blocked in tests is expected (guard), avoid ERROR noise in CI.
            error_msg = str(exc)
            # RU: Проверяем строку из network guard в tests/conftest.py (fixture _block_external_network_in_ci).
            # EN: Check for string from network guard in tests/conftest.py (fixture _block_external_network_in_ci).
            if EXTERNAL_HTTP_BLOCKED_IN_TESTS_MESSAGE in error_msg and is_test_runtime():
                logger.debug(
                    "OFF product details blocked in tests; "
                    "operation=get_product_details; category=%s",
                    type(exc).__name__,
                )
            else:
                logger.error(
                    "OFF request failed; operation=get_product_details; category=%s",
                    type(exc).__name__,
                )
            return None

        # Explicitly return None when product is not found
        logger.info("OFF request succeeded; operation=get_product_details; result_count=0")
        return None

    def _parse_product_item(self, product_data: dict[str, Any]) -> OFFFoodItem | None:
        """Parse product data from Open Food Facts format.

        RU: Парсит данные продукта из формата Open Food Facts.
        EN: Parses product data from Open Food Facts format.
        """
        try:
            code = product_data.get("code", "")
            if not isinstance(code, str) or not code.strip():
                return None

            product_name = product_data.get("product_name", "").strip()
            if not product_name:
                return None

            # Parse nutrients
            nutrients_raw = product_data.get("nutriments", {})
            if not isinstance(nutrients_raw, Mapping):
                raise TypeError("nutriments must be a mapping")
            mapped_nutrients: dict[str, float] = {}

            raw_payload: dict[str, float | int | str | None] = {}
            for key, value in nutrients_raw.items():
                if value is None or isinstance(value, str):
                    raw_payload[key] = value
                elif type(value) in (int, float):
                    try:
                        if math.isfinite(value):
                            raw_payload[key] = value
                    except OverflowError:
                        continue

            for off_nutrient, standard_name in self.nutrient_mapping.items():
                scalar = raw_payload.get(off_nutrient)
                if isinstance(scalar, (int, float)):
                    mapped_nutrients[standard_name] = float(scalar)

            last_modified_t = product_data.get("last_modified_t")
            nutrition_input = NutritionInput(
                source="off",
                nutrients=mapped_nutrients,
                record_id=code,
                version_ref=str(last_modified_t) if last_modified_t else None,
                raw_payload=raw_payload,
            )
            resolution = resolve_nutrition(inputs=[nutrition_input])
            nutrients_per_100g = dict(resolution.nutrients)

            # Parse categories
            categories_raw = product_data.get("categories", "")
            categories = (
                [cat.strip() for cat in categories_raw.split(",") if cat.strip()]
                if categories_raw
                else []
            )

            # Parse labels
            labels_raw = product_data.get("labels", "")
            labels = (
                [label.strip() for label in labels_raw.split(",") if label.strip()]
                if labels_raw
                else []
            )

            # Parse countries
            countries_raw = product_data.get("countries", "")
            countries = (
                [country.strip() for country in countries_raw.split(",") if country.strip()]
                if countries_raw
                else ["World"]
            )

            # Parse packaging
            packaging_raw = product_data.get("packaging", "")
            packaging = (
                [pkg.strip() for pkg in packaging_raw.split(",") if pkg.strip()]
                if packaging_raw
                else []
            )

            return OFFFoodItem(
                code=code,
                product_name=product_name,
                categories=categories,
                nutrients_per_100g=nutrients_per_100g,
                ingredients_text=product_data.get("ingredients_text"),
                brands=product_data.get("brands"),
                labels=labels,
                countries=countries,
                packaging=packaging,
                image_url=product_data.get("image_url"),
                last_modified_t=product_data.get("last_modified_t", 0),
                nutrition_inputs=[entry.to_dict() for entry in resolution.raw_inputs],
                nutrition_provenance=dict(resolution.provenance),
                nutrition_nutrient_confidence=dict(resolution.nutrient_confidence),
                nutrition_confidence=resolution.confidence,
            )

        except Exception as exc:
            logger.error(
                "OFF item parse failed; operation=parse_product_item; category=%s",
                type(exc).__name__,
            )
            return None

    async def get_multiple_products(self, barcodes: list[str]) -> list[OFFFoodItem]:
        """Get information for multiple products by barcodes.

        RU: Получить информацию о нескольких продуктах по штрихкодам.
        EN: Get information for multiple products by barcodes.
        """
        tasks = [self.get_product_details(barcode) for barcode in barcodes]
        results = await asyncio.gather(*tasks, return_exceptions=True)

        # Filter out exceptions and None values
        valid_results: list[OFFFoodItem] = []
        for result in results:
            if isinstance(result, BaseException):
                logger.error(
                    "OFF batch item failed; operation=get_multiple_products; category=%s",
                    type(result).__name__,
                )
            elif result is not None:
                valid_results.append(result)

        logger.info(
            "OFF batch completed; operation=get_multiple_products; result_count=%d; batch_count=%d",
            len(valid_results),
            len(barcodes),
        )
        return valid_results

    def _is_event_loop_closed(self, error: RuntimeError) -> bool:
        """Detect if RuntimeError indicates event loop closure.

        Checks multiple signals: tries asyncio.get_running_loop(), falls back to
        asyncio.get_event_loop(), and finally inspects the error message for
        loop/closed hints.

        Args:
            error: RuntimeError to inspect

        Returns:
            True if any check indicates loop closure, False otherwise
        """
        try:
            loop = asyncio.get_running_loop()
            if loop.is_closed():
                return True
        except RuntimeError:
            try:
                loop = asyncio.get_event_loop()
                if loop.is_closed():
                    return True
            except RuntimeError:
                pass

        # Final fallback: stricter pattern matching for event loop closure
        error_msg = str(error).lower()
        # Match exact phrases: "event loop is closed" or "event loop" followed by "closed"
        event_loop_closed_pattern = re.compile(r"event\s+loop\s+(is\s+)?closed")
        return bool(event_loop_closed_pattern.search(error_msg))

    async def close(self) -> None:
        """Close the HTTP client."""
        try:
            await self.client.aclose()
        except RuntimeError as exc:
            # Only suppress if it's an event loop closure error
            if self._is_event_loop_closed(exc):
                logger.debug(
                    "OFF close suppressed; operation=close; category=%s",
                    type(exc).__name__,
                )
            else:
                raise
