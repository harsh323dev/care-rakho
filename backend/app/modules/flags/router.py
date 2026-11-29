"""Flags API — exposes Flagsmith evaluation results to the frontend.

Endpoints
---------
GET  /api/v1/flags              — All flag states for an anonymous session.
GET  /api/v1/flags/{flag_name}  — Single flag state.
POST /api/v1/flags/experiment/exposure    — Record experiment exposure.
POST /api/v1/flags/experiment/conversion  — Record experiment conversion.

Privacy: only anonymous SHA-256 identities are forwarded to Flagsmith.
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Query
from pydantic import BaseModel

from app.core.flagsmith_service import (
    FLAG_VOICE_FIRST_ONBOARDING,
    get_all_flags,
    get_flag_value,
    is_flag_enabled,
    sdk_status,
    track_conversion,
    track_exposure,
)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/flags", tags=["flags"])


# ---------------------------------------------------------------------------
# Response models
# ---------------------------------------------------------------------------


class FlagState(BaseModel):
    flag_name: str
    enabled: bool
    value: Any
    source: str = "flagsmith"


class AllFlagsResponse(BaseModel):
    flags: dict[str, Any]
    sdk: dict[str, Any]


class ExposureRequest(BaseModel):
    flag_name: str
    variant: str
    session_id: str  # opaque; will be hashed before forwarding


class ConversionRequest(BaseModel):
    flag_name: str
    metric: str
    session_id: str


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------


@router.get("", response_model=AllFlagsResponse)
async def list_all_flags(
    session_id: str = Query(default="", description="Anonymous session identifier (hashed before forwarding)"),
) -> AllFlagsResponse:
    """Return current state of all defined feature flags."""
    flags = get_all_flags(session_id or None)
    status = sdk_status()
    return AllFlagsResponse(flags=flags, sdk=status)


@router.get("/{flag_name}", response_model=FlagState)
async def get_single_flag(
    flag_name: str,
    session_id: str = Query(default="", description="Anonymous session identifier"),
) -> FlagState:
    """Return the enabled state and value of a single flag."""
    enabled = is_flag_enabled(flag_name, session_id or None)
    value = get_flag_value(flag_name, session_id or None)
    return FlagState(flag_name=flag_name, enabled=enabled, value=value)


@router.post("/experiment/exposure", status_code=204)
async def record_exposure(body: ExposureRequest) -> None:
    """Record that a session was exposed to an experiment variant."""
    track_exposure(body.flag_name, body.variant, body.session_id)


@router.post("/experiment/conversion", status_code=204)
async def record_conversion(body: ConversionRequest) -> None:
    """Record a conversion event for an experiment."""
    track_conversion(body.flag_name, body.metric, body.session_id)


@router.get("/experiment/onboarding-variant")
async def get_onboarding_variant(
    session_id: str = Query(..., description="Anonymous session identifier"),
) -> dict[str, str]:
    """Return the voice_first_onboarding variant for the given session.

    Clients call this once at session start.  The returned variant is then
    used to decide which onboarding flow to render and to call
    /experiment/exposure with.
    """
    value = get_flag_value(FLAG_VOICE_FIRST_ONBOARDING, session_id)
    variant = str(value) if value is not None else "control"
    return {"flag": FLAG_VOICE_FIRST_ONBOARDING, "variant": variant, "session_id": session_id}
