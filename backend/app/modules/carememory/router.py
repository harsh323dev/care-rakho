"""CareMemory longitudinal health passport timeline with explicit provenance."""

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import record_audit_log
from app.core.config import Settings, get_settings
from app.core.database import get_db
from app.core.security import resolve_actor_user_id
from app.db.models import AuditLog, ChannelEvent, Prescription, SafetyAlert, SymptomLog
from app.modules.carecircle.permissions import assert_profile_access

router = APIRouter(prefix="/api/v1/profiles", tags=["carememory"])


@router.get("/{care_profile_id}/timeline")
async def get_care_memory_timeline(
    care_profile_id: str,
    request: Request,
    actor_user_id: str = Query(default=""),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    """Return longitudinal patient history distinguishing verified, patient-reported, and draft records."""
    resolved_actor = resolve_actor_user_id(request, settings, actor_user_id)
    await assert_profile_access(
        db, resolved_actor, care_profile_id, required_permission="can_view_adherence"
    )
    await record_audit_log(
        db,
        actor_user_id=resolved_actor,
        care_profile_id=care_profile_id,
        action="view_care_memory_timeline",
        resource_type="care_profile",
        resource_id=care_profile_id,
    )
    await db.commit()

    prescriptions = list(
        (
            await db.scalars(
                select(Prescription)
                .where(Prescription.care_profile_id == care_profile_id)
                .order_by(Prescription.created_at.desc())
            )
        ).all()
    )
    symptoms = list(
        (
            await db.scalars(
                select(SymptomLog)
                .where(SymptomLog.care_profile_id == care_profile_id)
                .order_by(SymptomLog.created_at.desc())
            )
        ).all()
    )
    alerts = list(
        (
            await db.scalars(
                select(SafetyAlert)
                .where(SafetyAlert.care_profile_id == care_profile_id)
                .order_by(SafetyAlert.created_at.desc())
            )
        ).all()
    )
    audits = list(
        (
            await db.scalars(
                select(AuditLog)
                .where(AuditLog.care_profile_id == care_profile_id)
                .order_by(AuditLog.created_at.desc())
                .limit(20)
            )
        ).all()
    )
    channel_events = list(
        (
            await db.scalars(
                select(ChannelEvent)
                .where(ChannelEvent.care_profile_id == care_profile_id)
                .order_by(ChannelEvent.created_at.desc())
                .limit(20)
            )
        ).all()
    )

    events: list[dict[str, object]] = []
    for rx in prescriptions:
        provenance = (
            "clinical_verified"
            if rx.verification_status == "verified"
            else "ai_extracted_unverified"
        )
        events.append(
            {
                "id": rx.id,
                "category": "prescription",
                "title": f"Prescription {rx.reference_code} — {rx.doctor_name}",
                "summary": f"{rx.clinic_name} ({rx.verification_status})",
                "provenance": provenance,
                "timestamp": rx.created_at.isoformat(),
            }
        )
    for s in symptoms:
        events.append(
            {
                "id": s.id,
                "category": "symptom",
                "title": "Urgent Symptom Reported" if s.is_red_flag else "Symptom Note",
                "summary": s.raw_text,
                "provenance": s.provenance,
                "timestamp": s.created_at.isoformat(),
            }
        )
    for a in alerts:
        events.append(
            {
                "id": a.id,
                "category": "safety_alert",
                "title": a.title,
                "summary": a.message_en,
                "provenance": "deterministic_caresafe",
                "timestamp": a.created_at.isoformat(),
            }
        )
    for c in channel_events:
        events.append(
            {
                "id": c.id,
                "category": f"channel_{c.channel}",
                "title": f"{c.channel.replace('_', ' ').title()} ({c.message_type})",
                "summary": c.inbound_text or c.response_text,
                "provenance": f"{c.channel}:{c.status}",
                "timestamp": c.created_at.isoformat(),
            }
        )

    events.sort(key=lambda item: str(item["timestamp"]), reverse=True)

    return {
        "care_profile_id": care_profile_id,
        "events": events,
        "recent_audit_logs": [
            {
                "id": log.id,
                "action": log.action,
                "resource_type": log.resource_type,
                "created_at": log.created_at.isoformat(),
            }
            for log in audits
        ],
    }
