"""Multi-stage CareRx Handwriting OCR + Indian Prescription Parser (Llama 4 Vision / Gemini / PyMuPDF / RapidFuzz)."""

import base64
import io
import json
import logging
import re
from dataclasses import dataclass

import httpx
import pymupdf
from rapidfuzz import fuzz

from app.core.config import Settings
from app.data.knowledge_base import (
    format_pmbi_note,
    load_pmbi_catalog,
    lookup_pmbi_jan_aushadhi_note,
)
from app.modules.caresafe.rules import normalize_medicine

logger = logging.getLogger(__name__)

GROQ_VISION_MODELS: tuple[str, ...] = (
    "qwen/qwen3.8-27b",
    "meta-llama/llama-4-scout-17b-16e-instruct",
    "meta-llama/llama-4-maverick-17b-128e-instruct",
)

GEMINI_VISION_MODELS: tuple[str, ...] = (
    "gemini-2.5-flash",
    "gemini-2.0-flash",
)

RX_EXTRACTION_PROMPT = (
    "You are an expert Indian clinical pharmacist reading a handwritten or printed medical prescription.\n"
    "Step 1: Carefully transcribe all visible handwritten/printed lines into `raw_ocr_text`.\n"
    "Step 2: Extract every prescribed medicine into strict JSON:\n"
    "{\n"
    '  "doctor_name": string,\n'
    '  "clinic_name": string,\n'
    '  "clinic_phone": string,\n'
    '  "raw_ocr_text": string,\n'
    '  "regimens": [\n'
    "    {\n"
    '      "brand_name": string,\n'
    '      "salts": [string],\n'
    '      "strength": string,\n'
    '      "frequency_notation": string,\n'
    '      "course_type": "fixed_duration" | "ongoing" | "as_needed_sos",\n'
    '      "schedule_slots": ["morning" | "afternoon" | "night" | "sos"],\n'
    '      "timing_instruction": "Before food" | "After food" | "At bedtime",\n'
    '      "duration_days": integer | null,\n'
    '      "uncertain_fields": [string]\n'
    "    }\n"
    "  ]\n"
    "}\n"
    "Rules for Indian doctor shorthand:\n"
    "- `1-0-1`, `BD`, `BID` -> schedule_slots [\"morning\", \"night\"]\n"
    "- `1-1-1`, `TDS`, `TID` -> schedule_slots [\"morning\", \"afternoon\", \"night\"]\n"
    "- `1-0-0`, `OD` -> schedule_slots [\"morning\"]\n"
    "- `0-0-1`, `HS` -> schedule_slots [\"night\"], timing_instruction \"At bedtime\"\n"
    "- `SOS`, `PRN` -> course_type \"as_needed_sos\", schedule_slots [\"sos\"]\n"
    "- `BBF`, `AC`, `empty stomach` -> timing_instruction \"Before food\"; `PC`, `after meal` -> \"After food\"\n"
    "- `x 5d`, `/5`, `5 days` -> duration_days 5; `1 wk` -> 7\n"
    "Never invent unreadable brand names; if duration is missing on non-ongoing meds, add \"duration_days\" to uncertain_fields."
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
    """Extraction output preserving raw OCR transcript, provenance, and zero-key notices."""

    doctor_name: str
    clinic_name: str
    clinic_phone: str
    regimens: list[ExtractedRegimenDraft]
    extraction_source: str
    notice: str | None = None
    raw_ocr_text: str = ""


def _preprocess_rx_image(image_bytes: bytes) -> tuple[bytes, str]:
    """Normalize phone photo rotation, upscale small scans, and boost ink contrast for OCR."""
    try:
        from PIL import Image, ImageEnhance, ImageOps

        with Image.open(io.BytesIO(image_bytes)) as img:
            img = ImageOps.exif_transpose(img)
            if img.mode != "RGB":
                img = img.convert("RGB")
            w, h = img.size
            if max(w, h) < 1200 and max(w, h) > 0:
                scale = min(2.0, 1400.0 / max(w, h))
                img = img.resize((int(w * scale), int(h * scale)), Image.Resampling.LANCZOS)
            elif max(w, h) > 2200:
                scale = 2000.0 / max(w, h)
                img = img.resize((int(w * scale), int(h * scale)), Image.Resampling.LANCZOS)

            img = ImageOps.autocontrast(img, cutoff=1)
            img = ImageEnhance.Contrast(img).enhance(1.35)
            img = ImageEnhance.Sharpness(img).enhance(1.4)

            buf = io.BytesIO()
            img.save(buf, format="PNG", optimize=True)
            png_bytes = buf.getvalue()
            if len(png_bytes) > 3_500_000:
                jpg_buf = io.BytesIO()
                img.save(jpg_buf, format="JPEG", quality=88)
                return jpg_buf.getvalue(), "image/jpeg"
            return png_bytes, "image/png"
    except Exception:
        return image_bytes, "image/png"


def _extract_pdf_text(file_bytes: bytes) -> str:
    """Extract embedded text from digital PDFs using PyMuPDF."""
    try:
        doc = pymupdf.open(stream=file_bytes, filetype="pdf")
        return "\n".join(page.get_text("text") for page in doc).strip()
    except Exception:
        return ""


def _render_pdf_first_page_png(file_bytes: bytes) -> bytes | None:
    """Render first page of a scanned PDF at 220 DPI PNG for vision OCR models."""
    try:
        doc = pymupdf.open(stream=file_bytes, filetype="pdf")
        if len(doc) == 0:
            return None
        return doc[0].get_pixmap(dpi=220).tobytes("png")
    except Exception:
        return None


def _parse_json_payload(raw_text: str) -> dict[str, object]:
    """Strip reasoning tags/markdown fences and parse JSON object cleanly."""
    cleaned = re.sub(r"<think>.*?</think>", "", raw_text, flags=re.DOTALL).strip()
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", cleaned, flags=re.IGNORECASE | re.DOTALL).strip()
    match = re.search(r"\{.*\}", cleaned, re.DOTALL)
    return dict(json.loads(match.group(0) if match else cleaned))


def parse_indian_schedule_shorthand(text: str) -> tuple[list[str], str, str, int | None]:
    """Decode Indian prescription shorthand (1-0-1, BD, TDS, HS, BBF, PC, x5d)."""
    lowered = text.lower()
    is_sos = bool(re.search(r"\b(sos|prn|as\s+needed|when\s+needed)\b", lowered))
    if is_sos:
        slots: list[str] = ["sos"]
        course_type = "as_needed_sos"
    elif re.search(r"1\s*-\s*1\s*-\s*1|\b(tds|tid|thrice)\b", lowered):
        slots = ["morning", "afternoon", "night"]
        course_type = "fixed_duration"
    elif re.search(r"1\s*-\s*0\s*-\s*1|\b(bd|bid|twice)\b", lowered):
        slots = ["morning", "night"]
        course_type = "fixed_duration"
    elif re.search(r"0\s*-\s*0\s*-\s*1|\b(hs|bedtime|night\s*only|raat)\b", lowered):
        slots = ["night"]
        course_type = "fixed_duration"
    elif re.search(r"0\s*-\s*1\s*-\s*0|\b(afternoon|dopahar)\b", lowered):
        slots = ["afternoon"]
        course_type = "fixed_duration"
    elif re.search(r"1\s*-\s*0\s*-\s*0|\b(od|once\s+daily|morning|subah)\b", lowered):
        slots = ["morning"]
        course_type = "fixed_duration"
    else:
        slots = []
        course_type = "fixed_duration"

    if re.search(r"\b(ongoing|daily|continue|lifelong|chronic|regular)\b", lowered) and not is_sos:
        course_type = "ongoing"

    if re.search(r"\b(bbf|ac|before\s+food|before\s+meal|empty\s+stomach|khali\s+pet)\b", lowered):
        timing = "Before food"
    elif "hs" in re.findall(r"[a-z]+", lowered) or "bedtime" in lowered:
        timing = "At bedtime"
    else:
        timing = "After food"

    duration_days: int | None = None
    wk_match = re.search(r"(\d+)\s*(?:week|weeks|wk|wks)\b", lowered)
    day_match = re.search(r"(?:x\s*|for\s*|/\s*)?(\d+)\s*(?:day|days|d\b)", lowered)
    slash_match = re.search(r"(?:x|for)\s*(\d+)\s*/\s*5\b|(\d+)\s*/\s*7\b", lowered)
    if wk_match:
        duration_days = max(1, min(365, int(wk_match.group(1)) * 7))
    elif day_match:
        duration_days = max(1, min(365, int(day_match.group(1))))
    elif slash_match:
        raw_num = slash_match.group(1) or slash_match.group(2)
        if raw_num:
            duration_days = max(1, min(365, int(raw_num)))

    return slots, timing, course_type, duration_days


def _resolve_medicine_name(
    raw_name: str,
    learned_lexicon: dict[str, str] | None = None,
) -> tuple[str, list[str], str, str, str]:
    """Resolve raw/handwritten medicine string via learned lexicon -> curated catalog -> PMBI fuzzy match."""
    clean = raw_name.strip()
    if learned_lexicon:
        lex_key = re.sub(r"[^a-z0-9]+", " ", clean.lower()).strip()
        if lex_key in learned_lexicon:
            clean = learned_lexicon[lex_key]
        else:
            best_lex_target: str | None = None
            best_lex_score = 0.0
            for k, v in learned_lexicon.items():
                sc = fuzz.ratio(lex_key, k)
                if sc > best_lex_score:
                    best_lex_score = sc
                    best_lex_target = v
            if best_lex_target and best_lex_score >= 88.0:
                clean = best_lex_target

    hit = normalize_medicine(clean)
    if hit is not None:
        return (
            hit.canonical_brand,
            list(hit.salts),
            hit.purpose_en,
            hit.purpose_hi,
            hit.jan_aushadhi_note,
        )

    # Fuzzy match against the full 2,453-item PMBI catalog (handles handwritten OCR typos!)
    clean_alpha = re.sub(r"^(tab\.?|cap\.?|syp\.?|inj\.?|drp\.?)\s+", "", clean, flags=re.IGNORECASE).strip()
    pmbi_note = lookup_pmbi_jan_aushadhi_note(clean_alpha or clean)
    salts: list[str] = []
    if not pmbi_note and len(clean_alpha) >= 4:
        best_pmbi: dict[str, object] | None = None
        best_pmbi_score = 0.0
        lowered = clean_alpha.lower()
        for row in load_pmbi_catalog():
            pname = str(row.get("name") or "").lower()
            sc = fuzz.token_set_ratio(lowered, pname)
            if sc > best_pmbi_score:
                best_pmbi_score = sc
                best_pmbi = row
        if best_pmbi is not None and best_pmbi_score >= 82.0:
            pmbi_note = format_pmbi_note(best_pmbi)
            generic_head = re.split(r"\b(?:tablets?|capsules?|syrup|injection|ip)\b", str(best_pmbi.get("name") or ""), flags=re.IGNORECASE)[0].strip()
            if generic_head:
                salts = [generic_head.lower()]

    if not salts:
        salts = [clean_alpha.lower() or clean.lower()]

    return (
        clean_alpha or clean,
        salts,
        "Review extracted medicine purpose with pharmacist/doctor.",
        "Nikali gayi dawai aur dose pharmacist/doctor se verify karein.",
        pmbi_note,
    )


def _extract_strength(text: str) -> str:
    match = re.search(r"\b(\d+(?:\.\d+)?\s*(?:mg|mcg|g|ml|iu))\b", text, re.IGNORECASE)
    return match.group(1) if match else ""


def _parse_text_deterministically(
    raw_text: str,
    learned_lexicon: dict[str, str] | None = None,
) -> list[ExtractedRegimenDraft]:
    """Parse structured medicine lines from PDF/OCR text using shorthand + PMBI/brand matching."""
    drafts: list[ExtractedRegimenDraft] = []
    seen_brands: set[str] = set()
    for raw_line in raw_text.splitlines():
        line = raw_line.strip()
        if len(line) < 3:
            continue
        brand_candidate = re.sub(
            r"^(?:tab\.?|cap\.?|syp\.?|inj\.?|rx|[-*\d.)]+)\s*",
            "",
            line,
            flags=re.IGNORECASE,
        ).strip()
        catalog_hit = normalize_medicine(brand_candidate)
        if catalog_hit is None and learned_lexicon:
            lex_norm = re.sub(r"[^a-z0-9]+", " ", brand_candidate.lower()).strip()
            for k, v in learned_lexicon.items():
                if k in lex_norm:
                    catalog_hit = normalize_medicine(v)
                    break

        pmbi_note = ""
        resolved_brand = ""
        salts: list[str] = []
        purpose_en = "Prescribed medicine extracted from text (verify before activating)."
        purpose_hi = "Parchi se nikali gayi dawai (activate karne se pehle verify karein)."

        if catalog_hit is not None:
            resolved_brand = catalog_hit.canonical_brand
            salts = list(catalog_hit.salts)
            purpose_en = catalog_hit.purpose_en
            purpose_hi = catalog_hit.purpose_hi
            pmbi_note = catalog_hit.jan_aushadhi_note
        else:
            # Check explicit medicine prefix lines (`Tab. <Name>`) against PMBI catalog
            if re.match(r"^(?:tab|cap|syp|inj)\b", line, re.IGNORECASE):
                head = re.split(r"\b\d+(?:\.\d+)?\s*(?:mg|mcg|g|ml)\b|1-[01]-[01]|\b(od|bd|tds|hs|sos)\b", brand_candidate, flags=re.IGNORECASE)[0].strip()
                if len(head) >= 3:
                    b, s, pe, ph, pn = _resolve_medicine_name(head, learned_lexicon)
                    if pn or s:
                        resolved_brand, salts, purpose_en, purpose_hi, pmbi_note = b, s, pe, ph, pn

        if not resolved_brand or resolved_brand.lower() in seen_brands:
            continue
        seen_brands.add(resolved_brand.lower())

        slots, timing, course_type, duration_days = parse_indian_schedule_shorthand(line)
        uncertain_fields: list[str] = []
        if course_type != "as_needed_sos" and not slots:
            slots = ["morning"]
            uncertain_fields.append("schedule_slots")
        if course_type == "fixed_duration" and duration_days is None:
            uncertain_fields.append("duration_days")

        drafts.append(
            ExtractedRegimenDraft(
                brand_name=resolved_brand,
                salts=salts,
                strength=_extract_strength(line),
                purpose_en=purpose_en,
                purpose_hi=purpose_hi,
                course_type=course_type,
                schedule_slots=["sos"] if course_type == "as_needed_sos" else slots,
                timing_instruction=timing,
                duration_days=duration_days,
                confidence_status="uncertain" if uncertain_fields else "high",
                uncertain_fields=uncertain_fields,
                jan_aushadhi_note=pmbi_note,
            )
        )
    return drafts


def _enrich_raw_items(
    raw_items: list[dict[str, object]],
    learned_lexicon: dict[str, str] | None = None,
) -> list[ExtractedRegimenDraft]:
    """Normalize vision-extracted items with Indian shorthand rules, learned lexicon & PMBI lookup."""
    results: list[ExtractedRegimenDraft] = []
    for item in raw_items:
        raw_brand = str(item.get("brand_name") or "").strip()
        if not raw_brand:
            continue
        resolved_brand, salts, purpose_en, purpose_hi, pmbi_note = _resolve_medicine_name(
            raw_brand, learned_lexicon
        )
        explicit_salts = [str(s).strip().lower() for s in (item.get("salts") or []) if str(s).strip()]
        if explicit_salts and salts == [raw_brand.lower()]:
            salts = explicit_salts

        freq_text = " ".join(
            str(x)
            for x in [
                item.get("frequency_notation") or "",
                item.get("timing_instruction") or "",
                item.get("course_type") or "",
            ]
        )
        parsed_slots, parsed_timing, parsed_course, parsed_days = parse_indian_schedule_shorthand(freq_text)

        course_type = str(item.get("course_type") or parsed_course or "fixed_duration")
        if course_type not in {"fixed_duration", "ongoing", "as_needed_sos"}:
            course_type = parsed_course

        raw_slots = [str(s).strip().lower() for s in (item.get("schedule_slots") or []) if str(s).strip()]
        slots = [s for s in raw_slots if s in {"morning", "afternoon", "night", "sos"}] or parsed_slots
        if course_type == "as_needed_sos":
            slots = ["sos"]
        elif not slots:
            slots = ["morning"]

        duration_val = item.get("duration_days")
        duration_days = (
            int(duration_val)
            if isinstance(duration_val, (int, float)) and int(duration_val) > 0
            else parsed_days
        )
        if course_type != "fixed_duration":
            duration_days = None if course_type == "as_needed_sos" else duration_days

        uncertain_fields = [str(f) for f in (item.get("uncertain_fields") or []) if str(f).strip()]
        if course_type == "fixed_duration" and duration_days is None and "duration_days" not in uncertain_fields:
            uncertain_fields.append("duration_days")

        timing = str(item.get("timing_instruction") or parsed_timing or "After food").strip()
        if timing.lower() in {"bbf", "ac", "before meal", "empty stomach"}:
            timing = "Before food"
        elif timing.lower() in {"pc", "after meal"}:
            timing = "After food"
        elif timing.lower() in {"hs", "bedtime"}:
            timing = "At bedtime"

        results.append(
            ExtractedRegimenDraft(
                brand_name=resolved_brand,
                salts=salts,
                strength=str(item.get("strength") or _extract_strength(raw_brand)).strip(),
                purpose_en=purpose_en if purpose_en else str(item.get("purpose_en") or "Review with pharmacist."),
                purpose_hi=purpose_hi if purpose_hi else str(item.get("purpose_hi") or "Pharmacist se verify karein."),
                course_type=course_type,
                schedule_slots=slots,
                timing_instruction=timing,
                duration_days=duration_days,
                confidence_status="uncertain" if uncertain_fields else "high",
                uncertain_fields=uncertain_fields,
                jan_aushadhi_note=pmbi_note,
            )
        )
    return results


def _build_ai_result(
    parsed: dict[str, object],
    source: str,
    learned_lexicon: dict[str, str] | None = None,
) -> PrescriptionExtractionResult:
    """Convert parsed JSON dictionary from any vision model into a pending draft + raw OCR fallback."""
    raw_ocr_text = str(parsed.get("raw_ocr_text") or "").strip()
    raw_regimens = parsed.get("regimens")
    items = [x for x in raw_regimens if isinstance(x, dict)] if isinstance(raw_regimens, list) else []
    drafts = _enrich_raw_items(items, learned_lexicon)

    if not drafts and raw_ocr_text:
        drafts = _parse_text_deterministically(raw_ocr_text, learned_lexicon)

    return PrescriptionExtractionResult(
        doctor_name=str(parsed.get("doctor_name") or "Verify Doctor Name")[:120],
        clinic_name=str(parsed.get("clinic_name") or "Uploaded Clinic")[:160],
        clinic_phone=str(parsed.get("clinic_phone") or "")[:40],
        regimens=drafts,
        extraction_source=source,
        raw_ocr_text=raw_ocr_text,
        notice=(
            f"Extracted {len(drafts)} medicine(s) from prescription handwriting. "
            "Review any highlighted fields & click Verify & Activate Schedule."
            if drafts
            else "Image read, but no clear medicine line matched. Add manually below so CareRakho learns this prescription style."
        ),
    )


async def _post_json_completion(
    url: str,
    *,
    json_body: dict[str, object],
    headers: dict[str, str] | None = None,
    params: dict[str, str] | None = None,
    timeout: float = 35.0,
) -> dict[str, object]:
    """Post a multimodal extraction payload and return parsed JSON response."""
    async with httpx.AsyncClient(timeout=timeout) as client:
        resp = await client.post(url, headers=headers, params=params, json=json_body)
        resp.raise_for_status()
        return dict(resp.json())


async def _discover_groq_vision_models(api_key: str) -> list[str]:
    """Fetch active Groq models that support vision/multimodal inputs as dynamic fallback."""
    try:
        async with httpx.AsyncClient(timeout=8.0) as client:
            resp = await client.get(
                "https://api.groq.com/openai/v1/models",
                headers={"Authorization": f"Bearer {api_key}"},
            )
            if not resp.is_success:
                return []
            ids = [str(m.get("id") or "") for m in (resp.json().get("data") or []) if isinstance(m, dict)]
            candidates = [
                mid
                for mid in ids
                if any(tok in mid.lower() for tok in ("vision", "qwen3.8", "qwen2.5-vl", "qwen-vl", "llama-4", "pixtral"))
            ]
            return candidates
    except Exception:
        return []


async def _extract_with_groq_vision(
    image_bytes: bytes,
    image_mime: str,
    api_key: str,
    learned_lexicon: dict[str, str] | None = None,
) -> PrescriptionExtractionResult:
    """Extract prescription JSON using Groq multimodal vision with dynamic model + format fallback."""
    encoded = base64.b64encode(image_bytes).decode("ascii")
    tried: set[str] = set()
    models_to_try: list[str] = list(GROQ_VISION_MODELS)
    discovered_loaded = False
    last_exc: Exception | None = None
    last_detail = ""

    idx = 0
    while idx < len(models_to_try):
        model_id = models_to_try[idx]
        idx += 1
        if model_id in tried:
            continue
        tried.add(model_id)

        for use_json_mode in (True, False):
            payload: dict[str, object] = {
                "model": model_id,
                "temperature": 0,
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
            }
            if use_json_mode:
                payload["response_format"] = {"type": "json_object"}
            try:
                data = await _post_json_completion(
                    "https://api.groq.com/openai/v1/chat/completions",
                    headers={"Authorization": f"Bearer {api_key}"},
                    json_body=payload,
                )
                raw_text = data["choices"][0]["message"]["content"]
                tag = f"groq_vision:{model_id}"
                return _build_ai_result(_parse_json_payload(raw_text), tag, learned_lexicon)
            except httpx.HTTPStatusError as exc:
                last_exc = exc
                last_detail = f"{model_id} -> {exc.response.status_code}: {exc.response.text[:140]}"
                logger.warning("Groq Vision HTTP error (%s)", last_detail)
                if exc.response.status_code == 400 and use_json_mode:
                    continue
                if not discovered_loaded:
                    discovered_loaded = True
                    for extra in await _discover_groq_vision_models(api_key):
                        if extra not in tried and extra not in models_to_try:
                            models_to_try.append(extra)
                break
            except Exception as exc:
                last_exc = exc
                last_detail = f"{model_id} -> {type(exc).__name__}: {exc}"
                logger.warning("Groq Vision error (%s)", last_detail)
                break

    raise RuntimeError(last_detail) from last_exc


async def _extract_with_gemini(
    file_bytes: bytes,
    mime: str,
    api_key: str,
    learned_lexicon: dict[str, str] | None = None,
) -> PrescriptionExtractionResult:
    """Extract prescription JSON using Gemini 2.5/2.0 Flash multimodal endpoint."""
    encoded = base64.b64encode(file_bytes).decode("ascii")
    last_exc: Exception | None = None
    for model_id in GEMINI_VISION_MODELS:
        try:
            data = await _post_json_completion(
                f"https://generativelanguage.googleapis.com/v1beta/models/{model_id}:generateContent",
                params={"key": api_key},
                json_body={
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
            raw_text = data["candidates"][0]["content"]["parts"][0]["text"]
            return _build_ai_result(_parse_json_payload(raw_text), "gemini_flash_vision", learned_lexicon)
        except Exception as exc:
            logger.warning("Gemini model %s failed: %s", model_id, exc)
            last_exc = exc
    assert last_exc is not None
    raise last_exc


async def _extract_with_ollama(
    image_bytes: bytes,
    base_url: str,
    model_name: str,
    learned_lexicon: dict[str, str] | None = None,
) -> PrescriptionExtractionResult:
    """Extract prescription JSON using a local Ollama multimodal model."""
    encoded = base64.b64encode(image_bytes).decode("ascii")
    data = await _post_json_completion(
        f"{base_url.rstrip('/')}/api/chat",
        timeout=45.0,
        json_body={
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
    raw_text = data["message"]["content"]
    return _build_ai_result(_parse_json_payload(raw_text), "ollama_local_vision", learned_lexicon)


async def extract_prescription_content(
    file_bytes: bytes,
    filename: str,
    content_type: str,
    settings: Settings,
    learned_lexicon: dict[str, str] | None = None,
) -> PrescriptionExtractionResult:
    """Extract prescription structure cleanly with PDF, preprocessing, Groq Llama 4 Vision, Gemini, Ollama, and fallback."""
    is_pdf = content_type == "application/pdf" or filename.lower().endswith(".pdf")
    if is_pdf:
        pdf_text = _extract_pdf_text(file_bytes)
        if pdf_text:
            parsed_drafts = _parse_text_deterministically(pdf_text, learned_lexicon)
            if parsed_drafts:
                return PrescriptionExtractionResult(
                    doctor_name="Extracted from PDF (Verify Name)",
                    clinic_name="Uploaded Clinic Document",
                    clinic_phone="",
                    regimens=parsed_drafts,
                    extraction_source="pymupdf_deterministic",
                    raw_ocr_text=pdf_text,
                    notice=f"Digital PDF parsed locally ({len(parsed_drafts)} medicine(s) extracted). Review highlighted fields & click Verify & Activate.",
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

    if image_mime.startswith("image/") or filename.lower().endswith((".png", ".jpg", ".jpeg", ".webp", ".bmp")):
        image_bytes, image_mime = _preprocess_rx_image(image_bytes)

    if not groq_key and not gemini_key and not ollama_url:
        return PrescriptionExtractionResult(
            doctor_name="Manual Verification Needed",
            clinic_name="Uploaded Document Saved",
            clinic_phone="",
            regimens=[],
            extraction_source="key_not_set",
            notice=(
                "Automatic handwriting image reading is not set up here (set GROQ_API_KEY or GEMINI_API_KEY) — your "
                "prescription was saved safely. Add medicines below so CareRakho captures them for your schedule and training dataset."
            ),
        )

    last_error: Exception | None = None
    if groq_key and image_mime.startswith("image/"):
        try:
            return await _extract_with_groq_vision(image_bytes, image_mime, groq_key, learned_lexicon)
        except Exception as exc:
            last_error = exc

    if gemini_key:
        try:
            mime = image_mime if image_mime.startswith("image/") else "application/pdf"
            payload_bytes = image_bytes if image_mime.startswith("image/") else file_bytes
            return await _extract_with_gemini(payload_bytes, mime, gemini_key, learned_lexicon)
        except Exception as exc:
            last_error = exc

    if ollama_url and image_mime.startswith("image/"):
        try:
            return await _extract_with_ollama(
                image_bytes, ollama_url, settings.ollama_model, learned_lexicon
            )
        except Exception as exc:
            last_error = exc

    err_name = str(last_error)[:180] if last_error else "UnsupportedFormat"
    return PrescriptionExtractionResult(
        doctor_name="Manual Review Needed",
        clinic_name="Uploaded Document Saved",
        clinic_phone="",
        regimens=[],
        extraction_source="vision_fallback",
        notice=f"AI vision parsing unavailable ({err_name}). Document saved safely—add medicines manually.",
    )
