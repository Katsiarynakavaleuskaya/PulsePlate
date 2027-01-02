"""The two unversioned nutrition compatibility routes."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app.routers.api_key import _get_api_key_dynamic
from app.schemas.bmr import BMRRequestLegacy, BMRResponse
from app.schemas.premium_contracts import WHOTargetsRequest, WHOTargetsResponse
from app.services.pro_nutrition_bmr import calculate_bmr_response
from app.services.pro_nutrition_targets import generate_who_targets_response

LEGACY_PREMIUM_NUTRITION_ROUTE_SPECS: tuple[tuple[str, str, bool], ...] = (
    ("/premium_bmr", "POST", True),
    ("/premium_targets", "POST", True),
)

router = APIRouter()


@router.post("/premium_bmr")
async def premium_bmr_legacy(req: BMRRequestLegacy) -> BMRResponse:
    """Legacy BMR alias; intentionally preserves its historical public route shape."""
    response: BMRResponse = await calculate_bmr_response(req)
    return response


@router.post("/premium_targets", dependencies=[Depends(_get_api_key_dynamic)])
async def premium_targets_legacy(req: WHOTargetsRequest) -> WHOTargetsResponse:
    """Legacy WHO targets alias."""
    response: WHOTargetsResponse = generate_who_targets_response(
        req,
        allow_backend_fallback=False,
    )
    return response
