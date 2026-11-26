"""Deterministic unit tests for CareSafe, CareRx, and CareRecovery domain rules."""

import pytest

from app.core.config import Settings
from app.core.database import normalize_async_db_url
from app.modules.carerecovery.rules import resolve_dose_transition
from app.modules.carerx.rules import (
    RegimenVerificationInput,
    calculate_course_quantity,
    validate_regimens_for_verification,
)
from app.modules.caresafe.rules import (
    RegimenSafetyInput,
    evaluate_prescription_safety,
    evaluate_symptom_red_flags,
    normalize_medicine,
)


def test_normalize_indian_brands_to_salts() -> None:
    dolo = normalize_medicine("Dolo 650mg")
    aug = normalize_medicine("Augmentin 625")
    assert dolo is not None
    assert dolo.salts == ("paracetamol",)
    assert aug is not None
    assert "amoxicillin" in aug.salts


def test_caresafe_allergy_cross_reactivity_blocks_amoxicillin_for_penicillin_allergy() -> None:
    findings = evaluate_prescription_safety(
        candidate_regimens=[
            RegimenSafetyInput("Augmentin 625", ("amoxicillin", "clavulanic acid"))
        ],
        existing_active_regimens=[],
        patient_allergy_salts=["penicillin"],
    )
    assert any(f.alert_type == "allergy" and f.severity == "urgent" for f in findings)


def test_caresafe_detects_duplicate_paracetamol_across_brands() -> None:
    findings = evaluate_prescription_safety(
        candidate_regimens=[
            RegimenSafetyInput("Crocin 650", ("paracetamol",)),
        ],
        existing_active_regimens=[
            RegimenSafetyInput("Dolo 650", ("paracetamol",)),
        ],
        patient_allergy_salts=[],
    )
    assert any(f.alert_type == "duplicate_salt" and "Paracetamol" in f.title for f in findings)


def test_caresafe_detects_interactions_and_red_flags_in_hinglish() -> None:
    findings = evaluate_prescription_safety(
        candidate_regimens=[RegimenSafetyInput("Combiflam", ("ibuprofen", "paracetamol"))],
        existing_active_regimens=[RegimenSafetyInput("Ecosprin 75", ("aspirin",))],
        patient_allergy_salts=[],
    )
    assert any(f.alert_type == "interaction" for f in findings)

    is_red, reasons, guidance = evaluate_symptom_red_flags(
        "Dawai lene ke baad chakkar aa rahe hain"
    )
    assert is_red is True
    assert reasons
    assert guidance is not None and guidance.severity == "urgent"

    is_red_mild, _, _ = evaluate_symptom_red_flags("Thoda sa halka sir dard hai")
    assert is_red_mild is False


def test_carerx_quantity_math_distinguishes_fixed_and_sos() -> None:
    assert calculate_course_quantity("fixed_duration", ["morning", "night"], 5) == 10
    assert calculate_course_quantity("as_needed_sos", ["sos"], 5) is None
    assert calculate_course_quantity("fixed_duration", ["morning"], None) is None


def test_carerx_verification_gate_rejects_uncertain_or_missing_duration() -> None:
    errors = validate_regimens_for_verification(
        [
            RegimenVerificationInput(
                brand_name="Crocin 650",
                course_type="fixed_duration",
                schedule_slots=["afternoon"],
                duration_days=None,
                confidence_status="uncertain",
            )
        ]
    )
    assert len(errors) == 2


def test_carerecovery_never_confirms_on_ambiguity_or_timeout() -> None:
    assert resolve_dose_transition("scheduled", "confirm") == "confirmed_intake"
    assert resolve_dose_transition("scheduled", "miss") == "reported_missed"
    for unsafe_action in ("ambiguous", "timeout", "unconfirmed"):
        assert resolve_dose_transition("scheduled", unsafe_action) == "unconfirmed_intake"

    with pytest.raises(ValueError):
        resolve_dose_transition("scheduled", "invalid_action")


def test_normalize_neon_postgres_url_for_asyncpg() -> None:
    cleaned, kwargs = normalize_async_db_url(
        "postgresql://user:pass@ep-cool.ap-southeast-1.aws.neon.tech/neondb?sslmode=require&channel_binding=require"
    )
    assert cleaned == "postgresql+asyncpg://user:pass@ep-cool.ap-southeast-1.aws.neon.tech/neondb"
    assert kwargs == {"ssl": True}


def test_ai_capabilities_supports_groq_vision_and_local_ollama() -> None:
    groq_caps = Settings(groq_api_key="gsk_test", gemini_api_key="").ai_capabilities()
    assert groq_caps["mode"] == "cloud_enhanced"
    assert groq_caps["groq_stt_enabled"] is True
    assert "Groq Vision" in str(groq_caps["rx_vision_label"])

    ollama_caps = Settings(
        groq_api_key="",
        gemini_api_key="",
        ollama_base_url="http://localhost:11434",
        ollama_model="qwen2.5:7b",
    ).ai_capabilities()
    assert ollama_caps["mode"] == "local_ollama"
    assert ollama_caps["ollama_enabled"] is True
    assert "Ollama" in str(ollama_caps["rx_vision_label"])
