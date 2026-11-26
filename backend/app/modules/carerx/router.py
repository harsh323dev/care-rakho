"""CareRx prescription upload, synthetic sample loader, and verification gate routes."""

import hashlib
from datetime import UTC, date, datetime
from pathlib import Path
from uuid import uuid4

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import record_audit_log
from app.core.config import Settings, get_settings
from app.core.database import get_db
from app.db.models import (
    CareCircleMembership,
    Document,
    DoseEvent,
    MedicationRegimen,
    PatientAllergy,
    Prescription,
    SafetyAlert,
)
from app.modules.carecircle.permissions import assert_profile_access
from app.modules.carerx.adapters import ExtractedRegimenDraft, extract_prescription_content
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


class RegimenEditInput(BaseModel):
    """Confirmed or edited regimen values submitted during human verification."""

    regimen_id: str | None = None
    brand_name: str
    strength: str = ""
    course_type: str = "fixed_duration"
    schedule_slots: list[str]
    timing_instruction: str = "After food"
    duration_days: int | None = None
    include: bool = True
    confirmed_accurate: bool = True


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


@router.post("/profiles/{care_profile_id}/prescriptions/upload")
async def upload_prescription(
    care_profile_id: str,
    actor_user_id: str = Form(...),
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    """Preserve original Rx document and extract draft pending mandatory human verification."""
    await assert_profile_access(
        db, actor_user_id, care_profile_id, required_permission="can_verify_rx"
    )
    file_bytes = await file.read()
    if not file_bytes:
        raise HTTPException(status_code=400, detail="Uploaded file is empty.")

    checksum = hashlib.sha256(file_bytes).hexdigest()
    safe_name = Path(file.filename or "prescription.bin").name
    stored_path = settings.upload_path() / f"{checksum[:12]}_{safe_name}"
    stored_path.write_bytes(file_bytes)

    doc = Document(
        care_profile_id=care_profile_id,
        doc_type="prescription",
        filename=safe_name,
        storage_path=str(stored_path),
        sha256=checksum,
        provenance="patient_reported",
        uploaded_by_user_id=actor_user_id,
    )
    db.add(doc)
    await db.flush()

    extraction = await extract_prescription_content(
        file_bytes,
        safe_name,
        file.content_type or "",
        settings,
    )
    rx = await _create_pending_rx_from_drafts(
        db,
        care_profile_id=care_profile_id,
        actor_user_id=actor_user_id,
        document_id=doc.id,
        doctor_name=extraction.doctor_name,
        clinic_name=extraction.clinic_name,
        clinic_phone=extraction.clinic_phone,
        extraction_source=extraction.extraction_source,
        notes=extraction.notice or "",
        drafts=extraction.regimens,
    )
    return {
        "prescription_id": rx.id,
        "reference_code": rx.reference_code,
        "verification_status": rx.verification_status,
        "extraction_source": extraction.extraction_source,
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
                jan_aushadhi_note=hit.jan_aushadhi_note if hit else "",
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
        notes="Entered manually. Review CareSafe checks and click Verify & Activate.",
        drafts=drafts,
    )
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
            hit.jan_aushadhi_note if hit else "",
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

        for slot in item.schedule_slots:
            if slot == "sos":
                continue
            db.add(
                DoseEvent(
                    regimen_id=reg.id,
                    care_profile_id=rx.care_profile_id,
                    scheduled_date=today,
                    slot_label=slot,
                    scheduled_time_label=SLOT_TIME_DEFAULTS.get(slot, "09:00 AM"),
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
