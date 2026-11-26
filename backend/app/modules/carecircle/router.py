"""CareCircle multi-patient Family Circle dashboard and consent management routes."""

from datetime import UTC, date, datetime

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import record_audit_log
from app.core.database import get_db
from app.db.models import (
    CareCircleMembership,
    CareProfile,
    DoseEvent,
    PatientAllergy,
    Prescription,
    SafetyAlert,
    User,
)

router = APIRouter(prefix="/api/v1/family", tags=["carecircle"])


class ConsentUpdateRequest(BaseModel):
    """Granular permission and status update controlled strictly by profile owner."""

    actor_user_id: str
    can_view_adherence: bool | None = None
    can_receive_alerts: bool | None = None
    can_verify_rx: bool | None = None
    can_view_documents: bool | None = None
    status: str | None = None  # active | revoked


@router.get("/overview")
async def get_family_overview(
    actor_user_id: str | None = Query(default=None),
    db: AsyncSession = Depends(get_db),
) -> dict[str, object]:
    """Return available demo users plus all CareProfiles visible to the active actor."""
    users = list((await db.scalars(select(User).order_by(User.created_at))).all())
    if not users:
        return {"users": [], "active_actor": None, "members": []}

    actor = next((u for u in users if u.id == actor_user_id or u.slug == actor_user_id), users[0])
    profiles = list((await db.scalars(select(CareProfile).order_by(CareProfile.created_at))).all())
    memberships = list(
        (
            await db.scalars(
                select(CareCircleMembership).where(
                    CareCircleMembership.caregiver_user_id == actor.id
                )
            )
        ).all()
    )
    membership_by_profile = {m.care_profile_id: m for m in memberships}

    today = date.today()
    all_today_doses = list(
        (await db.scalars(select(DoseEvent).where(DoseEvent.scheduled_date == today))).all()
    )
    all_alerts = list(
        (
            await db.scalars(
                select(SafetyAlert).order_by(SafetyAlert.created_at.desc())
            )
        ).all()
    )
    all_allergies = list((await db.scalars(select(PatientAllergy))).all())
    all_rx = list((await db.scalars(select(Prescription))).all())

    member_cards: list[dict[str, object]] = []
    for profile in profiles:
        is_owner = profile.owner_user_id == actor.id
        membership = membership_by_profile.get(profile.id)

        # Include owned profile and any profile where actor has a CareCircle membership record
        if not is_owner and membership is None:
            continue

        consent_active = is_owner or (membership is not None and membership.status == "active")
        can_view_adherence = is_owner or (consent_active and membership.can_view_adherence)
        can_receive_alerts = is_owner or (consent_active and membership.can_receive_alerts)

        profile_doses = [d for d in all_today_doses if d.care_profile_id == profile.id]
        profile_alerts = [
            a
            for a in all_alerts
            if a.care_profile_id == profile.id and not a.is_acknowledged
        ]
        pending_rx_count = sum(
            1
            for rx in all_rx
            if rx.care_profile_id == profile.id and rx.verification_status == "pending_verification"
        )
        allergies = [
            a.substance_name for a in all_allergies if a.care_profile_id == profile.id
        ]

        dose_summary = (
            {
                "total": len(profile_doses),
                "confirmed": sum(1 for d in profile_doses if d.status == "confirmed_intake"),
                "missed": sum(1 for d in profile_doses if d.status == "reported_missed"),
                "unconfirmed": sum(
                    1
                    for d in profile_doses
                    if d.status in {"unconfirmed_intake", "scheduled"}
                ),
            }
            if can_view_adherence
            else None
        )

        visible_alerts = (
            [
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
                for a in profile_alerts
            ]
            if can_receive_alerts
            else []
        )

        # Also fetch owner's caregiver memberships so owner can toggle permissions when acting as self
        owner_grants = []
        if is_owner:
            grants = list(
                (
                    await db.scalars(
                        select(CareCircleMembership).where(
                            CareCircleMembership.care_profile_id == profile.id
                        )
                    )
                ).all()
            )
            users_by_id = {u.id: u for u in users}
            for g in grants:
                cg = users_by_id.get(g.caregiver_user_id)
                owner_grants.append(
                    {
                        "membership_id": g.id,
                        "caregiver_name": cg.display_name if cg else "Family Member",
                        "relationship_label": g.relationship_label,
                        "status": g.status,
                        "can_view_adherence": g.can_view_adherence,
                        "can_receive_alerts": g.can_receive_alerts,
                        "can_verify_rx": g.can_verify_rx,
                        "can_view_documents": g.can_view_documents,
                    }
                )

        member_cards.append(
            {
                "care_profile_id": profile.id,
                "slug": profile.slug,
                "display_name": profile.display_name,
                "age": profile.age,
                "relationship_label": "My Health" if is_owner else profile.relationship_label,
                "is_owner": is_owner,
                "consent_active": consent_active,
                "conditions": profile.conditions_json,
                "allergies": allergies if consent_active else [],
                "emergency_contact": profile.emergency_contact,
                "pending_rx_count": pending_rx_count if consent_active else 0,
                "dose_summary": dose_summary,
                "alerts": visible_alerts,
                "permissions": (
                    {
                        "can_view_adherence": True,
                        "can_receive_alerts": True,
                        "can_verify_rx": True,
                        "can_view_documents": True,
                    }
                    if is_owner
                    else {
                        "can_view_adherence": bool(membership and consent_active and membership.can_view_adherence),
                        "can_receive_alerts": bool(membership and consent_active and membership.can_receive_alerts),
                        "can_verify_rx": bool(membership and consent_active and membership.can_verify_rx),
                        "can_view_documents": bool(membership and consent_active and membership.can_view_documents),
                    }
                ),
                "caregiver_grants": owner_grants,
            }
        )

    return {
        "users": [
            {
                "id": u.id,
                "slug": u.slug,
                "display_name": u.display_name,
                "preferred_language": u.preferred_language,
            }
            for u in users
        ],
        "active_actor": {
            "id": actor.id,
            "slug": actor.slug,
            "display_name": actor.display_name,
            "preferred_language": actor.preferred_language,
        },
        "members": member_cards,
    }


@router.patch("/consents/{membership_id}")
async def update_care_circle_consent(
    membership_id: str,
    payload: ConsentUpdateRequest,
    db: AsyncSession = Depends(get_db),
) -> dict[str, object]:
    """Update or immediately revoke CareCircle permissions (owner-only action)."""
    membership = await db.get(CareCircleMembership, membership_id)
    if membership is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Membership not found.")

    profile = await db.get(CareProfile, membership.care_profile_id)
    if profile is None or profile.owner_user_id != payload.actor_user_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only the patient/profile owner can modify CareCircle consent.",
        )

    for field in ("can_view_adherence", "can_receive_alerts", "can_verify_rx", "can_view_documents"):
        val = getattr(payload, field)
        if val is not None:
            setattr(membership, field, val)

    if payload.status is not None:
        if payload.status not in {"active", "revoked"}:
            raise HTTPException(status_code=400, detail="Status must be 'active' or 'revoked'.")
        membership.status = payload.status
        membership.revoked_at = (
            datetime.now(UTC) if payload.status == "revoked" else None
        )

    await record_audit_log(
        db,
        actor_user_id=payload.actor_user_id,
        care_profile_id=profile.id,
        action="consent_updated",
        resource_type="care_circle_membership",
        resource_id=membership.id,
        details={
            "status": membership.status,
            "can_view_adherence": membership.can_view_adherence,
            "can_receive_alerts": membership.can_receive_alerts,
            "can_verify_rx": membership.can_verify_rx,
            "can_view_documents": membership.can_view_documents,
        },
    )
    await db.commit()
    return {
        "membership_id": membership.id,
        "status": membership.status,
        "can_view_adherence": membership.can_view_adherence,
        "can_receive_alerts": membership.can_receive_alerts,
        "can_verify_rx": membership.can_verify_rx,
        "can_view_documents": membership.can_view_documents,
    }


@router.post("/alerts/{alert_id}/acknowledge")
async def acknowledge_alert(
    alert_id: str,
    actor_user_id: str = Query(...),
    db: AsyncSession = Depends(get_db),
) -> dict[str, object]:
    """Mark a safety alert acknowledged after review."""
    alert = await db.get(SafetyAlert, alert_id)
    if alert is None:
        raise HTTPException(status_code=404, detail="Alert not found.")

    alert.is_acknowledged = True
    await record_audit_log(
        db,
        actor_user_id=actor_user_id,
        care_profile_id=alert.care_profile_id,
        action="alert_acknowledged",
        resource_type="safety_alert",
        resource_id=alert.id,
    )
    await db.commit()
    return {"id": alert.id, "is_acknowledged": True}
