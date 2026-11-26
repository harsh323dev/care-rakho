"""CareMemory longitudinal health passport timeline with explicit provenance."""

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.db.models import AuditLog, ChannelEvent, Prescription, SafetyAlert, SymptomLog
from app.modules.carecircle.permissions import assert_profile_access

router = APIRouter(prefix="/api/v1/profiles", tags=["carememory"])


@router.get("/{care_profile_id}/timeline")
async def get_care_memory_timeline(
    care_profile_id: str,
    actor_user_id: str = Query(...),
    db: AsyncSession = Depends(get_db),
) -> dict[str, object]:
    """Return longitudinal patient history distinguishing verified, patient-reported, and draft records."""
    await assert_profile_access(
        db, actor_user_id, care_profile_id, required_permission="can_view_adherence"
    )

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
