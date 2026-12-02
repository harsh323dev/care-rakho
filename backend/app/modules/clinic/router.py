"""Clinic Continuity MVP routes: Doctor Dashboard, Versioned Instructions, Clinic Inbox, and Safe Call Simulation."""

from __future__ import annotations

from datetime import UTC, date, datetime

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import record_audit_log
from app.core.config import Settings, get_settings
from app.core.database import get_db
from app.core.security import SessionContext, enforce_rate_limit, require_verified_session
from app.db.models import (
    CallSession,
    CareCircleMembership,
    CareInboxItem,
    CareProfile,
    Clinic,
    ClinicianInstruction,
    ClinicMembership,
    ClinicPatientAssignment,
    DoseEvent,
    MedicationRegimen,
    Prescription,
    SafetyAlert,
    SymptomLog,
    User,
)
from app.modules.carecircle.permissions import assert_profile_access
from app.modules.carerecovery.rules import resolve_dose_transition

router = APIRouter(prefix="/api/v1/clinic", tags=["clinic-continuity"])

CARE_BOUNDARY_NOTICE = (
    "CareRakho assists follow-up continuity using clinician-approved instructions only. "
    "This is not a 24/7 emergency monitor. In an emergency, call 112 or visit your nearest hospital."
)

_PRIORITY_RANK = {
    "urgent": 0,
    "callback_due": 1,
    "no_contact": 2,
    "needs_reply": 3,
    "normal": 4,
}


class CreateInstructionRequest(BaseModel):
    """Append a new clinician-approved versioned instruction without overwriting history."""

    clinic_id: str | None = Field(default=None, max_length=36)
    prescription_id: str | None = Field(default=None, max_length=36)
    title: str = Field(..., min_length=2, max_length=160)
    instruction_text: str = Field(..., min_length=2, max_length=2000)
    diet_notes: str = Field(default="", max_length=1000)
    change_summary: str = Field(default="Clinician instruction update", max_length=255)


class PatientQuestionRequest(BaseModel):
    """Patient or active consented caregiver question/callback submission (never alters treatment)."""

    clinic_id: str = Field(..., min_length=1, max_length=36)
    care_profile_id: str = Field(..., min_length=1, max_length=36)
    category: str = Field(default="question", pattern="^(question|callback)$")
    subject: str = Field(default="Post-visit question", min_length=2, max_length=160)
    message: str = Field(..., min_length=2, max_length=2000)
    preferred_window: str = Field(
        default="Next clinic session / within 1 working day (Not 24/7)", max_length=120
    )


class RouteInboxItemRequest(BaseModel):
    """Assign owner, schedule callback, or update status/routing metadata cleanly."""

    assigned_user_id: str | None = Field(default=None, max_length=36)
    status: str = Field(default="scheduled", pattern="^(open|scheduled|in_progress|closed)$")
    priority: str | None = Field(
        default=None, pattern="^(urgent|callback_due|no_contact|needs_reply|normal)$"
    )
    callback_scheduled_at: datetime | None = None
    expected_response_window: str = Field(
        default="Next OPD slot (Not 24/7)", min_length=2, max_length=120
    )
    routing_note: str = Field(default="", max_length=255)


class DoctorReplyRequest(BaseModel):
    """Clinician-approved reply to an inbox thread, optionally creating a versioned instruction."""

    reply_text: str = Field(..., min_length=2, max_length=2000)
    close_item: bool = True
    create_instruction: bool = False
    instruction_title: str = Field(default="Follow-up Guidance", max_length=160)
    diet_notes: str = Field(default="", max_length=1000)
    change_summary: str = Field(default="Clinician reply update", max_length=255)


class ClinicCallStepRequest(BaseModel):
    """Simulated or structured follow-up phone turn honoring strict identity & intake truth rules."""

    call_session_id: str | None = Field(default=None, max_length=36)
    action: str = Field(
        ...,
        pattern="^(start|verify_identity|replay|answer|keypad|confirm_readback|silence|disconnect)$",
    )
    identity_digits: str = Field(default="", max_length=16)
    utterance: str = Field(default="", max_length=500)
    keypad_digit: str = Field(default="", max_length=4)
    event_id: str = Field(default="", max_length=120)


async def _resolve_clinic_member(
    db: AsyncSession,
    user_id: str,
    clinic_id: str | None = None,
    allowed_roles: set[str] | None = None,
) -> tuple[ClinicMembership, Clinic]:
    """Verify active tenant-scoped ClinicMembership derived strictly from verified session user_id."""
    query = select(ClinicMembership).where(
        ClinicMembership.user_id == user_id,
        ClinicMembership.is_active.is_(True),
    )
    if clinic_id:
        query = query.where(ClinicMembership.clinic_id == clinic_id)
    membership = await db.scalar(query.order_by(ClinicMembership.created_at))
    if membership is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied: active clinic staff membership required.",
        )
    if allowed_roles is not None and membership.role not in allowed_roles:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Access denied: role '{membership.role}' is not permitted for this action.",
        )
    clinic = await db.get(Clinic, membership.clinic_id)
    if clinic is None:
        raise HTTPException(status_code=404, detail="Clinic not found.")
    return membership, clinic


async def _assert_patient_in_clinic(
    db: AsyncSession, clinic_id: str, care_profile_id: str
) -> tuple[ClinicPatientAssignment, CareProfile]:
    """Verify the patient CareProfile is explicitly assigned to the caller's clinic tenant."""
    assignment = await db.scalar(
        select(ClinicPatientAssignment).where(
            ClinicPatientAssignment.clinic_id == clinic_id,
            ClinicPatientAssignment.care_profile_id == care_profile_id,
        )
    )
    if assignment is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied: patient is not assigned to this clinic.",
        )
    profile = await db.get(CareProfile, care_profile_id)
    if profile is None:
        raise HTTPException(status_code=404, detail="Patient profile not found.")
    return assignment, profile


def _serialize_inbox_for_role(
    item: CareInboxItem, *, patient_name: str, role: str
) -> dict[str, object]:
    """Enforce reception minimum-necessary privacy: redact clinical message & clinician replies."""
    is_reception = role == "reception"
    return {
        "id": item.id,
        "clinic_id": item.clinic_id,
        "care_profile_id": item.care_profile_id,
        "patient_display_name": patient_name,
        "category": item.category,
        "status": item.status,
        "priority": item.priority,
        "assigned_user_id": item.assigned_user_id,
        "assigned_role": item.assigned_role,
        "expected_response_window": item.expected_response_window,
        "callback_scheduled_at": item.callback_scheduled_at.isoformat() if item.callback_scheduled_at else None,
        "routing_note": item.routing_note,
        "clinical_redacted": is_reception,
        "subject": "Routing & Callback Request" if is_reception else item.subject,
        "patient_message": None if is_reception else item.patient_message,
        "clinician_reply": None if is_reception else item.clinician_reply,
        "reply_verified_by_doctor": item.reply_verified_by_doctor,
        "replied_at": item.replied_at.isoformat() if item.replied_at else None,
        "closed_at": item.closed_at.isoformat() if item.closed_at else None,
        "created_at": item.created_at.isoformat(),
    }


def _classify_patient_queue_bucket(
    assignment: ClinicPatientAssignment,
    open_items: list[CareInboxItem],
) -> str:
    now = datetime.now(UTC)
    if any(i.category in {"callback", "unresolved_call"} and i.status != "closed" for i in open_items):
        return "callback_due"
    if assignment.callback_due_at is not None:
        due = (
            assignment.callback_due_at
            if assignment.callback_due_at.tzinfo
            else assignment.callback_due_at.replace(tzinfo=UTC)
        )
        if due <= now:
            return "callback_due"
    if any(i.category == "question" and i.status != "closed" and not i.reply_verified_by_doctor for i in open_items):
        return "needs_reply"
    if assignment.last_contact_at is None:
        return "no_contact"
    return "up_to_date"


@router.get("/dashboard")
async def get_clinic_dashboard(
    request: Request,
    clinic_id: str | None = Query(default=None),
    search: str = Query(default="", max_length=100),
    queue_filter: str = Query(default="all", max_length=32),
    session: SessionContext = Depends(require_verified_session),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    """Doctor, staff, and minimum-visibility reception clinic dashboard."""
    membership, clinic = await _resolve_clinic_member(
        db, session.user_id, clinic_id=clinic_id, allowed_roles={"doctor", "staff", "reception"}
    )
    enforce_rate_limit(
        request,
        settings,
        bucket="clinic_read",
        limit=60,
        window_seconds=settings.rate_limit_window_seconds,
        actor_id=session.user_id,
        tenant_id=clinic.id,
    )

    assignments = list(
        (
            await db.scalars(
                select(ClinicPatientAssignment)
                .where(ClinicPatientAssignment.clinic_id == clinic.id)
                .order_by(ClinicPatientAssignment.recent_visit_at.desc())
            )
        ).all()
    )
    profile_ids = [a.care_profile_id for a in assignments]
    profiles = (
        list((await db.scalars(select(CareProfile).where(CareProfile.id.in_(profile_ids)))).all())
        if profile_ids
        else []
    )
    profile_map = {p.id: p for p in profiles}

    inbox_items = list(
        (
            await db.scalars(
                select(CareInboxItem)
                .where(CareInboxItem.clinic_id == clinic.id)
                .order_by(CareInboxItem.created_at.desc())
            )
        ).all()
    )
    inbox_by_profile: dict[str, list[CareInboxItem]] = {}
    for item in inbox_items:
        inbox_by_profile.setdefault(item.care_profile_id, []).append(item)

    needle = search.strip().lower()
    patient_rows: list[dict[str, object]] = []
    for a in assignments:
        prof = profile_map.get(a.care_profile_id)
        if prof is None:
            continue
        if needle and needle not in prof.display_name.lower() and needle not in a.visit_reason.lower():
            continue
        p_open = [i for i in inbox_by_profile.get(prof.id, []) if i.status != "closed"]
        bucket = _classify_patient_queue_bucket(a, p_open)
        if queue_filter != "all" and bucket != queue_filter:
            continue
        patient_rows.append(
            {
                "care_profile_id": prof.id,
                "display_name": prof.display_name,
                "age": prof.age if membership.role != "reception" else None,
                "recent_visit_at": a.recent_visit_at.isoformat(),
                "visit_reason": "Scheduled OPD follow-up" if membership.role == "reception" else a.visit_reason,
                "last_contact_at": a.last_contact_at.isoformat() if a.last_contact_at else None,
                "callback_due_at": a.callback_due_at.isoformat() if a.callback_due_at else None,
                "open_inbox_count": len(p_open),
                "queue_bucket": bucket,
                "clinical_redacted": membership.role == "reception",
            }
        )

    prioritized_items = sorted(
        [i for i in inbox_items if i.status != "closed"],
        key=lambda x: (_PRIORITY_RANK.get(x.priority, 9), x.created_at),
    )
    queue_serialized = [
        _serialize_inbox_for_role(
            item,
            patient_name=profile_map[item.care_profile_id].display_name
            if item.care_profile_id in profile_map
            else "Patient",
            role=membership.role,
        )
        for item in prioritized_items
    ]

    await record_audit_log(
        db,
        actor_user_id=session.user_id,
        care_profile_id=clinic.id,
        action="view_clinic_dashboard",
        resource_type="clinic",
        resource_id=clinic.id,
        details={"clinic_id": clinic.id, "role": membership.role},
    )
    await db.commit()

    return {
        "clinic": {"id": clinic.id, "slug": clinic.slug, "name": clinic.name, "phone": clinic.phone},
        "actor_role": membership.role,
        "care_boundary_notice": CARE_BOUNDARY_NOTICE,
        "patients": patient_rows,
        "recent_visits": patient_rows[:5],
        "prioritized_queue": queue_serialized,
    }


@router.get("/patients/{care_profile_id}")
async def get_clinic_patient_detail(
    care_profile_id: str,
    clinic_id: str | None = Query(default=None),
    session: SessionContext = Depends(require_verified_session),
    db: AsyncSession = Depends(get_db),
) -> dict[str, object]:
    """30-second doctor summary & longitudinal timeline (denied to reception role)."""
    membership, clinic = await _resolve_clinic_member(
        db, session.user_id, clinic_id=clinic_id, allowed_roles={"doctor", "staff"}
    )
    assignment, profile = await _assert_patient_in_clinic(db, clinic.id, care_profile_id)

    prescriptions = list(
        (
            await db.scalars(
                select(Prescription)
                .where(Prescription.care_profile_id == care_profile_id)
                .order_by(Prescription.created_at.desc())
            )
        ).all()
    )
    verified_rxs = [r for r in prescriptions if r.verification_status == "verified"]
    last_verified_rx = verified_rxs[0] if verified_rxs else None
    last_rx_regimens: list[dict[str, object]] = []
    if last_verified_rx is not None:
        regs = list(
            (
                await db.scalars(
                    select(MedicationRegimen).where(
                        MedicationRegimen.prescription_id == last_verified_rx.id
                    )
                )
            ).all()
        )
        last_rx_regimens = [
            {
                "id": reg.id,
                "brand_name": reg.brand_name,
                "salts": reg.normalized_salts_json,
                "strength": reg.strength,
                "schedule_slots": reg.schedule_slots_json,
                "timing_instruction": reg.timing_instruction,
                "course_type": reg.course_type,
                "is_active": reg.is_active,
            }
            for reg in regs
        ]

    instructions = list(
        (
            await db.scalars(
                select(ClinicianInstruction)
                .where(
                    ClinicianInstruction.care_profile_id == care_profile_id,
                    ClinicianInstruction.clinic_id == clinic.id,
                )
                .order_by(ClinicianInstruction.version.desc(), ClinicianInstruction.created_at.desc())
            )
        ).all()
    )
    symptoms = list(
        (
            await db.scalars(
                select(SymptomLog)
                .where(SymptomLog.care_profile_id == care_profile_id)
                .order_by(SymptomLog.created_at.desc())
                .limit(15)
            )
        ).all()
    )
    doses = list(
        (
            await db.scalars(
                select(DoseEvent)
                .where(DoseEvent.care_profile_id == care_profile_id)
                .order_by(DoseEvent.scheduled_date.desc())
                .limit(15)
            )
        ).all()
    )
    calls = list(
        (
            await db.scalars(
                select(CallSession)
                .where(
                    CallSession.care_profile_id == care_profile_id,
                    CallSession.namespace == "clinical",
                )
                .order_by(CallSession.created_at.desc())
                .limit(10)
            )
        ).all()
    )
    inbox_items = list(
        (
            await db.scalars(
                select(CareInboxItem)
                .where(
                    CareInboxItem.care_profile_id == care_profile_id,
                    CareInboxItem.clinic_id == clinic.id,
                )
                .order_by(CareInboxItem.created_at.desc())
            )
        ).all()
    )
    alerts = list(
        (
            await db.scalars(
                select(SafetyAlert)
                .where(SafetyAlert.care_profile_id == care_profile_id)
                .order_by(SafetyAlert.created_at.desc())
                .limit(10)
            )
        ).all()
    )

    timeline: list[dict[str, object]] = []
    for rx in prescriptions:
        timeline.append(
            {
                "id": rx.id,
                "entry_type": "prescription",
                "title": f"Prescription {rx.reference_code} — {rx.doctor_name}",
                "body": rx.notes or rx.clinic_name,
                "author": rx.doctor_name,
                "source": rx.extraction_source,
                "verification_status": rx.verification_status,
                "timestamp": (rx.verified_at or rx.created_at).isoformat(),
            }
        )
    for inst in instructions:
        timeline.append(
            {
                "id": inst.id,
                "entry_type": "clinician_instruction",
                "version": inst.version,
                "supersedes_id": inst.supersedes_id,
                "title": f"{inst.title} (v{inst.version})",
                "body": inst.instruction_text,
                "diet_notes": inst.diet_notes,
                "what_changed": inst.change_summary,
                "author": f"{inst.author_name} ({inst.author_role})",
                "source": inst.source,
                "verification_status": inst.verification_status,
                "timestamp": inst.created_at.isoformat(),
            }
        )
    for sym in symptoms:
        timeline.append(
            {
                "id": sym.id,
                "entry_type": "patient_observation",
                "title": "Urgent Symptom Reported" if sym.is_red_flag else "Patient Symptom Note",
                "body": sym.raw_text,
                "author": profile.display_name,
                "source": sym.provenance,
                "verification_status": "patient_reported",
                "timestamp": sym.created_at.isoformat(),
            }
        )
    for d in doses:
        if d.status == "scheduled":
            continue
        timeline.append(
            {
                "id": d.id,
                "entry_type": "dose_report",
                "title": f"Dose ({d.slot_label}) — {d.status}",
                "body": d.notes or f"Recorded via {d.confirmation_source}",
                "author": profile.display_name,
                "source": d.confirmation_source,
                "verification_status": "patient_reported"
                if d.status in {"confirmed_intake", "reported_missed"}
                else "unconfirmed",
                "timestamp": (d.logged_at or datetime.now(UTC)).isoformat(),
            }
        )
    for c in calls:
        timeline.append(
            {
                "id": c.id,
                "entry_type": "continuity_call",
                "title": f"Follow-up Call ({c.outcome})",
                "body": c.transcript_summary or "Structured post-visit call check-in",
                "author": "Automated Continuity Call (Patient Report)",
                "source": "patient_reported",
                "verification_status": "patient_reported"
                if c.outcome == "confirmed_taken"
                else "unconfirmed",
                "timestamp": c.updated_at.isoformat(),
            }
        )
    for q in inbox_items:
        timeline.append(
            {
                "id": q.id,
                "entry_type": "inbox_thread",
                "title": f"{q.category.title()}: {q.subject} ({q.status})",
                "body": q.patient_message,
                "clinician_reply": q.clinician_reply,
                "author": profile.display_name,
                "source": q.created_by_role,
                "verification_status": "clinician_replied" if q.reply_verified_by_doctor else "open_question",
                "timestamp": (q.replied_at or q.created_at).isoformat(),
            }
        )

    timeline.sort(key=lambda x: str(x["timestamp"]), reverse=True)

    await record_audit_log(
        db,
        actor_user_id=session.user_id,
        care_profile_id=care_profile_id,
        action="view_clinic_patient_detail",
        resource_type="care_profile",
        resource_id=care_profile_id,
        details={"clinic_id": clinic.id, "role": membership.role},
    )
    await db.commit()

    latest_verified_inst = next(
        (i for i in instructions if i.verification_status == "verified"),
        instructions[0] if instructions else None,
    )
    return {
        "clinic": {"id": clinic.id, "name": clinic.name},
        "actor_role": membership.role,
        "care_boundary_notice": CARE_BOUNDARY_NOTICE,
        "summary_30s": {
            "care_profile_id": profile.id,
            "display_name": profile.display_name,
            "age": profile.age,
            "visit_reason": assignment.visit_reason,
            "recent_visit_at": assignment.recent_visit_at.isoformat(),
            "conditions": profile.conditions_json,
            "open_questions_count": sum(1 for i in inbox_items if i.status != "closed"),
            "active_alerts_count": sum(1 for a in alerts if not a.is_acknowledged),
            "last_verified_rx_code": last_verified_rx.reference_code if last_verified_rx else None,
            "latest_instruction_title": latest_verified_inst.title if latest_verified_inst else None,
            "latest_diet_notes": latest_verified_inst.diet_notes if latest_verified_inst else "",
        },
        "last_verified_prescription": (
            {
                "id": last_verified_rx.id,
                "reference_code": last_verified_rx.reference_code,
                "doctor_name": last_verified_rx.doctor_name,
                "clinic_name": last_verified_rx.clinic_name,
                "prescribed_date": last_verified_rx.prescribed_date.isoformat(),
                "verification_status": last_verified_rx.verification_status,
                "verified_at": last_verified_rx.verified_at.isoformat()
                if last_verified_rx.verified_at
                else None,
                "regimens": last_rx_regimens,
            }
            if last_verified_rx is not None
            else None
        ),
        "instructions": [
            {
                "id": i.id,
                "version": i.version,
                "supersedes_id": i.supersedes_id,
                "title": i.title,
                "instruction_text": i.instruction_text,
                "diet_notes": i.diet_notes,
                "change_summary": i.change_summary,
                "author_name": i.author_name,
                "author_role": i.author_role,
                "source": i.source,
                "verification_status": i.verification_status,
                "created_at": i.created_at.isoformat(),
            }
            for i in instructions
        ],
        "inbox_items": [
            _serialize_inbox_for_role(item, patient_name=profile.display_name, role=membership.role)
            for item in inbox_items
        ],
        "timeline": timeline,
    }


@router.post("/patients/{care_profile_id}/instructions", status_code=status.HTTP_201_CREATED)
async def create_versioned_instruction(
    care_profile_id: str,
    payload: CreateInstructionRequest,
    request: Request,
    session: SessionContext = Depends(require_verified_session),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    """Create a separately approved, append-only instruction version (doctor only; never overwrites history)."""
    membership, clinic = await _resolve_clinic_member(
        db, session.user_id, clinic_id=payload.clinic_id, allowed_roles={"doctor"}
    )
    await _assert_patient_in_clinic(db, clinic.id, care_profile_id)
    enforce_rate_limit(
        request,
        settings,
        bucket="clinic_write",
        limit=settings.rate_limit_message_max,
        window_seconds=settings.rate_limit_window_seconds,
        actor_id=session.user_id,
        tenant_id=clinic.id,
    )

    doctor = await db.get(User, session.user_id)
    prior_rows = list(
        (
            await db.scalars(
                select(ClinicianInstruction)
                .where(
                    ClinicianInstruction.care_profile_id == care_profile_id,
                    ClinicianInstruction.clinic_id == clinic.id,
                )
                .order_by(ClinicianInstruction.version.desc())
            )
        ).all()
    )
    next_version = (prior_rows[0].version + 1) if prior_rows else 1
    supersedes_id = None
    for row in prior_rows:
        if row.verification_status == "verified" and row.title == payload.title.strip():
            row.verification_status = "superseded"
            supersedes_id = row.id
            break

    inst = ClinicianInstruction(
        care_profile_id=care_profile_id,
        clinic_id=clinic.id,
        prescription_id=payload.prescription_id,
        version=next_version,
        supersedes_id=supersedes_id,
        title=payload.title.strip(),
        instruction_text=payload.instruction_text.strip(),
        diet_notes=payload.diet_notes.strip(),
        change_summary=payload.change_summary.strip() or f"Updated to version {next_version}",
        author_user_id=session.user_id,
        author_name=doctor.display_name if doctor else "Clinician",
        author_role=membership.role,
        source="clinician_approved",
        verification_status="verified",
    )
    db.add(inst)
    await db.flush()

    await record_audit_log(
        db,
        actor_user_id=session.user_id,
        care_profile_id=care_profile_id,
        action="clinician_instruction_versioned",
        resource_type="clinician_instruction",
        resource_id=inst.id,
        details={"clinic_id": clinic.id, "version": next_version, "supersedes_id": supersedes_id},
    )
    await db.commit()

    return {
        "id": inst.id,
        "version": inst.version,
        "supersedes_id": inst.supersedes_id,
        "title": inst.title,
        "instruction_text": inst.instruction_text,
        "diet_notes": inst.diet_notes,
        "change_summary": inst.change_summary,
        "author_name": inst.author_name,
        "verification_status": inst.verification_status,
        "created_at": inst.created_at.isoformat(),
    }


@router.get("/inbox")
async def list_clinic_inbox(
    clinic_id: str | None = Query(default=None),
    status_filter: str = Query(default="all", max_length=24),
    session: SessionContext = Depends(require_verified_session),
    db: AsyncSession = Depends(get_db),
) -> dict[str, object]:
    """List clinic inbox items with tenant isolation and reception clinical redaction."""
    membership, clinic = await _resolve_clinic_member(
        db, session.user_id, clinic_id=clinic_id, allowed_roles={"doctor", "staff", "reception"}
    )
    query = select(CareInboxItem).where(CareInboxItem.clinic_id == clinic.id)
    if status_filter != "all":
        query = query.where(CareInboxItem.status == status_filter)
    items = list((await db.scalars(query.order_by(CareInboxItem.created_at.desc()))).all())

    pids = list({i.care_profile_id for i in items})
    profiles = (
        list((await db.scalars(select(CareProfile).where(CareProfile.id.in_(pids)))).all())
        if pids
        else []
    )
    pmap = {p.id: p.display_name for p in profiles}
    return {
        "clinic": {"id": clinic.id, "name": clinic.name},
        "actor_role": membership.role,
        "items": [
            _serialize_inbox_for_role(i, patient_name=pmap.get(i.care_profile_id, "Patient"), role=membership.role)
            for i in items
        ],
    }


@router.post("/inbox/{item_id}/route")
async def route_clinic_inbox_item(
    item_id: str,
    payload: RouteInboxItemRequest,
    request: Request,
    session: SessionContext = Depends(require_verified_session),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    """Route/assign owner, schedule callback window, or close an inbox item within caller's clinic."""
    membership, clinic = await _resolve_clinic_member(
        db, session.user_id, allowed_roles={"doctor", "staff", "reception"}
    )
    item = await db.get(CareInboxItem, item_id)
    if item is None or item.clinic_id != clinic.id:
        raise HTTPException(status_code=403, detail="Access denied or inbox item not in clinic.")

    enforce_rate_limit(
        request,
        settings,
        bucket="clinic_route",
        limit=settings.rate_limit_message_max,
        window_seconds=settings.rate_limit_window_seconds,
        actor_id=session.user_id,
        tenant_id=clinic.id,
    )

    if payload.assigned_user_id:
        assignee_mem = await db.scalar(
            select(ClinicMembership).where(
                ClinicMembership.clinic_id == clinic.id,
                ClinicMembership.user_id == payload.assigned_user_id,
                ClinicMembership.is_active.is_(True),
            )
        )
        if assignee_mem is None:
            raise HTTPException(status_code=400, detail="Assigned user is not an active member of this clinic.")
        item.assigned_user_id = assignee_mem.user_id
        item.assigned_role = assignee_mem.role

    item.status = payload.status
    if payload.priority:
        item.priority = payload.priority
    if payload.callback_scheduled_at is not None:
        item.callback_scheduled_at = payload.callback_scheduled_at
    item.expected_response_window = payload.expected_response_window.strip()
    if payload.routing_note.strip():
        item.routing_note = payload.routing_note.strip()
    if payload.status == "closed":
        item.closed_at = datetime.now(UTC)
    item.updated_at = datetime.now(UTC)

    await record_audit_log(
        db,
        actor_user_id=session.user_id,
        care_profile_id=item.care_profile_id,
        action="clinic_inbox_routed",
        resource_type="care_inbox_item",
        resource_id=item.id,
        details={"clinic_id": clinic.id, "status": item.status, "actor_role": membership.role},
    )
    await db.commit()
    profile = await db.get(CareProfile, item.care_profile_id)
    return _serialize_inbox_for_role(
        item, patient_name=profile.display_name if profile else "Patient", role=membership.role
    )


@router.post("/inbox/{item_id}/reply")
async def doctor_reply_inbox_item(
    item_id: str,
    payload: DoctorReplyRequest,
    request: Request,
    session: SessionContext = Depends(require_verified_session),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    """Clinician-approved reply (doctor role only; chat never silently modifies active prescriptions)."""
    membership, clinic = await _resolve_clinic_member(
        db, session.user_id, allowed_roles={"doctor"}
    )
    item = await db.get(CareInboxItem, item_id)
    if item is None or item.clinic_id != clinic.id:
        raise HTTPException(status_code=403, detail="Access denied or inbox item not in clinic.")

    enforce_rate_limit(
        request,
        settings,
        bucket="clinic_reply",
        limit=settings.rate_limit_message_max,
        window_seconds=settings.rate_limit_window_seconds,
        actor_id=session.user_id,
        tenant_id=clinic.id,
    )

    now = datetime.now(UTC)
    item.clinician_reply = payload.reply_text.strip()
    item.reply_author_id = session.user_id
    item.reply_verified_by_doctor = True
    item.replied_at = now
    item.updated_at = now
    if payload.close_item:
        item.status = "closed"
        item.closed_at = now

    assignment = await db.scalar(
        select(ClinicPatientAssignment).where(
            ClinicPatientAssignment.clinic_id == clinic.id,
            ClinicPatientAssignment.care_profile_id == item.care_profile_id,
        )
    )
    if assignment is not None:
        assignment.last_contact_at = now

    created_instruction = None
    if payload.create_instruction:
        doctor = await db.get(User, session.user_id)
        prior_rows = list(
            (
                await db.scalars(
                    select(ClinicianInstruction)
                    .where(
                        ClinicianInstruction.care_profile_id == item.care_profile_id,
                        ClinicianInstruction.clinic_id == clinic.id,
                    )
                    .order_by(ClinicianInstruction.version.desc())
                )
            ).all()
        )
        next_ver = (prior_rows[0].version + 1) if prior_rows else 1
        supersedes_id = None
        for r in prior_rows:
            if r.verification_status == "verified" and r.title == payload.instruction_title.strip():
                r.verification_status = "superseded"
                supersedes_id = r.id
                break
        inst = ClinicianInstruction(
            care_profile_id=item.care_profile_id,
            clinic_id=clinic.id,
            version=next_ver,
            supersedes_id=supersedes_id,
            title=payload.instruction_title.strip(),
            instruction_text=payload.reply_text.strip(),
            diet_notes=payload.diet_notes.strip(),
            change_summary=payload.change_summary.strip(),
            author_user_id=session.user_id,
            author_name=doctor.display_name if doctor else "Clinician",
            author_role="doctor",
            source="clinician_approved",
            verification_status="verified",
        )
        db.add(inst)
        await db.flush()
        created_instruction = {"id": inst.id, "version": inst.version, "title": inst.title}

    await record_audit_log(
        db,
        actor_user_id=session.user_id,
        care_profile_id=item.care_profile_id,
        action="clinic_doctor_replied",
        resource_type="care_inbox_item",
        resource_id=item.id,
        details={"clinic_id": clinic.id, "created_instruction": bool(created_instruction)},
    )
    await db.commit()
    profile = await db.get(CareProfile, item.care_profile_id)
    return {
        "item": _serialize_inbox_for_role(
            item, patient_name=profile.display_name if profile else "Patient", role=membership.role
        ),
        "created_instruction": created_instruction,
    }


@router.post("/patient-questions", status_code=status.HTTP_201_CREATED)
async def submit_patient_or_caregiver_question(
    payload: PatientQuestionRequest,
    request: Request,
    session: SessionContext = Depends(require_verified_session),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    """Allow verified patient or active consented caregiver to send a question or callback request."""
    enforce_rate_limit(
        request,
        settings,
        bucket="patient_question",
        limit=settings.rate_limit_message_max,
        window_seconds=settings.rate_limit_window_seconds,
        actor_id=session.user_id,
        tenant_id=payload.clinic_id,
    )
    profile = await assert_profile_access(
        db, session.user_id, payload.care_profile_id, required_permission="can_view_adherence"
    )
    assignment, _ = await _assert_patient_in_clinic(db, payload.clinic_id, payload.care_profile_id)

    role_label = "patient"
    if profile.owner_user_id != session.user_id:
        mem = await db.scalar(
            select(CareCircleMembership).where(
                CareCircleMembership.care_profile_id == profile.id,
                CareCircleMembership.caregiver_user_id == session.user_id,
                CareCircleMembership.status == "active",
            )
        )
        if mem is None:
            raise HTTPException(status_code=403, detail="Active CareCircle consent required.")
        role_label = "caregiver"

    item = CareInboxItem(
        clinic_id=payload.clinic_id,
        care_profile_id=profile.id,
        created_by_user_id=session.user_id,
        created_by_role=role_label,
        category=payload.category,
        status="open",
        priority="callback_due" if payload.category == "callback" else "needs_reply",
        assigned_user_id=assignment.assigned_doctor_id,
        assigned_role="doctor",
        expected_response_window=payload.preferred_window.strip(),
        subject=payload.subject.strip(),
        patient_message=payload.message.strip(),
    )
    db.add(item)
    await db.flush()
    await record_audit_log(
        db,
        actor_user_id=session.user_id,
        care_profile_id=profile.id,
        action="patient_inbox_submitted",
        resource_type="care_inbox_item",
        resource_id=item.id,
        details={"clinic_id": payload.clinic_id, "category": payload.category, "by": role_label},
    )
    await db.commit()
    return {
        "id": item.id,
        "clinic_id": item.clinic_id,
        "category": item.category,
        "status": item.status,
        "expected_response_window": item.expected_response_window,
        "care_boundary_notice": CARE_BOUNDARY_NOTICE,
    }


@router.get("/patient-questions/{care_profile_id}")
async def list_patient_questions_and_instructions(
    care_profile_id: str,
    session: SessionContext = Depends(require_verified_session),
    db: AsyncSession = Depends(get_db),
) -> dict[str, object]:
    """Return questions, clinician-approved replies, and versioned instructions for authorized patient/caregiver."""
    await assert_profile_access(
        db, session.user_id, care_profile_id, required_permission="can_view_adherence"
    )
    items = list(
        (
            await db.scalars(
                select(CareInboxItem)
                .where(CareInboxItem.care_profile_id == care_profile_id)
                .order_by(CareInboxItem.created_at.desc())
            )
        ).all()
    )
    instructions = list(
        (
            await db.scalars(
                select(ClinicianInstruction)
                .where(ClinicianInstruction.care_profile_id == care_profile_id)
                .order_by(ClinicianInstruction.version.desc(), ClinicianInstruction.created_at.desc())
            )
        ).all()
    )
    await record_audit_log(
        db,
        actor_user_id=session.user_id,
        care_profile_id=care_profile_id,
        action="patient_portal_continuity_view",
        resource_type="care_profile",
        resource_id=care_profile_id,
    )
    await db.commit()
    return {
        "care_boundary_notice": CARE_BOUNDARY_NOTICE,
        "questions": [
            {
                "id": q.id,
                "clinic_id": q.clinic_id,
                "category": q.category,
                "status": q.status,
                "subject": q.subject,
                "patient_message": q.patient_message,
                "clinician_reply": q.clinician_reply,
                "reply_verified_by_doctor": q.reply_verified_by_doctor,
                "expected_response_window": q.expected_response_window,
                "created_at": q.created_at.isoformat(),
                "replied_at": q.replied_at.isoformat() if q.replied_at else None,
            }
            for q in items
        ],
        "instructions": [
            {
                "id": i.id,
                "version": i.version,
                "supersedes_id": i.supersedes_id,
                "title": i.title,
                "instruction_text": i.instruction_text,
                "diet_notes": i.diet_notes,
                "change_summary": i.change_summary,
                "author_name": i.author_name,
                "source": i.source,
                "verification_status": i.verification_status,
                "created_at": i.created_at.isoformat(),
            }
            for i in instructions
        ],
    }


@router.post("/patients/{care_profile_id}/calls/simulate")
async def simulate_clinic_follow_up_call(
    care_profile_id: str,
    payload: ClinicCallStepRequest,
    request: Request,
    clinic_id: str | None = Query(default=None),
    session: SessionContext = Depends(require_verified_session),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    """Authenticated clinical continuity phone simulator honoring identity & intake confirmation gates."""
    membership, clinic = await _resolve_clinic_member(
        db, session.user_id, clinic_id=clinic_id, allowed_roles={"doctor", "staff"}
    )
    assignment, profile = await _assert_patient_in_clinic(db, clinic.id, care_profile_id)
    enforce_rate_limit(
        request,
        settings,
        bucket="clinic_call_sim",
        limit=settings.rate_limit_message_max,
        window_seconds=settings.rate_limit_window_seconds,
        actor_id=session.user_id,
        tenant_id=clinic.id,
    )

    today = date.today()
    dose = await db.scalar(
        select(DoseEvent)
        .where(DoseEvent.care_profile_id == care_profile_id, DoseEvent.scheduled_date == today)
        .order_by(DoseEvent.scheduled_time_label)
    )
    reg = await db.get(MedicationRegimen, dose.regimen_id) if dose else None
    med_label = f"{reg.brand_name} {reg.strength}".strip() if reg else "morning medicine"

    call: CallSession | None = None
    if payload.call_session_id:
        call = await db.get(CallSession, payload.call_session_id)
        if call is None or call.care_profile_id != care_profile_id or call.clinic_id != clinic.id:
            raise HTTPException(status_code=403, detail="Call session does not belong to this patient/clinic.")
        # Event deduplication for out-of-order / duplicate synthetic telephony callbacks
        if payload.event_id and call.last_event_id == payload.event_id:
            return {
                "call_session_id": call.id,
                "outcome": call.outcome,
                "duplicate_ignored": True,
                "dose_status": dose.status if dose else None,
            }

    if call is None or payload.action == "start":
        call = CallSession(
            namespace="clinical",
            clinic_id=clinic.id,
            care_profile_id=care_profile_id,
            call_type="mock_ivr",
            identity_verified=False,
            current_step="identity_check",
            regimen_id=reg.id if reg else None,
            dose_event_id=dose.id if dose else None,
            outcome="pending",
            last_event_id=payload.event_id or None,
        )
        db.add(call)
        await db.commit()
        return {
            "call_session_id": call.id,
            "step": call.current_step,
            "identity_verified": False,
            "outcome": call.outcome,
            "prompt_hi": f"Namaste, main {clinic.name} CareRakho se bol raha hoon. Suraksha ke liye apna janam-varsh ya last 2 phone digits confirm karein.",
            "prompt_en": f"Hello from {clinic.name}. Please verify your identity digits before we share medicine details.",
        }

    if payload.action == "verify_identity":
        if len(payload.identity_digits.strip()) < 2:
            raise HTTPException(status_code=400, detail="Enter valid 2-4 identity verification digits.")
        call.identity_verified = True
        call.current_step = "dose_question"
        call.last_event_id = payload.event_id or call.last_event_id
        call.updated_at = datetime.now(UTC)
        await db.commit()
        return {
            "call_session_id": call.id,
            "step": call.current_step,
            "identity_verified": True,
            "outcome": call.outcome,
            "prompt_hi": f"{profile.display_name} ji, kya aapne aaj subah ki {med_label} le li hai? Haan ke liye 1, abhi leni hai ke liye 2, nahi li ke liye 3, ya doctor callback ke liye 9 dabayein.",
            "prompt_en": f"Have you taken today's {med_label}? Press 1 Taken, 2 Not yet, 3 Missed, or 9 Clinic Callback.",
        }

    if not call.identity_verified:
        raise HTTPException(status_code=403, detail="Identity verification required before medicine disclosure.")

    text = payload.utterance.strip().lower()
    digit = payload.keypad_digit.strip()
    now = datetime.now(UTC)
    call.last_event_id = payload.event_id or call.last_event_id
    call.updated_at = now

    if payload.action in {"silence", "disconnect"}:
        call.outcome = "silence_no_answer"
        call.pending_confirmation = False
        if dose is not None and dose.status == "scheduled":
            dose.status = resolve_dose_transition(dose.status, "timeout")
        await db.commit()
        return {
            "call_session_id": call.id,
            "outcome": call.outcome,
            "dose_status": dose.status if dose else None,
            "note": "Silence/disconnect never marks dose as taken.",
        }

    if payload.action == "confirm_readback" or (call.pending_confirmation and (digit == "1" or "haan" in text or "confirm" in text)):
        if call.outcome == "confirmed_taken":
            return {"call_session_id": call.id, "outcome": call.outcome, "dose_status": dose.status if dose else None, "idempotent": True}
        call.outcome = "confirmed_taken"
        call.pending_confirmation = False
        call.current_step = "completed"
        call.transcript_summary = f"Confirmed after readback: {med_label}"
        assignment.last_contact_at = now
        if dose is not None and dose.status != "confirmed_intake":
            dose.status = resolve_dose_transition(dose.status, "confirm")
            dose.confirmation_source = "voice"
            dose.logged_at = now
        await db.commit()
        return {"call_session_id": call.id, "outcome": call.outcome, "dose_status": dose.status if dose else None}

    if digit == "9" or "callback" in text or "doctor" in text:
        call.outcome = "callback_requested"
        call.current_step = "completed"
        call.transcript_summary = "Patient requested clinician callback"
        inbox_item = CareInboxItem(
            clinic_id=clinic.id,
            care_profile_id=care_profile_id,
            created_by_user_id=session.user_id,
            created_by_role="system_call",
            category="callback",
            status="open",
            priority="callback_due",
            assigned_user_id=assignment.assigned_doctor_id,
            assigned_role="doctor",
            expected_response_window="Next OPD session / same day callback (Not 24/7)",
            subject=f"Phone Callback Requested — {med_label}",
            patient_message=payload.utterance.strip() or "Patient requested doctor callback during follow-up call.",
        )
        db.add(inbox_item)
        await db.flush()
        await db.commit()
        return {"call_session_id": call.id, "outcome": call.outcome, "inbox_item_id": inbox_item.id}

    if "abhi leni hai" in text or "baad mein" in text or "not yet" in text or digit == "2":
        call.outcome = "not_yet_taken"
        call.pending_confirmation = False
        call.transcript_summary = f"Not yet taken: {payload.utterance or 'Keypad 2'}"
        await db.commit()
        return {"call_session_id": call.id, "outcome": call.outcome, "dose_status": dose.status if dose else None}

    if "miss" in text or "nahi li" in text or digit == "3":
        call.outcome = "explicitly_missed"
        call.pending_confirmation = False
        if dose is not None:
            dose.status = resolve_dose_transition(dose.status, "miss")
            dose.confirmation_source = "voice"
            dose.logged_at = now
        await db.commit()
        return {"call_session_id": call.id, "outcome": call.outcome, "dose_status": dose.status if dose else None}

    if digit == "1" or ("le li" in text or "taken" in text):
        call.outcome = "awaiting_readback"
        call.pending_confirmation = True
        call.current_step = "readback_confirm"
        await db.commit()
        return {
            "call_session_id": call.id,
            "outcome": call.outcome,
            "needs_readback_confirmation": True,
            "prompt_hi": f"Confirm karein: aapne aaj ki {med_label} le li hai? Confirm ke liye 1 dabayein.",
            "prompt_en": f"Please confirm read-back: you took today's {med_label}? Press 1 or confirm.",
            "dose_status": dose.status if dose else None,
        }

    call.outcome = "unresolved_ambiguous"
    await db.commit()
    return {"call_session_id": call.id, "outcome": call.outcome, "dose_status": dose.status if dose else None}
