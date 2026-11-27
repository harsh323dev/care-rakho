"""Dual-Mode CareRx extraction adapters (PyMuPDF + Groq Vision / Gemini / Ollama / Zero-Key fallback)."""

import base64
import json
import re
from dataclasses import dataclass

import httpx
import pymupdf

from app.core.config import Settings
from app.data.knowledge_base import lookup_pmbi_jan_aushadhi_note
from app.modules.caresafe.rules import normalize_medicine

RX_EXTRACTION_PROMPT = (
    "Extract prescription details from this synthetic demo document into strict JSON with keys: "
    'doctor_name, clinic_name, clinic_phone, regimens (array of {brand_name, strength, '
    'course_type: "fixed_duration"|"ongoing"|"as_needed_sos", schedule_slots: ["morning"|"afternoon"|"night"|"sos"], '
    'timing_instruction, duration_days: integer|null, uncertain_fields: array of strings}). '
    "Never guess unreadable fields; list unreadable field names in uncertain_fields."
)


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


def _render_pdf_first_page_png(file_bytes: bytes) -> bytes | None:
    """Render first page of a scanned PDF as PNG bytes for image-based vision models."""
    try:
        doc = pymupdf.open(stream=file_bytes, filetype="pdf")
        if len(doc) == 0:
            return None
        return doc[0].get_pixmap(dpi=150).tobytes("png")
    except Exception:
        return None


def _parse_json_payload(raw_text: str) -> dict[str, object]:
    """Parse strict JSON or extract first JSON object block from model text."""
    match = re.search(r"\{.*\}", raw_text, re.DOTALL)
    return dict(json.loads(match.group(0) if match else raw_text))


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
                jan_aushadhi_note=(
                    hit.jan_aushadhi_note if hit else lookup_pmbi_jan_aushadhi_note(brand)
                ),
            )
        )
    return results


def _build_ai_result(
    parsed: dict[str, object],
    source: str,
) -> PrescriptionExtractionResult:
    """Convert parsed JSON dictionary from any vision model into a pending draft."""
    raw_regimens = parsed.get("regimens")
    items = list(raw_regimens) if isinstance(raw_regimens, list) else []
    return PrescriptionExtractionResult(
        doctor_name=str(parsed.get("doctor_name") or "Verify Doctor Name"),
        clinic_name=str(parsed.get("clinic_name") or "Uploaded Clinic"),
        clinic_phone=str(parsed.get("clinic_phone") or ""),
        regimens=_enrich_raw_items(items),
        extraction_source=source,
        notice="AI draft extracted. Mandatory human verification required before activating schedule.",
    )


async def _extract_with_groq_vision(
    image_bytes: bytes,
    image_mime: str,
    api_key: str,
) -> PrescriptionExtractionResult:
    """Extract prescription JSON using Groq multimodal vision (qwen/qwen3.8-27b)."""
    encoded = base64.b64encode(image_bytes).decode("ascii")
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.post(
            "https://api.groq.com/openai/v1/chat/completions",
            headers={"Authorization": f"Bearer {api_key}"},
            json={
                "model": "qwen/qwen3.8-27b",
                "temperature": 0,
                "response_format": {"type": "json_object"},
                "messages": [
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": RX_EXTRACTION_PROMPT},
                            {
                                "type": "image_url",
                                "image_url": {"url": f"data:{image_mime};base64,{encoded}"},
                            },
                        ],
                    }
                ],
            },
        )
        resp.raise_for_status()
        raw_text = resp.json()["choices"][0]["message"]["content"]
        return _build_ai_result(_parse_json_payload(raw_text), "groq_qwen3_vision")


async def _extract_with_gemini(
    file_bytes: bytes,
    mime: str,
    api_key: str,
) -> PrescriptionExtractionResult:
    """Extract prescription JSON using Gemini 3.8 Flash multimodal endpoint."""
    encoded = base64.b64encode(file_bytes).decode("ascii")
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.post(
            "https://generativelanguage.googleapis.com/v1beta/models/gemini-3.8-flash:generateContent",
            params={"key": api_key},
            json={
                "contents": [
                    {
                        "parts": [
                            {"text": RX_EXTRACTION_PROMPT},
                            {"inline_data": {"mime_type": mime, "data": encoded}},
                        ]
                    }
                ],
                "generationConfig": {"responseMimeType": "application/json"},
            },
        )
        resp.raise_for_status()
        raw_text = resp.json()["candidates"][0]["content"]["parts"][0]["text"]
        return _build_ai_result(_parse_json_payload(raw_text), "gemini_flash_vision")


async def _extract_with_ollama(
    image_bytes: bytes,
    base_url: str,
    model_name: str,
) -> PrescriptionExtractionResult:
    """Extract prescription JSON using a local Ollama multimodal model."""
    encoded = base64.b64encode(image_bytes).decode("ascii")
    async with httpx.AsyncClient(timeout=45.0) as client:
        resp = await client.post(
            f"{base_url.rstrip('/')}/api/chat",
            json={
                "model": model_name,
                "stream": False,
                "format": "json",
                "messages": [
                    {
                        "role": "user",
                        "content": RX_EXTRACTION_PROMPT,
                        "images": [encoded],
                    }
                ],
            },
        )
        resp.raise_for_status()
        raw_text = resp.json()["message"]["content"]
        return _build_ai_result(_parse_json_payload(raw_text), "ollama_local_vision")


async def extract_prescription_content(
    file_bytes: bytes,
    filename: str,
    content_type: str,
    settings: Settings,
) -> PrescriptionExtractionResult:
    """Extract prescription structure cleanly with PDF, Groq Vision, Gemini, Ollama, and zero-key fallback."""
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

    groq_key = settings.groq_api_key.strip()
    gemini_key = settings.gemini_api_key.strip()
    ollama_url = settings.ollama_base_url.strip()

    image_bytes = file_bytes
    image_mime = content_type or "image/png"
    if is_pdf:
        rendered_png = _render_pdf_first_page_png(file_bytes)
        if rendered_png is not None:
            image_bytes = rendered_png
            image_mime = "image/png"

    if not groq_key and not gemini_key and not ollama_url:
        return PrescriptionExtractionResult(
            doctor_name="Manual Verification Needed",
            clinic_name="Uploaded Document Saved",
            clinic_phone="",
            regimens=[],
            extraction_source="key_not_set",
            notice=(
                "Automatic image reading is not set up here — your prescription document was saved "
                "safely. Please add or confirm the medicines below before activating your daily schedule."
            ),
        )

    last_error: Exception | None = None
    if groq_key and image_mime.startswith("image/"):
        try:
            return await _extract_with_groq_vision(image_bytes, image_mime, groq_key)
        except Exception as exc:
            last_error = exc

    if gemini_key:
        try:
            mime = content_type or ("application/pdf" if is_pdf else "image/png")
            return await _extract_with_gemini(file_bytes, mime, gemini_key)
        except Exception as exc:
            last_error = exc

    if ollama_url and image_mime.startswith("image/"):
        try:
            return await _extract_with_ollama(image_bytes, ollama_url, settings.ollama_model)
        except Exception as exc:
            last_error = exc

    err_name = type(last_error).__name__ if last_error else "UnsupportedFormat"
    return PrescriptionExtractionResult(
        doctor_name="Manual Review Needed",
        clinic_name="Uploaded Document Saved",
        clinic_phone="",
        regimens=[],
        extraction_source="vision_fallback",
        notice=f"AI vision parsing unavailable ({err_name}). Document saved safely—add medicines manually.",
    )
