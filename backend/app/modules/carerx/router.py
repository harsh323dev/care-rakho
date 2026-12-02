"""CareRx prescription upload, synthetic sample loader, and verification gate routes."""

import hashlib
import json
import re
from datetime import UTC, date, datetime
from uuid import uuid4

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    Request,
    Response,
    UploadFile,
)
from pydantic import BaseModel
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import record_audit_log
from app.core.config import Settings, get_settings
from app.core.database import get_db
from app.core.security import (
    ALLOWED_RX_EXTENSIONS,
    ALLOWED_RX_MIME_PREFIXES,
    MAX_RX_UPLOAD_BYTES,
    resolve_actor_user_id,
    sanitize_and_validate_upload,
)
from app.data.knowledge_base import (
    load_pmbi_catalog,
    lookup_pmbi_jan_aushadhi_note,
    search_pmbi_catalog,
)
from app.db.models import (
    AppSetting,
    CareCircleMembership,
    Document,
    DoseEvent,
    MedicationRegimen,
    PatientAllergy,
    Prescription,
    RxTrainingSample,
    SafetyAlert,
)
from app.modules.carecircle.permissions import assert_profile_access
from app.modules.carerx.adapters import (
    GROQ_VISION_MODELS,
    RX_EXTRACTION_PROMPT,
    ExtractedRegimenDraft,
    extract_prescription_content,
)
from app.modules.carerx.rules import (
    RegimenVerificationInput,
    calculate_course_quantity,
    validate_regimens_for_verification,
)
from app.modules.caresafe.rules import (
    RegimenSafetyInput,
    evaluate_prescription_safety,
    normalize_medicine,
)

router = APIRouter(prefix="/api/v1", tags=["carerx"])

SLOT_TIME_DEFAULTS = {
    "morning": "08:00 AM",
    "afternoon": "01:30 PM",
    "night": "09:00 PM",
    "sos": "As Needed",
}

SLOT_HHMM_DEFAULTS = {
    "morning": "08:00",
    "afternoon": "13:30",
    "night": "21:00",
}


def _format_reminder_label(raw_hhmm: str | None, slot: str) -> str:
    """Convert 24h HH:MM time (or existing AM/PM label) into a display reminder label."""
    if slot == "sos":
        return "As Needed"
    clean = (raw_hhmm or "").strip()
    if len(clean) == 5 and clean[2] == ":":
        try:
            hh, mm = int(clean[:2]), int(clean[3:])
            if 0 <= hh <= 23 and 0 <= mm <= 59:
                suffix = "AM" if hh < 12 else "PM"
                h12 = hh % 12 or 12
                return f"{h12:02d}:{mm:02d} {suffix}"
        except ValueError:
            pass
    return SLOT_TIME_DEFAULTS.get(slot, "09:00 AM")


async def _save_regimen_time_setting(db: AsyncSession, regimen_id: str, hhmm: str | None) -> None:
    key = f"regimen_time:{regimen_id}"
    clean = (hhmm or "").strip()
    existing = await db.get(AppSetting, key)
    if not clean:
        if existing is not None:
            await db.delete(existing)
        return
    if existing is None:
        db.add(AppSetting(key=key, value=clean, updated_at=datetime.now(UTC)))
    else:
        existing.value = clean
        existing.updated_at = datetime.now(UTC)


class RegimenEditInput(BaseModel):
    """Confirmed or edited regimen values submitted during human verification."""

    regimen_id: str | None = None
    brand_name: str
    strength: str = ""
    course_type: str = "fixed_duration"
    schedule_slots: list[str]
    timing_instruction: str = "After food"
    duration_days: int | None = None
    reminder_time: str | None = None
    include: bool = True
    confirmed_accurate: bool = True


class UpdateRegimenRequest(BaseModel):
    """Update an existing medicine's details, schedule slots, or custom reminder time."""

    actor_user_id: str
    brand_name: str
    strength: str = ""
    course_type: str = "fixed_duration"
    schedule_slots: list[str] = ["morning"]
    timing_instruction: str = "After food"
    duration_days: int | None = None
    reminder_time: str | None = None


class VerifyPrescriptionRequest(BaseModel):
    """Payload confirming reviewed prescription fields before activating schedules."""

    actor_user_id: str
    doctor_name: str | None = None
    clinic_name: str | None = None
    clinic_phone: str | None = None
    regimens: list[RegimenEditInput]


class SamplePrescriptionRequest(BaseModel):
    """Request to load a built-in synthetic prescription scenario for testing."""

    actor_user_id: str
    scenario: str = "allergy_conflict"  # allergy_conflict | duplicate_paracetamol


class ManualRegimenInput(BaseModel):
    """Single medicine entered manually by a patient or caregiver."""

    brand_name: str
    strength: str = ""
    course_type: str = "fixed_duration"
    schedule_slots: list[str] = ["morning"]
    timing_instruction: str = "After food"
    duration_days: int | None = 5
    reminder_time: str | None = None


class ManualPrescriptionRequest(BaseModel):
    """Create a pending prescription directly from user-entered medicines."""

    actor_user_id: str
    doctor_name: str = "Self / Family Doctor"
    clinic_name: str = "Manual Entry"
    clinic_phone: str = ""
    regimens: list[ManualRegimenInput]


@router.get("/profiles/{care_profile_id}/prescriptions")
async def list_prescriptions(
    care_profile_id: str,
    actor_user_id: str = Query(...),
    db: AsyncSession = Depends(get_db),
) -> dict[str, object]:
    """List prescriptions, regimens, and deterministic pre-verification CareSafe previews."""
    profile = await assert_profile_access(
        db, actor_user_id, care_profile_id, required_permission="can_view_adherence"
    )

    can_view_docs = profile.owner_user_id == actor_user_id
    if not can_view_docs:
        membership = await db.scalar(
            select(CareCircleMembership).where(
                CareCircleMembership.care_profile_id == care_profile_id,
                CareCircleMembership.caregiver_user_id == actor_user_id,
                CareCircleMembership.status == "active",
            )
        )
        can_view_docs = bool(membership and membership.can_view_documents)

    prescriptions = list(
        (
            await db.scalars(
                select(Prescription)
                .where(Prescription.care_profile_id == care_profile_id)
                .order_by(Prescription.created_at.desc())
            )
        ).all()
    )
    all_regimens = list(
        (
            await db.scalars(
                select(MedicationRegimen).where(
                    MedicationRegimen.care_profile_id == care_profile_id
                )
            )
        ).all()
    )
    allergies = list(
        (
            await db.scalars(
                select(PatientAllergy).where(
                    PatientAllergy.care_profile_id == care_profile_id
                )
            )
        ).all()
    )
    allergy_salts = [a.normalized_salt for a in allergies]
    active_safety_inputs = [
        RegimenSafetyInput(
            brand_name=r.brand_name,
            salts=tuple(r.normalized_salts_json),
        )
        for r in all_regimens
        if r.is_active
    ]

    reg_ids = [r.id for r in all_regimens]
    reminder_map: dict[str, str] = {}
    if reg_ids:
        setting_rows = list(
            (
                await db.scalars(
                    select(AppSetting).where(
                        AppSetting.key.in_([f"regimen_time:{rid}" for rid in reg_ids])
                    )
                )
            ).all()
        )
        for row in setting_rows:
            rid = row.key.removeprefix("regimen_time:")
            if row.value:
                reminder_map[rid] = row.value

    regimens_by_rx: dict[str, list[MedicationRegimen]] = {}
    for r in all_regimens:
        regimens_by_rx.setdefault(r.prescription_id, []).append(r)

    items: list[dict[str, object]] = []
    for rx in prescriptions:
        rx_regs = regimens_by_rx.get(rx.id, [])
        preview_findings = []
        if rx.verification_status == "pending_verification":
            candidate_inputs = [
                RegimenSafetyInput(
                    brand_name=r.brand_name,
                    salts=tuple(r.normalized_salts_json),
                )
                for r in rx_regs
            ]
            findings = evaluate_prescription_safety(
                candidate_inputs, active_safety_inputs, allergy_salts
            )
            preview_findings = [
                {
                    "alert_type": f.alert_type,
                    "severity": f.severity,
                    "title": f.title,
                    "message_en": f.message_en,
                    "message_hi": f.message_hi,
                    "source_citation": f.source_citation,
                }
                for f in findings
            ]

        items.append(
            {
                "id": rx.id,
                "reference_code": rx.reference_code,
                "doctor_name": rx.doctor_name,
                "clinic_name": rx.clinic_name,
                "clinic_phone": rx.clinic_phone,
                "prescribed_date": rx.prescribed_date.isoformat(),
                "verification_status": rx.verification_status,
                "extraction_source": rx.extraction_source,
                "notes": rx.notes,
                "document_accessible": can_view_docs and rx.document_id is not None,
                "safety_preview": preview_findings,
                "regimens": [
                    {
                        "id": r.id,
                        "brand_name": r.brand_name,
                        "salts": r.normalized_salts_json,
                        "strength": r.strength,
                        "purpose_en": r.purpose_en,
                        "purpose_hi": r.purpose_hi,
                        "course_type": r.course_type,
                        "schedule_slots": r.schedule_slots_json,
                        "timing_instruction": r.timing_instruction,
                        "duration_days": r.duration_days,
                        "reminder_time": reminder_map.get(
                            r.id,
                            SLOT_HHMM_DEFAULTS.get(
                                (r.schedule_slots_json[0] if r.schedule_slots_json else "morning"),
                                "08:00",
                            ),
                        ),
                        "calculated_total_units": r.calculated_total_units,
                        "confidence_status": r.confidence_status,
                        "uncertain_fields": r.uncertain_fields_json,
                        "jan_aushadhi_note": r.jan_aushadhi_note,
                        "is_active": r.is_active,
                    }
                    for r in rx_regs
                ],
            }
        )

    return {
        "care_profile_id": care_profile_id,
        "can_view_documents": can_view_docs,
        "prescriptions": items,
    }


async def _create_pending_rx_from_drafts(
    db: AsyncSession,
    *,
    care_profile_id: str,
    actor_user_id: str,
    document_id: str | None,
    doctor_name: str,
    clinic_name: str,
    clinic_phone: str,
    extraction_source: str,
    notes: str,
    drafts: list[ExtractedRegimenDraft],
) -> Prescription:
    rx = Prescription(
        care_profile_id=care_profile_id,
        document_id=document_id,
        reference_code=f"RX-{str(uuid4())[:4].upper()}",
        doctor_name=doctor_name,
        clinic_name=clinic_name,
        clinic_phone=clinic_phone,
        prescribed_date=date.today(),
        verification_status="pending_verification",
        extraction_source=extraction_source,
        notes=notes,
    )
    db.add(rx)
    await db.flush()

    for d in drafts:
        qty = calculate_course_quantity(d.course_type, d.schedule_slots, d.duration_days)
        db.add(
            MedicationRegimen(
                prescription_id=rx.id,
                care_profile_id=care_profile_id,
                brand_name=d.brand_name,
                normalized_salts_json=d.salts,
                strength=d.strength,
                purpose_en=d.purpose_en,
                purpose_hi=d.purpose_hi,
                course_type=d.course_type,
                schedule_slots_json=d.schedule_slots,
                timing_instruction=d.timing_instruction,
                duration_days=d.duration_days,
                calculated_total_units=qty,
                remaining_units=qty,
                confidence_status=d.confidence_status,
                uncertain_fields_json=d.uncertain_fields,
                jan_aushadhi_note=d.jan_aushadhi_note,
                is_active=False,
            )
        )

    await record_audit_log(
        db,
        actor_user_id=actor_user_id,
        care_profile_id=care_profile_id,
        action="prescription_created_pending",
        resource_type="prescription",
        resource_id=rx.id,
        details={"extraction_source": extraction_source, "regimen_count": len(drafts)},
    )
    await db.commit()
    return rx


async def _load_ocr_lexicon(db: AsyncSession) -> dict[str, str]:
    """Load human-corrected handwriting->medicine mappings learned from verified Rx uploads."""
    row = await db.get(AppSetting, "ocr_lexicon_map")
    if row is None or not row.value:
        return {}
    try:
        data = json.loads(row.value)
        if isinstance(data, dict):
            return {str(k): str(v) for k, v in data.items() if str(k).strip() and str(v).strip()}
    except Exception:
        return {}
    return {}


async def _learn_ocr_corrections(
    db: AsyncSession,
    predicted_regimens: list[dict[str, object]],
    verified_regimens: list[dict[str, object]],
) -> int:
    """Count human field corrections and record brand handwriting aliases into ocr_lexicon_map."""
    corrections = 0
    lex = await _load_ocr_lexicon(db)
    lex_changed = False

    for idx, ver in enumerate(verified_regimens):
        pred = predicted_regimens[idx] if idx < len(predicted_regimens) else {}
        pred_brand = str(pred.get("brand_name") or "").strip()
        ver_brand = str(ver.get("brand_name") or "").strip()
        if pred_brand and ver_brand and pred_brand.lower() != ver_brand.lower():
            corrections += 1
            norm_key = re.sub(r"[^a-z0-9]+", " ", pred_brand.lower()).strip()
            if norm_key and lex.get(norm_key) != ver_brand:
                lex[norm_key] = ver_brand
                lex_changed = True
        for field_key in ("strength", "course_type", "timing_instruction", "duration_days", "schedule_slots"):
            if pred and pred.get(field_key) != ver.get(field_key):
                corrections += 1

    if lex_changed:
        encoded = json.dumps(lex)
        row = await db.get(AppSetting, "ocr_lexicon_map")
        if row is None:
            db.add(AppSetting(key="ocr_lexicon_map", value=encoded, updated_at=datetime.now(UTC)))
        else:
            row.value = encoded
            row.updated_at = datetime.now(UTC)

    return corrections


@router.post("/profiles/{care_profile_id}/prescriptions/upload")
async def upload_prescription(
    care_profile_id: str,
    request: Request,
    actor_user_id: str = Form(""),
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    """Preserve original Rx document, extract medicines via multi-stage OCR, and log training pair."""
    resolved_actor = resolve_actor_user_id(request, settings, actor_user_id)
    await assert_profile_access(
        db, resolved_actor, care_profile_id, required_permission="can_verify_rx"
    )
    file_bytes = await file.read()
    safe_name = sanitize_and_validate_upload(
        file_bytes=file_bytes,
        filename=file.filename,
        content_type=file.content_type,
        allowed_extensions=ALLOWED_RX_EXTENSIONS,
        allowed_mime_prefixes=ALLOWED_RX_MIME_PREFIXES,
        max_bytes=MAX_RX_UPLOAD_BYTES,
        default_ext=".png",
    )

    checksum = hashlib.sha256(file_bytes).hexdigest()
    upload_dir = settings.upload_path().resolve()
    stored_path = (upload_dir / f"{checksum[:12]}_{safe_name}").resolve()
    if not stored_path.is_relative_to(upload_dir):
        raise HTTPException(status_code=400, detail="Invalid file path.")
    stored_path.write_bytes(file_bytes)

    doc = Document(
        care_profile_id=care_profile_id,
        doc_type="prescription",
        filename=safe_name,
        storage_path=str(stored_path),
        sha256=checksum,
        provenance="patient_reported",
        uploaded_by_user_id=resolved_actor,
    )
    db.add(doc)
    await db.flush()

    learned_lexicon = await _load_ocr_lexicon(db)
    extraction = await extract_prescription_content(
        file_bytes,
        safe_name,
        file.content_type or "",
        settings,
        learned_lexicon=learned_lexicon,
    )
    rx = await _create_pending_rx_from_drafts(
        db,
        care_profile_id=care_profile_id,
        actor_user_id=resolved_actor,
        document_id=doc.id,
        doctor_name=extraction.doctor_name,
        clinic_name=extraction.clinic_name,
        clinic_phone=extraction.clinic_phone,
        extraction_source=extraction.extraction_source,
        notes=extraction.notice or "",
        drafts=extraction.regimens,
    )

    predicted_payload = {
        "doctor_name": extraction.doctor_name,
        "clinic_name": extraction.clinic_name,
        "regimens": [
            {
                "brand_name": d.brand_name,
                "strength": d.strength,
                "course_type": d.course_type,
                "schedule_slots": d.schedule_slots,
                "timing_instruction": d.timing_instruction,
                "duration_days": d.duration_days,
            }
            for d in extraction.regimens
        ],
    }
    db.add(
        RxTrainingSample(
            care_profile_id=care_profile_id,
            prescription_id=rx.id,
            document_sha256=checksum,
            extraction_source=extraction.extraction_source,
            raw_ocr_text=extraction.raw_ocr_text or "",
            predicted_json=predicted_payload,
            is_verified=False,
        )
    )
    await db.commit()

    return {
        "prescription_id": rx.id,
        "reference_code": rx.reference_code,
        "verification_status": rx.verification_status,
        "extraction_source": extraction.extraction_source,
        "doctor_name": extraction.doctor_name,
        "regimen_count": len(extraction.regimens),
        "extracted_medicines": [d.brand_name for d in extraction.regimens],
        "raw_ocr_text": extraction.raw_ocr_text,
        "notice": extraction.notice,
        "sha256": checksum,
    }


@router.post("/profiles/{care_profile_id}/prescriptions/sample")
async def load_sample_prescription(
    care_profile_id: str,
    payload: SamplePrescriptionRequest,
    db: AsyncSession = Depends(get_db),
) -> dict[str, object]:
    """Create a realistic synthetic pending prescription to demonstrate CareRx + CareSafe."""
    await assert_profile_access(
        db, payload.actor_user_id, care_profile_id, required_permission="can_verify_rx"
    )

    if payload.scenario == "allergy_conflict":
        aug = normalize_medicine("Augmentin 625")
        pan = normalize_medicine("Pan-D")
        drafts = [
            ExtractedRegimenDraft(
                brand_name=aug.canonical_brand if aug else "Augmentin 625",
                salts=list(aug.salts) if aug else ["amoxicillin", "clavulanic acid"],
                strength="625 mg",
                purpose_en=aug.purpose_en if aug else "",
                purpose_hi=aug.purpose_hi if aug else "",
                course_type="fixed_duration",
                schedule_slots=["morning", "night"],
                timing_instruction="After food",
                duration_days=5,
                confidence_status="high",
                uncertain_fields=[],
                jan_aushadhi_note=aug.jan_aushadhi_note if aug else "",
            ),
            ExtractedRegimenDraft(
                brand_name=pan.canonical_brand if pan else "Pan-D",
                salts=list(pan.salts) if pan else ["pantoprazole", "domperidone"],
                strength="40 mg",
                purpose_en=pan.purpose_en if pan else "",
                purpose_hi=pan.purpose_hi if pan else "",
                course_type="as_needed_sos",
                schedule_slots=["sos"],
                timing_instruction="Before food (SOS)",
                duration_days=None,
                confidence_status="high",
                uncertain_fields=[],
                jan_aushadhi_note=pan.jan_aushadhi_note if pan else "",
            ),
        ]
        rx = await _create_pending_rx_from_drafts(
            db,
            care_profile_id=care_profile_id,
            actor_user_id=payload.actor_user_id,
            document_id=None,
            doctor_name="Dr. S. Kulkarni (ENT)",
            clinic_name="Metro ENT Clinic",
            clinic_phone="+91-80-4111-8899",
            extraction_source="synthetic_sample_allergy",
            notes="Sample Rx containing Augmentin 625 (Penicillin-class) to test CareSafe allergy guard.",
            drafts=drafts,
        )
    else:
        dolo = normalize_medicine("Dolo 650")
        comb = normalize_medicine("Combiflam")
        drafts = [
            ExtractedRegimenDraft(
                brand_name=dolo.canonical_brand if dolo else "Dolo 650",
                salts=list(dolo.salts) if dolo else ["paracetamol"],
                strength="650 mg",
                purpose_en=dolo.purpose_en if dolo else "",
                purpose_hi=dolo.purpose_hi if dolo else "",
                course_type="fixed_duration",
                schedule_slots=["morning", "night"],
                timing_instruction="After food",
                duration_days=3,
                confidence_status="high",
                uncertain_fields=[],
                jan_aushadhi_note=dolo.jan_aushadhi_note if dolo else "",
            ),
            ExtractedRegimenDraft(
                brand_name=comb.canonical_brand if comb else "Combiflam",
                salts=list(comb.salts) if comb else ["ibuprofen", "paracetamol"],
                strength="400 mg / 325 mg",
                purpose_en=comb.purpose_en if comb else "",
                purpose_hi=comb.purpose_hi if comb else "",
                course_type="fixed_duration",
                schedule_slots=["afternoon"],
                timing_instruction="After food",
                duration_days=None,
                confidence_status="uncertain",
                uncertain_fields=["duration_days"],
                jan_aushadhi_note=comb.jan_aushadhi_note if comb else "",
            ),
        ]
        rx = await _create_pending_rx_from_drafts(
            db,
            care_profile_id=care_profile_id,
            actor_user_id=payload.actor_user_id,
            document_id=None,
            doctor_name="Dr. Meera Nair (OPD)",
            clinic_name="City Care Polyclinic",
            clinic_phone="+91-98220-54321",
            extraction_source="synthetic_sample_duplicate",
            notes="Sample Rx with uncertain duration and overlapping Paracetamol.",
            drafts=drafts,
        )

    return {"prescription_id": rx.id, "reference_code": rx.reference_code}


@router.post("/profiles/{care_profile_id}/prescriptions/manual")
async def create_manual_prescription(
    care_profile_id: str,
    payload: ManualPrescriptionRequest,
    db: AsyncSession = Depends(get_db),
) -> dict[str, object]:
    """Create a real pending prescription from manual form input before verification."""
    await assert_profile_access(
        db, payload.actor_user_id, care_profile_id, required_permission="can_verify_rx"
    )
    if not payload.regimens:
        raise HTTPException(status_code=400, detail="Add at least one medicine.")

    drafts: list[ExtractedRegimenDraft] = []
    for item in payload.regimens:
        clean_brand = item.brand_name.strip()
        if not clean_brand:
            continue
        hit = normalize_medicine(clean_brand)
        salts = list(hit.salts) if hit else [clean_brand.lower()]
        course_type = item.course_type if item.course_type in {"fixed_duration", "ongoing", "as_needed_sos"} else "fixed_duration"
        slots = item.schedule_slots or (["sos"] if course_type == "as_needed_sos" else ["morning"])
        drafts.append(
            ExtractedRegimenDraft(
                brand_name=hit.canonical_brand if hit else clean_brand,
                salts=salts,
                strength=item.strength.strip(),
                purpose_en=hit.purpose_en if hit else "Prescribed medication (verify purpose with pharmacist).",
                purpose_hi=hit.purpose_hi if hit else "Doctor dwara di gayi dawai (pharmacist se verify karein).",
                course_type=course_type,
                schedule_slots=slots,
                timing_instruction=item.timing_instruction.strip() or "After food",
                duration_days=item.duration_days if course_type == "fixed_duration" else None,
                confidence_status="high",
                uncertain_fields=[],
                jan_aushadhi_note=(
                    hit.jan_aushadhi_note if hit else lookup_pmbi_jan_aushadhi_note(clean_brand)
                ),
            )
        )

    if not drafts:
        raise HTTPException(status_code=400, detail="Medicine name cannot be empty.")

    rx = await _create_pending_rx_from_drafts(
        db,
        care_profile_id=care_profile_id,
        actor_user_id=payload.actor_user_id,
        document_id=None,
        doctor_name=payload.doctor_name.strip() or "Family Doctor",
        clinic_name=payload.clinic_name.strip() or "Manual Entry",
        clinic_phone=payload.clinic_phone.strip(),
        extraction_source="manual_entry",
        notes="Entered manually. Review safety checks and click Verify & Activate.",
        drafts=drafts,
    )
    created_regs = list(
        (
            await db.scalars(
                select(MedicationRegimen).where(MedicationRegimen.prescription_id == rx.id)
            )
        ).all()
    )
    for item, reg in zip(payload.regimens, created_regs, strict=False):
        if item.reminder_time:
            await _save_regimen_time_setting(db, reg.id, item.reminder_time)
    await db.commit()
    return {"prescription_id": rx.id, "reference_code": rx.reference_code}


@router.post("/prescriptions/{prescription_id}/verify")
async def verify_prescription(
    prescription_id: str,
    payload: VerifyPrescriptionRequest,
    db: AsyncSession = Depends(get_db),
) -> dict[str, object]:
    """Human verification gate: validates fields, runs CareSafe, and activates verified regimens."""
    rx = await db.get(Prescription, prescription_id)
    if rx is None:
        raise HTTPException(status_code=404, detail="Prescription not found.")

    await assert_profile_access(
        db, payload.actor_user_id, rx.care_profile_id, required_permission="can_verify_rx"
    )

    selected_items = [item for item in payload.regimens if item.include]
    verification_inputs = [
        RegimenVerificationInput(
            brand_name=item.brand_name,
            course_type=item.course_type,
            schedule_slots=item.schedule_slots,
            duration_days=item.duration_days,
            confidence_status="high" if item.confirmed_accurate else "uncertain",
        )
        for item in selected_items
    ]
    validation_errors = validate_regimens_for_verification(verification_inputs)
    if validation_errors:
        raise HTTPException(
            status_code=422,
            detail={"message": "Verification incomplete", "errors": validation_errors},
        )

    existing_active = list(
        (
            await db.scalars(
                select(MedicationRegimen).where(
                    MedicationRegimen.care_profile_id == rx.care_profile_id,
                    MedicationRegimen.is_active.is_(True),
                    MedicationRegimen.prescription_id != rx.id,
                )
            )
        ).all()
    )
    allergies = list(
        (
            await db.scalars(
                select(PatientAllergy).where(
                    PatientAllergy.care_profile_id == rx.care_profile_id
                )
            )
        ).all()
    )

    candidate_safety_inputs: list[RegimenSafetyInput] = []
    enriched_map: dict[int, tuple[list[str], str, str, str]] = {}
    for idx, item in enumerate(selected_items):
        hit = normalize_medicine(item.brand_name)
        salts = list(hit.salts) if hit else [item.brand_name.strip().lower()]
        enriched_map[idx] = (
            salts,
            hit.purpose_en if hit else "Prescribed medication (verify purpose with doctor).",
            hit.purpose_hi if hit else "Doctor dwara di gayi dawai (pharmacist se verify karein).",
            hit.jan_aushadhi_note if hit else lookup_pmbi_jan_aushadhi_note(item.brand_name),
        )
        candidate_safety_inputs.append(
            RegimenSafetyInput(brand_name=item.brand_name, salts=tuple(salts))
        )

    findings = evaluate_prescription_safety(
        candidate_safety_inputs,
        [
            RegimenSafetyInput(brand_name=r.brand_name, salts=tuple(r.normalized_salts_json))
            for r in existing_active
        ],
        [a.normalized_salt for a in allergies],
    )

    urgent_allergy_findings = [f for f in findings if f.alert_type == "allergy"]
    if urgent_allergy_findings:
        for f in urgent_allergy_findings:
            db.add(
                SafetyAlert(
                    care_profile_id=rx.care_profile_id,
                    alert_type=f.alert_type,
                    severity=f.severity,
                    title=f.title,
                    message_en=f.message_en,
                    message_hi=f.message_hi,
                    source_citation=f.source_citation,
                )
            )
        await db.commit()
        raise HTTPException(
            status_code=422,
            detail={
                "message": "Blocked by CareSafe Allergy Guard — uncheck conflicting medicine before activating.",
                "safety_findings": [
                    {
                        "alert_type": f.alert_type,
                        "severity": f.severity,
                        "title": f.title,
                        "message_en": f.message_en,
                        "message_hi": f.message_hi,
                    }
                    for f in urgent_allergy_findings
                ],
            },
        )

    # Clear previous draft regimens and save verified active regimens
    existing_rx_regs = list(
        (
            await db.scalars(
                select(MedicationRegimen).where(MedicationRegimen.prescription_id == rx.id)
            )
        ).all()
    )
    old_times: dict[str, str] = {}
    if existing_rx_regs:
        old_rows = list(
            (
                await db.scalars(
                    select(AppSetting).where(
                        AppSetting.key.in_([f"regimen_time:{r.id}" for r in existing_rx_regs])
                    )
                )
            ).all()
        )
        for row in old_rows:
            old_times[row.key.removeprefix("regimen_time:")] = row.value
            await db.delete(row)

    for old_reg in existing_rx_regs:
        await db.delete(old_reg)
    await db.flush()

    if payload.doctor_name:
        rx.doctor_name = payload.doctor_name
    if payload.clinic_name:
        rx.clinic_name = payload.clinic_name
    if payload.clinic_phone is not None:
        rx.clinic_phone = payload.clinic_phone

    rx.verification_status = "verified"
    rx.verified_by_user_id = payload.actor_user_id
    rx.verified_at = datetime.now(UTC)

    today = date.today()
    activated_regimens: list[dict[str, object]] = []
    for idx, item in enumerate(selected_items):
        salts, purpose_en, purpose_hi, jan_note = enriched_map[idx]
        qty = calculate_course_quantity(item.course_type, item.schedule_slots, item.duration_days)
        chosen_time = item.reminder_time or (
            old_times.get(item.regimen_id) if item.regimen_id else None
        )
        reg = MedicationRegimen(
            prescription_id=rx.id,
            care_profile_id=rx.care_profile_id,
            brand_name=item.brand_name,
            normalized_salts_json=salts,
            strength=item.strength,
            purpose_en=purpose_en,
            purpose_hi=purpose_hi,
            course_type=item.course_type,
            schedule_slots_json=item.schedule_slots,
            timing_instruction=item.timing_instruction,
            duration_days=item.duration_days,
            calculated_total_units=qty,
            remaining_units=qty,
            confidence_status="high",
            uncertain_fields_json=[],
            jan_aushadhi_note=jan_note,
            is_active=True,
        )
        db.add(reg)
        await db.flush()
        if chosen_time:
            await _save_regimen_time_setting(db, reg.id, chosen_time)

        for slot in item.schedule_slots:
            if slot == "sos":
                continue
            db.add(
                DoseEvent(
                    regimen_id=reg.id,
                    care_profile_id=rx.care_profile_id,
                    scheduled_date=today,
                    slot_label=slot,
                    scheduled_time_label=_format_reminder_label(chosen_time, slot),
                    status="scheduled",
                    confirmation_source="system_schedule",
                )
            )

        activated_regimens.append(
            {
                "id": reg.id,
                "brand_name": reg.brand_name,
                "calculated_total_units": qty,
            }
        )

    for f in findings:
        db.add(
            SafetyAlert(
                care_profile_id=rx.care_profile_id,
                alert_type=f.alert_type,
                severity=f.severity,
                title=f.title,
                message_en=f.message_en,
                message_hi=f.message_hi,
                source_citation=f.source_citation,
            )
        )

    sample = await db.scalar(
        select(RxTrainingSample).where(RxTrainingSample.prescription_id == rx.id)
    )
    verified_reg_list = [
        {
            "brand_name": item.brand_name.strip(),
            "strength": item.strength.strip(),
            "course_type": item.course_type,
            "schedule_slots": item.schedule_slots,
            "timing_instruction": item.timing_instruction.strip(),
            "duration_days": item.duration_days,
        }
        for item in selected_items
    ]
    if sample is not None:
        predicted_regs = list((sample.predicted_json or {}).get("regimens") or [])
        correction_count = await _learn_ocr_corrections(db, predicted_regs, verified_reg_list)
        sample.verified_json = {
            "doctor_name": rx.doctor_name,
            "clinic_name": rx.clinic_name,
            "regimens": verified_reg_list,
        }
        sample.human_corrected_count = correction_count
        sample.is_verified = True
        sample.verified_at = datetime.now(UTC)

    await record_audit_log(
        db,
        actor_user_id=payload.actor_user_id,
        care_profile_id=rx.care_profile_id,
        action="prescription_verified_and_activated",
        resource_type="prescription",
        resource_id=rx.id,
        details={
            "activated_count": len(activated_regimens),
            "safety_warnings": len(findings),
        },
    )
    await db.commit()

    return {
        "prescription_id": rx.id,
        "verification_status": rx.verification_status,
        "activated_regimens": activated_regimens,
        "safety_warnings": [
            {
                "alert_type": f.alert_type,
                "severity": f.severity,
                "title": f.title,
                "message_en": f.message_en,
                "message_hi": f.message_hi,
                "source_citation": f.source_citation,
            }
            for f in findings
        ],
    }


@router.patch("/regimens/{regimen_id}")
async def update_regimen(
    regimen_id: str,
    payload: UpdateRegimenRequest,
    db: AsyncSession = Depends(get_db),
) -> dict[str, object]:
    """Edit any medicine's details, schedule slots, or reminder time (pending or active)."""
    reg = await db.get(MedicationRegimen, regimen_id)
    if reg is None:
        raise HTTPException(status_code=404, detail="Medicine not found.")

    await assert_profile_access(
        db, payload.actor_user_id, reg.care_profile_id, required_permission="can_verify_rx"
    )

    clean_brand = payload.brand_name.strip()
    if not clean_brand:
        raise HTTPException(status_code=400, detail="Medicine name cannot be empty.")

    course_type = (
        payload.course_type
        if payload.course_type in {"fixed_duration", "ongoing", "as_needed_sos"}
        else reg.course_type
    )
    slots = (
        ["sos"]
        if course_type == "as_needed_sos"
        else [s for s in payload.schedule_slots if s in {"morning", "afternoon", "night"}]
    )
    if not slots:
        slots = ["morning"] if course_type != "as_needed_sos" else ["sos"]

    duration_days = payload.duration_days if course_type == "fixed_duration" else None
    if course_type == "fixed_duration" and (duration_days is None or duration_days < 1):
        raise HTTPException(status_code=422, detail="Duration days must be at least 1.")

    hit = normalize_medicine(clean_brand)
    salts = list(hit.salts) if hit else [clean_brand.lower()]

    if reg.is_active:
        allergies = list(
            (
                await db.scalars(
                    select(PatientAllergy).where(PatientAllergy.care_profile_id == reg.care_profile_id)
                )
            ).all()
        )
        safety_findings = evaluate_prescription_safety(
            [RegimenSafetyInput(brand_name=clean_brand, salts=tuple(salts))],
            [],
            [a.normalized_salt for a in allergies],
        )
        allergy_hits = [f for f in safety_findings if f.alert_type == "allergy"]
        if allergy_hits:
            raise HTTPException(
                status_code=422,
                detail=allergy_hits[0].message_en,
            )

    reg.brand_name = hit.canonical_brand if hit else clean_brand
    reg.normalized_salts_json = salts
    reg.strength = payload.strength.strip()
    reg.purpose_en = hit.purpose_en if hit else reg.purpose_en
    reg.purpose_hi = hit.purpose_hi if hit else reg.purpose_hi
    reg.jan_aushadhi_note = (
        hit.jan_aushadhi_note
        if hit
        else (lookup_pmbi_jan_aushadhi_note(clean_brand) or reg.jan_aushadhi_note)
    )
    reg.course_type = course_type
    reg.schedule_slots_json = slots
    reg.timing_instruction = payload.timing_instruction.strip() or "After food"
    reg.duration_days = duration_days
    qty = calculate_course_quantity(course_type, slots, duration_days)
    reg.calculated_total_units = qty
    reg.remaining_units = qty
    reg.confidence_status = "high"
    reg.uncertain_fields_json = []

    if payload.reminder_time is not None:
        await _save_regimen_time_setting(db, reg.id, payload.reminder_time)
    else:
        existing_time = await db.get(AppSetting, f"regimen_time:{reg.id}")
        if existing_time is not None:
            payload.reminder_time = existing_time.value

    if reg.is_active:
        today = date.today()
        today_doses = list(
            (
                await db.scalars(
                    select(DoseEvent).where(
                        DoseEvent.regimen_id == reg.id,
                        DoseEvent.scheduled_date == today,
                    )
                )
            ).all()
        )
        by_slot = {d.slot_label: d for d in today_doses}
        active_slots = [s for s in slots if s != "sos"]
        for d in today_doses:
            if d.slot_label not in active_slots and d.status == "scheduled":
                await db.delete(d)
        for slot in active_slots:
            new_label = _format_reminder_label(payload.reminder_time, slot)
            if slot in by_slot:
                by_slot[slot].scheduled_time_label = new_label
            else:
                db.add(
                    DoseEvent(
                        regimen_id=reg.id,
                        care_profile_id=reg.care_profile_id,
                        scheduled_date=today,
                        slot_label=slot,
                        scheduled_time_label=new_label,
                        status="scheduled",
                        confirmation_source="system_schedule",
                    )
                )

    await record_audit_log(
        db,
        actor_user_id=payload.actor_user_id,
        care_profile_id=reg.care_profile_id,
        action="regimen_updated",
        resource_type="medication_regimen",
        resource_id=reg.id,
        details={"brand_name": reg.brand_name, "slots": slots},
    )
    await db.commit()
    return {"id": reg.id, "brand_name": reg.brand_name, "schedule_slots": slots}


@router.delete("/regimens/{regimen_id}")
async def delete_regimen(
    regimen_id: str,
    actor_user_id: str = Query(...),
    db: AsyncSession = Depends(get_db),
) -> dict[str, object]:
    """Delete a medicine and its scheduled doses from the profile."""
    reg = await db.get(MedicationRegimen, regimen_id)
    if reg is None:
        raise HTTPException(status_code=404, detail="Medicine not found.")

    await assert_profile_access(
        db, actor_user_id, reg.care_profile_id, required_permission="can_verify_rx"
    )

    rx_id = reg.prescription_id
    profile_id = reg.care_profile_id
    brand = reg.brand_name

    await db.execute(delete(DoseEvent).where(DoseEvent.regimen_id == reg.id))
    time_setting = await db.get(AppSetting, f"regimen_time:{reg.id}")
    if time_setting is not None:
        await db.delete(time_setting)
    await db.delete(reg)
    await db.flush()

    remaining = await db.scalar(
        select(MedicationRegimen.id).where(MedicationRegimen.prescription_id == rx_id)
    )
    if remaining is None:
        parent_rx = await db.get(Prescription, rx_id)
        if parent_rx is not None and parent_rx.document_id is None:
            await db.delete(parent_rx)

    await record_audit_log(
        db,
        actor_user_id=actor_user_id,
        care_profile_id=profile_id,
        action="regimen_deleted",
        resource_type="medication_regimen",
        resource_id=regimen_id,
        details={"brand_name": brand},
    )
    await db.commit()
    return {"deleted": True, "regimen_id": regimen_id}


@router.delete("/prescriptions/{prescription_id}")
async def delete_prescription(
    prescription_id: str,
    actor_user_id: str = Query(...),
    db: AsyncSession = Depends(get_db),
) -> dict[str, object]:
    """Delete an entire prescription and its scheduled medicines/doses."""
    rx = await db.get(Prescription, prescription_id)
    if rx is None:
        raise HTTPException(status_code=404, detail="Prescription not found.")

    await assert_profile_access(
        db, actor_user_id, rx.care_profile_id, required_permission="can_verify_rx"
    )

    rx_regs = list(
        (
            await db.scalars(
                select(MedicationRegimen).where(MedicationRegimen.prescription_id == rx.id)
            )
        ).all()
    )
    for reg in rx_regs:
        await db.execute(delete(DoseEvent).where(DoseEvent.regimen_id == reg.id))
        time_setting = await db.get(AppSetting, f"regimen_time:{reg.id}")
        if time_setting is not None:
            await db.delete(time_setting)

    profile_id = rx.care_profile_id
    ref_code = rx.reference_code
    await db.delete(rx)
    await record_audit_log(
        db,
        actor_user_id=actor_user_id,
        care_profile_id=profile_id,
        action="prescription_deleted",
        resource_type="prescription",
        resource_id=prescription_id,
        details={"reference_code": ref_code},
    )
    await db.commit()
    return {"deleted": True, "prescription_id": prescription_id}


@router.get("/carerx/jan-aushadhi/search")
async def search_jan_aushadhi_products(
    q: str = Query(""),
    limit: int = Query(8, ge=1, le=25),
) -> dict[str, object]:
    """Search the official PMBI (janaushadhi.gov.in) Product & MRP dataset."""
    results = search_pmbi_catalog(q, limit=limit) if q.strip() else []
    return {
        "source": "PMBI Official Product & MRP List (janaushadhi.gov.in)",
        "total_catalog_items": len(load_pmbi_catalog()),
        "results": results,
    }


@router.get("/carerx/training-dataset/stats")
async def get_ocr_training_stats(
    care_profile_id: str | None = Query(default=None),
    actor_user_id: str | None = Query(default=None),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    """Report OCR handwriting corpus counts, verification accuracy & learned lexicon size."""
    stmt = select(RxTrainingSample)
    if care_profile_id and actor_user_id:
        await assert_profile_access(
            db, actor_user_id, care_profile_id, required_permission="can_view_adherence"
        )
        stmt = stmt.where(RxTrainingSample.care_profile_id == care_profile_id)
    samples = list((await db.scalars(stmt.order_by(RxTrainingSample.created_at.desc()))).all())
    verified = [s for s in samples if s.is_verified]
    exact_matches = sum(1 for s in verified if s.human_corrected_count == 0)
    accuracy_pct = round((exact_matches / len(verified)) * 100.0, 1) if verified else None
    lexicon = await _load_ocr_lexicon(db)

    return {
        "total_samples": len(samples),
        "verified_samples": len(verified),
        "exact_match_accuracy_pct": accuracy_pct,
        "learned_lexicon_entries": len(lexicon),
        "active_vision_models": list(GROQ_VISION_MODELS) if settings.groq_api_key.strip() else [],
        "export_format": "sft_jsonl_v1",
        "training_export_ready": True,
    }


@router.get("/carerx/training-dataset/export")
async def export_ocr_training_dataset(
    care_profile_id: str = Query(...),
    actor_user_id: str = Query(...),
    include_unverified: bool = Query(default=False),
    db: AsyncSession = Depends(get_db),
) -> Response:
    """Export anonymized OCR handwriting pairs as JSONL ready for VLM/LLM fine-tuning & weight sharing."""
    await assert_profile_access(
        db, actor_user_id, care_profile_id, required_permission="can_verify_rx"
    )
    stmt = (
        select(RxTrainingSample)
        .where(RxTrainingSample.care_profile_id == care_profile_id)
        .order_by(RxTrainingSample.created_at.desc())
    )
    if not include_unverified:
        stmt = stmt.where(RxTrainingSample.is_verified.is_(True))
    samples = list((await db.scalars(stmt)).all())

    lines: list[str] = []
    for s in samples:
        target = s.verified_json if s.verified_json is not None else s.predicted_json
        record = {
            "messages": [
                {"role": "system", "content": RX_EXTRACTION_PROMPT},
                {
                    "role": "user",
                    "content": f"Transcribe & parse this Indian medical prescription:\n{s.raw_ocr_text or '[image-only capture]'}",
                },
                {"role": "assistant", "content": json.dumps(target, ensure_ascii=False)},
            ],
            "metadata": {
                "sample_id": s.id,
                "document_sha256": s.document_sha256,
                "extraction_source": s.extraction_source,
                "human_corrected_count": s.human_corrected_count,
                "is_verified": s.is_verified,
            },
        }
        lines.append(json.dumps(record, ensure_ascii=False))

    content = ("\n".join(lines) + "\n") if lines else ""
    return Response(
        content=content,
        media_type="application/x-ndjson",
        headers={
            "Content-Disposition": 'attachment; filename="carerakho_rx_ocr_training.jsonl"'
        },
    )
