"""
CareRakho — Flagsmith Feature Flag Tests
==========================================
Covers:
  1. SDK unavailable / no key → safe defaults always returned.
  2. All five canonical flags return expected types from the service.
  3. is_flag_enabled with explicit identity returns a bool.
  4. get_flag_value multivariate returns "control" or "treatment".
  5. track_exposure and track_conversion do NOT raise with no SDK.
  6. /api/v1/flags endpoint returns valid JSON with sdk.sdk_available.
  7. /api/v1/flags/{flag_name} single-flag endpoint.
  8. /api/v1/flags/experiment/exposure POST → 204.
  9. /api/v1/flags/experiment/conversion POST → 204.
 10. /api/v1/flags/experiment/onboarding-variant GET returns variant field.
 11. Flagsmith SDK hard-failure (exception during SDK call) → safe default.
 12. Anonymous identity hashing: same input → same hash, different → different.
 13. Full A/B: two different session IDs → both get a valid variant string.
"""

from __future__ import annotations

import hashlib
import unittest.mock as mock
from typing import Any

import pytest
from httpx import AsyncClient

# ---------------------------------------------------------------------------
# Helpers — isolate the flagsmith_service module between tests
# ---------------------------------------------------------------------------

def _reload_service(monkeypatch, server_key: str = "", extra_env: dict | None = None):
    """Reload flagsmith_service with a fresh global state and given env vars."""
    env = {"FLAGSMITH_SERVER_KEY": server_key}
    if extra_env:
        env.update(extra_env)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    # Reset singleton state
    import app.core.flagsmith_service as svc
    monkeypatch.setattr(svc, "_flagsmith_client", None)
    monkeypatch.setattr(svc, "_sdk_available", False)
    return svc


# ---------------------------------------------------------------------------
# Unit tests — no HTTP required
# ---------------------------------------------------------------------------

class TestSafeDefaultsNoKey:
    """When FLAGSMITH_SERVER_KEY is absent all reads return safe defaults."""

    def test_is_flag_enabled_returns_bool(self, monkeypatch):
        svc = _reload_service(monkeypatch, server_key="")
        result = svc.is_flag_enabled(svc.FLAG_DAILY_CONNECT_PANEL, "user-123")
        assert isinstance(result, bool)

    def test_all_bool_flags_default_true(self, monkeypatch):
        svc = _reload_service(monkeypatch, server_key="")
        for flag in [
            svc.FLAG_DAILY_CONNECT_PANEL,
            svc.FLAG_TELEGRAM_BOT_BANNER,
            svc.FLAG_FAMILY_REUNION_NUDGE,
            svc.FLAG_CARETAKER_INVITE_MULTICHANNEL,
        ]:
            assert svc.is_flag_enabled(flag) is True, f"{flag} should default to True"

    def test_voice_first_onboarding_default_control(self, monkeypatch):
        svc = _reload_service(monkeypatch, server_key="")
        value = svc.get_flag_value(svc.FLAG_VOICE_FIRST_ONBOARDING, "some-session")
        assert value == svc.VARIANT_CONTROL

    def test_is_flag_enabled_multivariate_control_returns_false(self, monkeypatch):
        """Control variant → is_flag_enabled returns False (feature is off)."""
        svc = _reload_service(monkeypatch, server_key="")
        result = svc.is_flag_enabled(svc.FLAG_VOICE_FIRST_ONBOARDING, "some-session")
        assert result is False

    def test_get_all_flags_returns_all_keys(self, monkeypatch):
        svc = _reload_service(monkeypatch, server_key="")
        flags = svc.get_all_flags("user-abc")
        assert set(flags.keys()) == set(svc._SAFE_DEFAULTS.keys())
        for v in flags.values():
            assert "enabled" in v
            assert "value" in v

    def test_track_exposure_no_raise(self, monkeypatch):
        svc = _reload_service(monkeypatch, server_key="")
        svc.track_exposure(svc.FLAG_VOICE_FIRST_ONBOARDING, "control", "user-xyz")

    def test_track_conversion_no_raise(self, monkeypatch):
        svc = _reload_service(monkeypatch, server_key="")
        svc.track_conversion(svc.FLAG_VOICE_FIRST_ONBOARDING, "onboarding_completed", "user-xyz")

    def test_sdk_status_reports_unavailable(self, monkeypatch):
        svc = _reload_service(monkeypatch, server_key="")
        status = svc.sdk_status()
        assert status["sdk_available"] is False
        assert status["environment_key_set"] is False


class TestAnonymousIdentityHashing:
    """Identity hashing is deterministic and one-way."""

    def test_same_input_same_hash(self, monkeypatch):
        svc = _reload_service(monkeypatch, server_key="")
        h1 = svc._anonymous_identity("user-999")
        h2 = svc._anonymous_identity("user-999")
        assert h1 == h2

    def test_different_input_different_hash(self, monkeypatch):
        svc = _reload_service(monkeypatch, server_key="")
        h1 = svc._anonymous_identity("user-001")
        h2 = svc._anonymous_identity("user-002")
        assert h1 != h2

    def test_hash_is_sha256_hex(self, monkeypatch):
        svc = _reload_service(monkeypatch, server_key="")
        raw = "test-identity"
        expected = hashlib.sha256(raw.encode()).hexdigest()
        assert svc._anonymous_identity(raw) == expected

    def test_original_id_not_in_hash(self, monkeypatch):
        svc = _reload_service(monkeypatch, server_key="")
        raw = "patient-harsh-agarwal@example.com"
        hashed = svc._anonymous_identity(raw)
        assert raw not in hashed


class TestSDKFailureGracefulFallback:
    """When the Flagsmith SDK raises during a flag read, safe defaults apply."""

    def test_is_flag_enabled_sdk_error_returns_default(self, monkeypatch):
        svc = _reload_service(monkeypatch, server_key="fake-key-for-test")

        failing_sdk = mock.MagicMock()
        failing_sdk.get_identity_flags.side_effect = RuntimeError("network timeout")
        failing_sdk.get_environment_flags.side_effect = RuntimeError("network timeout")

        monkeypatch.setattr(svc, "_flagsmith_client", failing_sdk)
        monkeypatch.setattr(svc, "_sdk_available", True)

        result = svc.is_flag_enabled(svc.FLAG_DAILY_CONNECT_PANEL, "user-123")
        assert result is True  # falls back to safe default (True)

    def test_get_flag_value_sdk_error_returns_default(self, monkeypatch):
        svc = _reload_service(monkeypatch, server_key="fake-key-for-test")

        failing_sdk = mock.MagicMock()
        failing_sdk.get_identity_flags.side_effect = ConnectionError("unreachable")
        monkeypatch.setattr(svc, "_flagsmith_client", failing_sdk)
        monkeypatch.setattr(svc, "_sdk_available", True)

        value = svc.get_flag_value(svc.FLAG_VOICE_FIRST_ONBOARDING, "session-abc")
        assert value == svc.VARIANT_CONTROL


class TestSDKEnabledMocked:
    """Mock the Flagsmith SDK to verify enabled-path behaviour."""

    def _make_mock_flags(self, enabled: bool, value: Any):
        flags_mock = mock.MagicMock()
        flags_mock.is_feature_enabled.return_value = enabled
        flags_mock.get_feature_value.return_value = value
        return flags_mock

    def test_is_flag_enabled_sdk_returns_true(self, monkeypatch):
        svc = _reload_service(monkeypatch, server_key="fake-key")
        sdk_mock = mock.MagicMock()
        sdk_mock.get_identity_flags.return_value = self._make_mock_flags(True, True)
        monkeypatch.setattr(svc, "_flagsmith_client", sdk_mock)
        monkeypatch.setattr(svc, "_sdk_available", True)

        assert svc.is_flag_enabled(svc.FLAG_DAILY_CONNECT_PANEL, "u1") is True

    def test_is_flag_enabled_sdk_returns_false(self, monkeypatch):
        svc = _reload_service(monkeypatch, server_key="fake-key")
        sdk_mock = mock.MagicMock()
        sdk_mock.get_identity_flags.return_value = self._make_mock_flags(False, False)
        monkeypatch.setattr(svc, "_flagsmith_client", sdk_mock)
        monkeypatch.setattr(svc, "_sdk_available", True)

        assert svc.is_flag_enabled(svc.FLAG_DAILY_CONNECT_PANEL, "u2") is False

    def test_treatment_variant_via_sdk(self, monkeypatch):
        svc = _reload_service(monkeypatch, server_key="fake-key")
        sdk_mock = mock.MagicMock()
        sdk_mock.get_identity_flags.return_value = self._make_mock_flags(True, "treatment")
        monkeypatch.setattr(svc, "_flagsmith_client", sdk_mock)
        monkeypatch.setattr(svc, "_sdk_available", True)

        value = svc.get_flag_value(svc.FLAG_VOICE_FIRST_ONBOARDING, "session-treatment")
        assert value == svc.VARIANT_TREATMENT

    def test_track_exposure_calls_set_trait(self, monkeypatch):
        svc = _reload_service(monkeypatch, server_key="fake-key")
        sdk_mock = mock.MagicMock()
        monkeypatch.setattr(svc, "_flagsmith_client", sdk_mock)
        monkeypatch.setattr(svc, "_sdk_available", True)

        svc.track_exposure(svc.FLAG_VOICE_FIRST_ONBOARDING, "treatment", "user-track")
        sdk_mock.set_trait.assert_called_once()
        call_kwargs = sdk_mock.set_trait.call_args.kwargs
        assert "experiment_" in call_kwargs["trait_key"]
        assert call_kwargs["trait_value"] == "treatment"

    def test_track_conversion_calls_set_trait(self, monkeypatch):
        svc = _reload_service(monkeypatch, server_key="fake-key")
        sdk_mock = mock.MagicMock()
        monkeypatch.setattr(svc, "_flagsmith_client", sdk_mock)
        monkeypatch.setattr(svc, "_sdk_available", True)

        svc.track_conversion(svc.FLAG_VOICE_FIRST_ONBOARDING, "onboarding_completed", "user-conv")
        sdk_mock.set_trait.assert_called_once()


class TestABExperimentVariantAssignment:
    """Two different session IDs get valid variants; variants are stable."""

    def test_both_sessions_get_valid_variant(self, monkeypatch):
        svc = _reload_service(monkeypatch, server_key="")
        v1 = svc.get_flag_value(svc.FLAG_VOICE_FIRST_ONBOARDING, "sess-aaa")
        v2 = svc.get_flag_value(svc.FLAG_VOICE_FIRST_ONBOARDING, "sess-bbb")
        valid = {svc.VARIANT_CONTROL, svc.VARIANT_TREATMENT}
        assert v1 in valid, f"sess-aaa got invalid variant: {v1}"
        assert v2 in valid, f"sess-bbb got invalid variant: {v2}"

    def test_same_session_always_same_variant(self, monkeypatch):
        svc = _reload_service(monkeypatch, server_key="")
        values = {svc.get_flag_value(svc.FLAG_VOICE_FIRST_ONBOARDING, "sess-stable") for _ in range(5)}
        assert len(values) == 1, "Variant should be stable across repeated calls for the same session"


# ---------------------------------------------------------------------------
# HTTP integration tests — require the FastAPI test client
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_flags_list_endpoint(api_client: AsyncClient) -> None:
    """GET /api/v1/flags returns all flag states and sdk metadata."""
    resp = await api_client.get("/api/v1/flags", params={"session_id": "integ-test-session"})
    assert resp.status_code == 200
    data = resp.json()
    assert "flags" in data
    assert "sdk" in data
    assert "sdk_available" in data["sdk"]
    # All canonical flags must be present
    from app.core.flagsmith_service import _SAFE_DEFAULTS
    for flag_name in _SAFE_DEFAULTS:
        assert flag_name in data["flags"], f"Flag {flag_name!r} missing from response"


@pytest.mark.asyncio
async def test_flag_single_endpoint(api_client: AsyncClient) -> None:
    """GET /api/v1/flags/{flag_name} returns a valid FlagState."""
    from app.core.flagsmith_service import FLAG_DAILY_CONNECT_PANEL
    resp = await api_client.get(f"/api/v1/flags/{FLAG_DAILY_CONNECT_PANEL}")
    assert resp.status_code == 200
    data = resp.json()
    assert data["flag_name"] == FLAG_DAILY_CONNECT_PANEL
    assert isinstance(data["enabled"], bool)


@pytest.mark.asyncio
async def test_exposure_endpoint_204(api_client: AsyncClient) -> None:
    """POST /api/v1/flags/experiment/exposure → 204."""
    resp = await api_client.post(
        "/api/v1/flags/experiment/exposure",
        json={
            "flag_name": "voice_first_onboarding",
            "variant": "control",
            "session_id": "integ-expose-session",
        },
    )
    assert resp.status_code == 204


@pytest.mark.asyncio
async def test_conversion_endpoint_204(api_client: AsyncClient) -> None:
    """POST /api/v1/flags/experiment/conversion → 204."""
    resp = await api_client.post(
        "/api/v1/flags/experiment/conversion",
        json={
            "flag_name": "voice_first_onboarding",
            "metric": "onboarding_completed",
            "session_id": "integ-convert-session",
        },
    )
    assert resp.status_code == 204


@pytest.mark.asyncio
async def test_onboarding_variant_endpoint(api_client: AsyncClient) -> None:
    """GET /api/v1/flags/experiment/onboarding-variant returns flag and variant."""
    resp = await api_client.get(
        "/api/v1/flags/experiment/onboarding-variant",
        params={"session_id": "integ-variant-session"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["flag"] == "voice_first_onboarding"
    assert data["variant"] in {"control", "treatment"}
    assert data["session_id"] == "integ-variant-session"


@pytest.mark.asyncio
async def test_flags_list_no_session_id(api_client: AsyncClient) -> None:
    """GET /api/v1/flags with no session_id still returns valid response."""
    resp = await api_client.get("/api/v1/flags")
    assert resp.status_code == 200
    assert "flags" in resp.json()
