"""Dual-Mode CareRx extraction adapters (PyMuPDF + Gemini Flash / Ollama / Zero-Key fallback)."""

import base64
import json
import re
from dataclasses import dataclass

import httpx
import pymupdf

from app.core.config import Settings
from app.modules.caresafe.rules import normalize_medicine


@dataclass(frozen=True)
class ExtractedRegimenDraft:
    """Structured medication draft extracted before human verification."""

    brand_name: str
    salts: list[str]
    strength: str
    purpose_en: str
    purpose_hi: str
    course_type: str  # fixed_duration | ongoing | as_needed_sos
    schedule_slots: list[str]
    timing_instruction: str
    duration_days: int | None
    confidence_status: str  # high | uncertain
    uncertain_fields: list[str]
    jan_aushadhi_note: str


@dataclass(frozen=True)
class PrescriptionExtractionResult:
    """Extraction output preserving raw provenance and zero-key notices."""

    doctor_name: str
    clinic_name: str
    clinic_phone: str
    regimens: list[ExtractedRegimenDraft]
    extraction_source: str
    notice: str | None = None


def _extract_pdf_text(file_bytes: bytes) -> str:
    """Extract embedded text from digital PDFs using PyMuPDF."""
    try:
        doc = pymupdf.open(stream=file_bytes, filetype="pdf")
        return "\n".join(page.get_text("text") for page in doc).strip()
    except Exception:
        return ""


def _parse_text_deterministically(raw_text: str) -> list[ExtractedRegimenDraft]:
    """Parse structured medicine lines from digital PDF text using catalog matching."""
    drafts: list[ExtractedRegimenDraft] = []
    for raw_line in raw_text.splitlines():
        line = raw_line.strip()
        if len(line) < 3:
            continue
        catalog_hit = normalize_medicine(line)
        if catalog_hit is None:
            continue

        lowered = line.lower()
        slots: list[str] = []
        if "1-0-1" in lowered:
            slots = ["morning", "night"]
        elif "1-1-1" in lowered:
            slots = ["morning", "afternoon", "night"]
        elif "0-0-1" in lowered:
            slots = ["night"]
        elif "1-0-0" in lowered:
            slots = ["morning"]

        days_match = re.search(r"(\d+)\s*(?:day|days|d\b)", lowered)
        duration_days = int(days_match.group(1)) if days_match else None
        is_sos = "sos" in lowered or "as needed" in lowered
        course_type = "as_needed_sos" if is_sos else "fixed_duration"

        uncertain_fields: list[str] = []
        if not is_sos and not slots:
            slots = ["morning"]
            uncertain_fields.append("schedule_slots")
        if not is_sos and duration_days is None:
            uncertain_fields.append("duration_days")

        drafts.append(
            ExtractedRegimenDraft(
                brand_name=catalog_hit.canonical_brand,
                salts=list(catalog_hit.salts),
                strength="",
                purpose_en=catalog_hit.purpose_en,
                purpose_hi=catalog_hit.purpose_hi,
                course_type=course_type,
                schedule_slots=["sos"] if is_sos else slots,
                timing_instruction="After food",
                duration_days=duration_days,
                confidence_status="uncertain" if uncertain_fields else "high",
                uncertain_fields=uncertain_fields,
                jan_aushadhi_note=catalog_hit.jan_aushadhi_note,
            )
        )
    return drafts


def _enrich_raw_items(raw_items: list[dict[str, object]]) -> list[ExtractedRegimenDraft]:
    """Normalize extracted items against local salt/Jan Aushadhi catalog."""
    results: list[ExtractedRegimenDraft] = []
    for item in raw_items:
        brand = str(item.get("brand_name") or "Unknown Medicine").strip()
        hit = normalize_medicine(brand)
        salts = (
            list(hit.salts)
            if hit
            else [str(s).lower() for s in (item.get("salts") or []) if str(s).strip()]
        )
        course_type = str(item.get("course_type") or "fixed_duration")
        if course_type not in {"fixed_duration", "ongoing", "as_needed_sos"}:
            course_type = "fixed_duration"

        slots = [str(s) for s in (item.get("schedule_slots") or []) if str(s)]
        duration_val = item.get("duration_days")
        duration_days = int(duration_val) if isinstance(duration_val, int) and duration_val > 0 else None

        uncertain_fields = [str(f) for f in (item.get("uncertain_fields") or [])]
        if course_type == "fixed_duration" and duration_days is None and "duration_days" not in uncertain_fields:
            uncertain_fields.append("duration_days")

        results.append(
            ExtractedRegimenDraft(
                brand_name=hit.canonical_brand if hit else brand,
                salts=salts,
                strength=str(item.get("strength") or ""),
                purpose_en=hit.purpose_en if hit else str(item.get("purpose_en") or "Review with pharmacist."),
                purpose_hi=hit.purpose_hi if hit else str(item.get("purpose_hi") or "Pharmacist se verify karein."),
                course_type=course_type,
                schedule_slots=slots or (["sos"] if course_type == "as_needed_sos" else ["morning"]),
                timing_instruction=str(item.get("timing_instruction") or "After food"),
                duration_days=duration_days,
                confidence_status="uncertain" if uncertain_fields else "high",
                uncertain_fields=uncertain_fields,
                jan_aushadhi_note=hit.jan_aushadhi_note if hit else "",
            )
        )
    return results


async def extract_prescription_content(
    file_bytes: bytes,
    filename: str,
    content_type: str,
    settings: Settings,
) -> PrescriptionExtractionResult:
    """Extract prescription structure cleanly with PDF fallback and explicit zero-key notices."""
    is_pdf = content_type == "application/pdf" or filename.lower().endswith(".pdf")
    if is_pdf:
        pdf_text = _extract_pdf_text(file_bytes)
        if pdf_text:
            parsed_drafts = _parse_text_deterministically(pdf_text)
            if parsed_drafts:
                return PrescriptionExtractionResult(
                    doctor_name="Extracted from PDF (Verify Name)",
                    clinic_name="Uploaded Clinic Document",
                    clinic_phone="",
                    regimens=parsed_drafts,
                    extraction_source="pymupdf_deterministic",
                    notice="Digital PDF parsed locally. Review highlighted fields before verifying.",
                )

    gemini_key = settings.gemini_api_key.strip()
    if gemini_key:
        prompt = (
            "Extract prescription details from this synthetic demo document into strict JSON with keys: "
            'doctor_name, clinic_name, clinic_phone, regimens (array of {brand_name, strength, '
            'course_type: "fixed_duration"|"ongoing"|"as_needed_sos", schedule_slots: ["morning"|"afternoon"|"night"|"sos"], '
            'timing_instruction, duration_days: integer|null, uncertain_fields: array of strings}). '
            "Never guess unreadable fields; list unreadable field names in uncertain_fields."
        )
        encoded = base64.b64encode(file_bytes).decode("ascii")
        mime = content_type or ("application/pdf" if is_pdf else "image/png")
        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                resp = await client.post(
                    "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.0-flash:generateContent",
                    params={"key": gemini_key},
                    json={
                        "contents": [
                            {
                                "parts": [
                                    {"text": prompt},
                                    {"inline_data": {"mime_type": mime, "data": encoded}},
                                ]
                            }
                        ],
                        "generationConfig": {"responseMimeType": "application/json"},
                    },
                )
                resp.raise_for_status()
                raw_text = resp.json()["candidates"][0]["content"]["parts"][0]["text"]
                parsed = json.loads(raw_text)
                return PrescriptionExtractionResult(
                    doctor_name=str(parsed.get("doctor_name") or "Verify Doctor Name"),
                    clinic_name=str(parsed.get("clinic_name") or "Uploaded Clinic"),
                    clinic_phone=str(parsed.get("clinic_phone") or ""),
                    regimens=_enrich_raw_items(list(parsed.get("regimens") or [])),
                    extraction_source="gemini_flash_vision",
                    notice="AI draft extracted. Mandatory human verification required before activating schedule.",
                )
        except Exception as exc:
            return PrescriptionExtractionResult(
                doctor_name="Manual Review Needed",
                clinic_name="Uploaded Document Saved",
                clinic_phone="",
                regimens=[],
                extraction_source="vision_fallback",
                notice=f"Cloud vision parsing failed ({type(exc).__name__}). Document saved safely—add medicines manually.",
            )

    return PrescriptionExtractionResult(
        doctor_name="Manual Verification Needed",
        clinic_name="Uploaded Document Saved",
        clinic_phone="",
        regimens=[],
        extraction_source="key_not_set",
        notice=(
            "Vision AI key not set (set GEMINI_API_KEY in .env for live image OCR). "
            "Your original document was saved safely—add medicines manually below or test the pre-loaded Sample Rx."
        ),
    )
