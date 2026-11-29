"""CareRakho Flagsmith Feature Flag Service.

Centralised, reusable wrapper around the official Flagsmith Python SDK.
All flag reads degrade gracefully to safe defaults when the SDK is
unavailable (no API key, network down, or Flagsmith Cloud unreachable).

Privacy guarantee
-----------------
Only anonymous, randomly-generated identifiers (UUIDs) are sent to
Flagsmith. No patient names, medical records, prescription data, phone
numbers, or any other PII are ever transmitted to the Flagsmith API.

Safety guarantee
----------------
Medical-safety features (CareSafe duplicate-check gate, allergy alerts,
emergency escalations) are NEVER placed behind feature flags.
Authentication and consent enforcement are NEVER placed behind feature
flags.

Defined flags
-------------
- daily_connect_panel_enabled   : Show/hide the Daily Brain Booster & Family
                                   Connect section in the CareCircle tab.
- voice_first_onboarding        : MULTIVARIATE A/B experiment.
                                   control  → classic tab-based onboarding
                                   treatment → voice-first onboarding flow
- telegram_bot_banner_enabled   : Show Telegram deeplink banner on login.
- family_reunion_nudge_enabled  : Enable Family Reunion Story nudge feature.
- caretaker_invite_multichannel : Enable WhatsApp/Telegram/SMS invite links
                                   (vs email-only legacy path).
"""

from __future__ import annotations

import hashlib
import logging
import os
import threading
from typing import Any

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Canonical flag names — always import these constants instead of bare strings
# ---------------------------------------------------------------------------

FLAG_DAILY_CONNECT_PANEL = "daily_connect_panel_enabled"
FLAG_VOICE_FIRST_ONBOARDING = "voice_first_onboarding"
FLAG_TELEGRAM_BOT_BANNER = "telegram_bot_banner_enabled"
FLAG_FAMILY_REUNION_NUDGE = "family_reunion_nudge_enabled"
FLAG_CARETAKER_INVITE_MULTICHANNEL = "caretaker_invite_multichannel"
FLAG_SHOW_DEMO_BUTTON = "show_demo_button"

# A/B experiment multivariate values
VARIANT_CONTROL = "control"
VARIANT_TREATMENT = "treatment"

# Safe defaults used when Flagsmith is unreachable or unconfigured.
# These guarantee the app behaves exactly as before the integration.
_SAFE_DEFAULTS: dict[str, Any] = {
    FLAG_DAILY_CONNECT_PANEL: True,
    FLAG_VOICE_FIRST_ONBOARDING: VARIANT_CONTROL,
    FLAG_TELEGRAM_BOT_BANNER: True,
    FLAG_FAMILY_REUNION_NUDGE: True,
    FLAG_CARETAKER_INVITE_MULTICHANNEL: True,
    FLAG_SHOW_DEMO_BUTTON: False,
}

# ---------------------------------------------------------------------------
# Internal SDK singleton — initialised lazily at first flag read.
# ---------------------------------------------------------------------------

_lock = threading.Lock()
_flagsmith_client: Any = None
_sdk_available: bool = False


def _init_sdk() -> None:
    """Initialise the Flagsmith SDK once; silently disable on any error."""
    global _flagsmith_client, _sdk_available
    with _lock:
        if _flagsmith_client is not None:
            return  # Already initialised

        if "FLAGSMITH_SERVER_KEY" in os.environ:
            server_key = os.getenv("FLAGSMITH_SERVER_KEY", "").strip()
        elif "FLAGSMITH_ENVIRONMENT_KEY" in os.environ:
            server_key = os.getenv("FLAGSMITH_ENVIRONMENT_KEY", "").strip()
        else:
            from app.core.config import get_settings  # noqa: PLC0415

            server_key = get_settings().flagsmith_server_key.strip()
        api_url = os.getenv("FLAGSMITH_API_URL", "https://edge.api.flagsmith.com/api/v1/").strip()

        if not server_key:
            logger.info(
                "FLAGSMITH_SERVER_KEY not set — Flagsmith disabled, using safe defaults."
            )
            _sdk_available = False
            return

        try:
            from flagsmith import Flagsmith  # noqa: PLC0415

            _flagsmith_client = Flagsmith(
                environment_key=server_key,
                api_url=api_url,
                # Synchronous client, no background polling; each request
                # fetches flags on demand.  For production you can enable
                # enable_analytics=True to track flag evaluations.
                enable_analytics=True,
            )
            _sdk_available = True
            logger.info("Flagsmith SDK initialised (environment key present).")
        except Exception as exc:  # pragma: no cover
            logger.warning("Flagsmith SDK init failed: %s — using safe defaults.", exc)
            _sdk_available = False


# ---------------------------------------------------------------------------
# Public helpers
# ---------------------------------------------------------------------------


def _anonymous_identity(raw_id: str) -> str:
    """Return a stable anonymous SHA-256 identifier for a user/session ID.

    The hash is deterministic (same input → same output) so the user always
    receives the same experiment variant.  The raw_id is NEVER sent to
    Flagsmith.
    """
    return hashlib.sha256(raw_id.encode()).hexdigest()


def is_flag_enabled(flag_name: str, identity_id: str | None = None) -> bool:
    """Return True if the named flag is enabled for the given identity.

    Falls back to the safe default on any SDK or network error.

    Args:
        flag_name:   One of the FLAG_* constants defined in this module.
        identity_id: Opaque, anonymised session/user identifier.  Hashed
                     before transmission.  If None, global (non-identity)
                     flags are evaluated.
    """
    _init_sdk()
    if not _sdk_available:
        default = _SAFE_DEFAULTS.get(flag_name, False)
        return bool(default) if not isinstance(default, str) else default != "control"

    try:
        anon_id = _anonymous_identity(identity_id) if identity_id else None
        flags = (
            _flagsmith_client.get_identity_flags(anon_id)
            if anon_id
            else _flagsmith_client.get_environment_flags()
        )
        return flags.is_feature_enabled(flag_name)
    except Exception as exc:
        logger.warning("Flagsmith is_flag_enabled(%s) error: %s — using default.", flag_name, exc)
        default = _SAFE_DEFAULTS.get(flag_name, False)
        return bool(default) if not isinstance(default, str) else default != "control"


def get_flag_value(flag_name: str, identity_id: str | None = None) -> Any:
    """Return the flag's string/remote value.

    For multivariate flags this returns the string variant (e.g. "control"
    or "treatment").  Falls back to the safe default on any error.

    Args:
        flag_name:   One of the FLAG_* constants defined in this module.
        identity_id: Opaque, anonymised session/user identifier.  Hashed
                     before transmission.
    """
    _init_sdk()
    if not _sdk_available:
        return _SAFE_DEFAULTS.get(flag_name)

    try:
        anon_id = _anonymous_identity(identity_id) if identity_id else None
        flags = (
            _flagsmith_client.get_identity_flags(anon_id)
            if anon_id
            else _flagsmith_client.get_environment_flags()
        )
        return flags.get_feature_value(flag_name)
    except Exception as exc:
        logger.warning("Flagsmith get_flag_value(%s) error: %s — using default.", flag_name, exc)
        return _SAFE_DEFAULTS.get(flag_name)


def get_all_flags(identity_id: str | None = None) -> dict[str, Any]:
    """Return a snapshot of all known flags and their current values.

    Primarily used by the /api/v1/flags endpoint and test assertions.

    Args:
        identity_id: Opaque, anonymised session/user identifier.
    """
    result: dict[str, Any] = {}
    for flag_name in _SAFE_DEFAULTS:
        value = get_flag_value(flag_name, identity_id)
        enabled = is_flag_enabled(flag_name, identity_id)
        result[flag_name] = {"enabled": enabled, "value": value}
    return result


def track_exposure(flag_name: str, variant: str, identity_id: str) -> None:
    """Record that a user was exposed to an experiment variant.

    For the A/B experiment (FLAG_VOICE_FIRST_ONBOARDING) this should be
    called once per session at the moment the user is shown either onboarding
    flow.  When Flagsmith analytics are enabled the SDK will record trait-
    based events automatically; this function provides an explicit hook so
    the backend can log exposures to its own audit trail as well.

    Args:
        flag_name:   The experiment flag name.
        variant:     The variant value the user received.
        identity_id: Opaque, anonymised session/user identifier.
    """
    anon_id = _anonymous_identity(identity_id)
    logger.info(
        "EXPERIMENT_EXPOSURE flag=%s variant=%s anon_identity=%s",
        flag_name,
        variant,
        anon_id[:12] + "…",
    )

    _init_sdk()
    if not _sdk_available:
        return

    try:
        # Persist variant as a Flagsmith trait so the dashboard can segment
        # results by variant.
        _flagsmith_client.set_trait(
            identity=anon_id,
            trait_key=f"experiment_{flag_name}_variant",
            trait_value=variant,
        )
    except Exception as exc:
        logger.debug("track_exposure trait set failed (non-critical): %s", exc)


def track_conversion(flag_name: str, metric: str, identity_id: str) -> None:
    """Record that a user completed the conversion event for an experiment.

    For FLAG_VOICE_FIRST_ONBOARDING the conversion metric is
    "onboarding_completed": the user successfully created their first care
    profile through whichever flow they were assigned.

    Args:
        flag_name:   The experiment flag name.
        metric:      A short snake_case label for the conversion event.
        identity_id: Opaque, anonymised session/user identifier.
    """
    anon_id = _anonymous_identity(identity_id)
    logger.info(
        "EXPERIMENT_CONVERSION flag=%s metric=%s anon_identity=%s",
        flag_name,
        metric,
        anon_id[:12] + "…",
    )

    _init_sdk()
    if not _sdk_available:
        return

    try:
        _flagsmith_client.set_trait(
            identity=anon_id,
            trait_key=f"experiment_{flag_name}_{metric}",
            trait_value="1",
        )
    except Exception as exc:
        logger.debug("track_conversion trait set failed (non-critical): %s", exc)


def sdk_status() -> dict[str, Any]:
    """Return non-secret SDK readiness information for the system status endpoint."""
    _init_sdk()
    if "FLAGSMITH_SERVER_KEY" in os.environ:
        has_key = bool(os.getenv("FLAGSMITH_SERVER_KEY", "").strip())
    elif "FLAGSMITH_ENVIRONMENT_KEY" in os.environ:
        has_key = bool(os.getenv("FLAGSMITH_ENVIRONMENT_KEY", "").strip())
    else:
        from app.core.config import get_settings  # noqa: PLC0415

        has_key = bool(get_settings().flagsmith_server_key.strip())
    return {
        "sdk_available": _sdk_available,
        "api_url": os.getenv("FLAGSMITH_API_URL", "https://edge.api.flagsmith.com/api/v1/"),
        "environment_key_set": has_key,
        "flags_defined": list(_SAFE_DEFAULTS.keys()),
    }
