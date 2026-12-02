"""CareRecovery dose adherence tracking and symptom red-flag evaluation routes."""

from datetime import UTC, date, datetime

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import record_audit_log
from app.core.config import Settings, get_settings
from app.core.database import get_db
from app.core.security import resolve_actor_user_id
from app.db.models import (
    CareProfile,
    DoseEvent,
    MedicationRegimen,
    SafetyAlert,
    SymptomLog,
)
from app.modules.carecircle.permissions import assert_profile_access
from app.modules.carerecovery.rules import resolve_dose_transition
from app.modules.caresafe.rules import evaluate_symptom_red_flags

router = APIRouter(prefix="/api/v1", tags=["carerecovery"])


class DoseLogRequest(BaseModel):
    """Explicit patient or assisted confirmation/miss action."""

    actor_user_id: str
    action: str  # confirm | miss | skip_sos | ambiguous
    source: str = "button"
    notes: str = ""


class SymptomReportRequest(BaseModel):
    """Patient-reported symptom payload checked deterministically for red flags."""

    actor_user_id: str
    raw_text: str


@router.get("/profiles/{care_profile_id}/today")
async def get_today_care_view(
    care_profile_id: str,
    request: Request,
    actor_user_id: str = Query(default=""),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    """Return today's scheduled/logged doses, active medicines, and active safety alerts."""
    resolved_actor = resolve_actor_user_id(request, settings, actor_user_id)
    profile = await assert_profile_access(
        db, resolved_actor, care_profile_id, required_permission="can_view_adherence"
    )
    today = date.today()
    regimens = list(
        (
            await db.scalars(
                select(MedicationRegimen).where(
                    MedicationRegimen.care_profile_id == care_profile_id,
                    MedicationRegimen.is_active.is_(True),
                )
            )
        ).all()
    )
    regimen_map = {r.id: r for r in regimens}

    doses = list(
        (
            await db.scalars(
                select(DoseEvent)
                .where(
                    DoseEvent.care_profile_id == care_profile_id,
                    DoseEvent.scheduled_date == today,
                )
                .order_by(DoseEvent.scheduled_time_label)
            )
        ).all()
    )

    alerts = list(
        (
            await db.scalars(
                select(SafetyAlert)
                .where(
                    SafetyAlert.care_profile_id == care_profile_id,
                    SafetyAlert.is_acknowledged.is_(False),
                )
                .order_by(SafetyAlert.created_at.desc())
            )
        ).all()
    )

    return {
        "care_profile": {
            "id": profile.id,
            "display_name": profile.display_name,
            "age": profile.age,
            "emergency_contact": profile.emergency_contact,
            "conditions": profile.conditions_json,
        },
        "doses": [
            {
                "id": d.id,
                "regimen_id": d.regimen_id,
                "brand_name": regimen_map[d.regimen_id].brand_name if d.regimen_id in regimen_map else "Medicine",
                "salts": regimen_map[d.regimen_id].normalized_salts_json if d.regimen_id in regimen_map else [],
                "strength": regimen_map[d.regimen_id].strength if d.regimen_id in regimen_map else "",
                "purpose_en": regimen_map[d.regimen_id].purpose_en if d.regimen_id in regimen_map else "",
                "purpose_hi": regimen_map[d.regimen_id].purpose_hi if d.regimen_id in regimen_map else "",
                "timing_instruction": regimen_map[d.regimen_id].timing_instruction if d.regimen_id in regimen_map else "",
                "slot_label": d.slot_label,
                "scheduled_time_label": d.scheduled_time_label,
                "status": d.status,
                "confirmation_source": d.confirmation_source,
            }
            for d in doses
        ],
        "active_regimens": [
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
                "remaining_units": r.remaining_units,
                "jan_aushadhi_note": r.jan_aushadhi_note,
            }
            for r in regimens
        ],
        "alerts": [
            {
                "id": a.id,
                "alert_type": a.alert_type,
                "severity": a.severity,
                "title": a.title,
                "message_en": a.message_en,
                "message_hi": a.message_hi,
                "source_citation": a.source_citation,
                "created_at": a.created_at.isoformat(),
            }
            for a in alerts
        ],
    }


@router.post("/dose-events/{dose_event_id}/log")
async def log_dose_event(
    dose_event_id: str,
    payload: DoseLogRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    """Update dose adherence state strictly; ambiguous input never confirms intake."""
    resolved_actor = resolve_actor_user_id(request, settings, payload.actor_user_id)
    dose = await db.get(DoseEvent, dose_event_id)
    if dose is None:
        raise HTTPException(status_code=404, detail="Dose event not found.")

    await assert_profile_access(
        db, resolved_actor, dose.care_profile_id, required_permission="can_view_adherence"
    )

    try:
        next_status = resolve_dose_transition(dose.status, payload.action)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    previous_status = dose.status
    dose.status = next_status
    dose.confirmation_source = payload.source
    dose.notes = payload.notes
    dose.logged_at = datetime.now(UTC)

    regimen = await db.get(MedicationRegimen, dose.regimen_id)
    if (
        next_status == "confirmed_intake"
        and previous_status != "confirmed_intake"
        and regimen is not None
        and regimen.remaining_units is not None
        and regimen.remaining_units > 0
    ):
        regimen.remaining_units -= 1

    # Clear active dose reminder / caretaker escalation alerts once dose status is explicitly updated
    if next_status in {"confirmed_intake", "reported_missed"}:
        open_alerts = list(
            (
                await db.scalars(
                    select(SafetyAlert).where(
                        SafetyAlert.care_profile_id == dose.care_profile_id,
                        SafetyAlert.is_acknowledged.is_(False),
                        SafetyAlert.alert_type == "missed_dose",
                    )
                )
            ).all()
        )
        for al in open_alerts:
            al.is_acknowledged = True
            al.acknowledged_by_user_id = resolved_actor

    if next_status == "reported_missed" and regimen is not None:
        db.add(
            SafetyAlert(
                care_profile_id=dose.care_profile_id,
                alert_type="missed_dose",
                severity="info",
                title=f"Missed Dose Logged: {regimen.brand_name}",
                message_en=(
                    f"{regimen.brand_name} ({dose.slot_label}) was marked missed. "
                    "Do not double the next dose unless advised by a doctor."
                ),
                message_hi=(
                    f"{regimen.brand_name} ({dose.slot_label}) miss hui hai. Agli baar "
                    "double goli na lein; doctor ki salah follow karein."
                ),
                source_citation="CareRecovery Adherence Log",
            )
        )

    await record_audit_log(
        db,
        actor_user_id=resolved_actor,
        care_profile_id=dose.care_profile_id,
        action="dose_logged",
        resource_type="dose_event",
        resource_id=dose.id,
        details={"previous_status": previous_status, "next_status": next_status, "source": payload.source},
    )
    await db.commit()
    return {"id": dose.id, "status": dose.status, "logged_at": dose.logged_at.isoformat()}


@router.post("/profiles/{care_profile_id}/symptoms")
async def report_symptom(
    care_profile_id: str,
    payload: SymptomReportRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    """Record symptom and immediately emit CareSafe urgent alert when red flags match."""
    resolved_actor = resolve_actor_user_id(request, settings, payload.actor_user_id)
    profile: CareProfile = await assert_profile_access(
        db, resolved_actor, care_profile_id, required_permission="can_receive_alerts"
    )
    is_red_flag, reasons, finding = evaluate_symptom_red_flags(payload.raw_text)

    symptom = SymptomLog(
        care_profile_id=care_profile_id,
        raw_text=payload.raw_text.strip(),
        detected_symptoms_json=reasons,
        is_red_flag=is_red_flag,
        provenance="patient_reported",
    )
    db.add(symptom)

    created_alert = None
    if is_red_flag and finding is not None:
        alert = SafetyAlert(
            care_profile_id=care_profile_id,
            alert_type=finding.alert_type,
            severity=finding.severity,
            title=finding.title,
            message_en=finding.message_en,
            message_hi=finding.message_hi,
            source_citation=finding.source_citation,
        )
        db.add(alert)
        await db.flush()
        created_alert = {
            "id": alert.id,
            "severity": alert.severity,
            "title": alert.title,
            "message_en": alert.message_en,
            "message_hi": alert.message_hi,
            "emergency_contact": profile.emergency_contact,
        }

    await record_audit_log(
        db,
        actor_user_id=resolved_actor,
        care_profile_id=care_profile_id,
        action="symptom_logged",
        resource_type="symptom_log",
        resource_id=symptom.id,
        details={"is_red_flag": is_red_flag, "reasons": reasons},
    )
    await db.commit()

    return {
        "symptom_id": symptom.id,
        "is_red_flag": is_red_flag,
        "reasons": reasons,
        "urgent_guidance": created_alert,
    }
