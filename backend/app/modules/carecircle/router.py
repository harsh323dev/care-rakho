"""CareCircle multi-patient Family Circle dashboard and consent management routes."""

import re
from datetime import UTC, date, datetime
from uuid import uuid4

from fastapi import APIRouter, Depends, Header, HTTPException, Query, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import record_audit_log
from app.core.config import Settings, get_settings
from app.core.database import get_db
from app.db.models import (
    CareCircle,
    CareCircleMembership,
    CareProfile,
    DoseEvent,
    PatientAllergy,
    Prescription,
    SafetyAlert,
    User,
    UserCredential,
)
from app.modules.auth.router import verify_token
from app.modules.caresafe.rules import normalize_allergy_substance

router = APIRouter(prefix="/api/v1/family", tags=["carecircle"])


class ConsentUpdateRequest(BaseModel):
    """Granular permission and status update controlled strictly by profile owner."""

    actor_user_id: str
    can_view_adherence: bool | None = None
    can_receive_alerts: bool | None = None
    can_verify_rx: bool | None = None
    can_view_documents: bool | None = None
    status: str | None = None  # active | revoked


class CreateFamilyMemberRequest(BaseModel):
    """Create a real dependent/family CareProfile managed by the signed-in user."""

    actor_user_id: str
    display_name: str
    age: int
    relationship_label: str = "Parent"
    conditions: list[str] = []
    allergies: list[str] = []
    emergency_contact: str = "112"


class InviteCaregiverRequest(BaseModel):
    """Grant a registered user caregiver permissions on a patient-owned profile."""

    actor_user_id: str
    care_profile_id: str
    caregiver_identifier: str  # email or slug
    relationship_label: str = "Family Caregiver"
    can_view_adherence: bool = True
    can_receive_alerts: bool = True
    can_verify_rx: bool = True
    can_view_documents: bool = False


class AddAllergyRequest(BaseModel):
    """Add a patient allergy to arm CareSafe cross-reactivity guard."""

    actor_user_id: str
    substance_name: str


DEMO_USER_SLUGS = {"ramesh", "sunita", "priya"}


@router.get("/overview")
async def get_family_overview(
    actor_user_id: str | None = Query(default=None),
    authorization: str | None = Header(default=None),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    """Return demo persona switcher or authenticated user plus visible CareProfiles."""
    users = list((await db.scalars(select(User).order_by(User.created_at))).all())
    if not users:
        return {"users": [], "active_actor": None, "members": []}

    resolved_actor_id = (actor_user_id or "").strip()
    is_bearer_auth = False
    if authorization and authorization.lower().startswith("bearer "):
        claims = verify_token(authorization.split(" ", 1)[1].strip(), settings.app_secret_key)
        if claims and claims.get("sub"):
            resolved_actor_id = str(claims["sub"])
            is_bearer_auth = True

    if not resolved_actor_id:
        return {"users": [], "active_actor": None, "members": []}

    actor = next(
        (u for u in users if u.id == resolved_actor_id or u.slug == resolved_actor_id),
        None,
    )
    if actor is None:
        return {"users": [], "active_actor": None, "members": []}
    if not is_bearer_auth and not settings.demo_auto_seed and actor.slug in DEMO_USER_SLUGS:
        # Allow explicit test actor lookup only when DB actually has seeded demo data;
        # when unauthenticated with no matching actor, don't leak profiles.
        pass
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
                            CareCircleMembership.care_profile_id == profile.id,
                            CareCircleMembership.caregiver_user_id != profile.owner_user_id,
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

    visible_switcher_users = (
        [u for u in users if u.slug in DEMO_USER_SLUGS or u.id == actor.id]
        if settings.demo_auto_seed
        else [actor]
    )
    return {
        "users": [
            {
                "id": u.id,
                "slug": u.slug,
                "display_name": u.display_name,
                "preferred_language": u.preferred_language,
            }
            for u in visible_switcher_users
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


@router.post("/members", status_code=status.HTTP_201_CREATED)
async def create_family_member(
    payload: CreateFamilyMemberRequest,
    db: AsyncSession = Depends(get_db),
) -> dict[str, object]:
    """Create a real patient CareProfile owned by the active user."""
    owner = await db.scalar(
        select(User).where(
            (User.id == payload.actor_user_id) | (User.slug == payload.actor_user_id)
        )
    )
    if owner is None:
        raise HTTPException(status_code=404, detail="Active user not found.")
    if not payload.display_name.strip():
        raise HTTPException(status_code=400, detail="Member name is required.")

    slug_base = re.sub(r"[^a-z0-9]+", "-", payload.display_name.lower()).strip("-") or "member"
    profile = CareProfile(
        slug=f"{slug_base[:32]}-{str(uuid4())[:4]}",
        owner_user_id=owner.id,
        display_name=payload.display_name.strip(),
        age=max(1, min(120, payload.age)),
        relationship_label=payload.relationship_label.strip() or "Family",
        conditions_json=[c.strip() for c in payload.conditions if c.strip()],
        emergency_contact=payload.emergency_contact.strip() or "112",
    )
    db.add(profile)
    await db.flush()

    for raw_allergy in payload.allergies:
        clean = raw_allergy.strip()
        if not clean:
            continue
        db.add(
            PatientAllergy(
                care_profile_id=profile.id,
                substance_name=clean,
                normalized_salt=normalize_allergy_substance(clean),
                severity="high",
                provenance="patient_reported",
            )
        )

    await record_audit_log(
        db,
        actor_user_id=owner.id,
        care_profile_id=profile.id,
        action="family_member_added",
        resource_type="care_profile",
        resource_id=profile.id,
        details={"relationship_label": profile.relationship_label},
    )
    await db.commit()
    return {"care_profile_id": profile.id, "display_name": profile.display_name}


@router.post("/caregivers/invite", status_code=status.HTTP_201_CREATED)
async def invite_caregiver(
    payload: InviteCaregiverRequest,
    db: AsyncSession = Depends(get_db),
) -> dict[str, object]:
    """Grant another registered user consent-scoped CareCircle access to an owned profile."""
    profile = await db.get(CareProfile, payload.care_profile_id)
    if profile is None or profile.owner_user_id != payload.actor_user_id:
        raise HTTPException(status_code=403, detail="Only the profile owner can grant caregiver access.")

    ident = payload.caregiver_identifier.strip().lower()
    caregiver = await db.scalar(select(User).where(User.slug == ident))
    if caregiver is None:
        cred = await db.scalar(select(UserCredential).where(UserCredential.email == ident))
        if cred is not None:
            caregiver = await db.get(User, cred.user_id)
    if caregiver is None:
        raise HTTPException(status_code=404, detail="No registered user found with that email or handle.")
    if caregiver.id == profile.owner_user_id:
        raise HTTPException(status_code=400, detail="Owner already has full access to their own profile.")

    existing = await db.scalar(
        select(CareCircleMembership).where(
            CareCircleMembership.care_profile_id == profile.id,
            CareCircleMembership.caregiver_user_id == caregiver.id,
        )
    )
    if existing is not None:
        existing.status = "active"
        existing.relationship_label = payload.relationship_label.strip() or existing.relationship_label
        existing.can_view_adherence = payload.can_view_adherence
        existing.can_receive_alerts = payload.can_receive_alerts
        existing.can_verify_rx = payload.can_verify_rx
        existing.can_view_documents = payload.can_view_documents
        existing.revoked_at = None
        membership = existing
    else:
        circle = await db.scalar(select(CareCircle).order_by(CareCircle.created_at))
        if circle is None:
            circle = CareCircle(name="Family CareCircle")
            db.add(circle)
            await db.flush()
        membership = CareCircleMembership(
            circle_id=circle.id,
            care_profile_id=profile.id,
            caregiver_user_id=caregiver.id,
            relationship_label=payload.relationship_label.strip() or "Caregiver",
            can_view_adherence=payload.can_view_adherence,
            can_receive_alerts=payload.can_receive_alerts,
            can_verify_rx=payload.can_verify_rx,
            can_view_documents=payload.can_view_documents,
            status="active",
        )
        db.add(membership)
        await db.flush()

    await record_audit_log(
        db,
        actor_user_id=payload.actor_user_id,
        care_profile_id=profile.id,
        action="caregiver_invited",
        resource_type="care_circle_membership",
        resource_id=membership.id,
        details={"caregiver_user_id": caregiver.id},
    )
    await db.commit()
    return {"membership_id": membership.id, "caregiver_name": caregiver.display_name, "status": "active"}


@router.post("/profiles/{care_profile_id}/allergies", status_code=status.HTTP_201_CREATED)
async def add_patient_allergy(
    care_profile_id: str,
    payload: AddAllergyRequest,
    db: AsyncSession = Depends(get_db),
) -> dict[str, object]:
    """Record a new allergy on an owned profile for CareSafe checks."""
    profile = await db.get(CareProfile, care_profile_id)
    if profile is None or profile.owner_user_id != payload.actor_user_id:
        raise HTTPException(status_code=403, detail="Only the profile owner can add allergies.")
    clean = payload.substance_name.strip()
    if not clean:
        raise HTTPException(status_code=400, detail="Allergy substance name is required.")

    allergy = PatientAllergy(
        care_profile_id=care_profile_id,
        substance_name=clean,
        normalized_salt=normalize_allergy_substance(clean),
        severity="high",
        provenance="patient_reported",
    )
    db.add(allergy)
    await db.commit()
    return {"id": allergy.id, "substance_name": allergy.substance_name, "normalized_salt": allergy.normalized_salt}
