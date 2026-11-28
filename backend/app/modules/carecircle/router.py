"""CareCircle multi-patient Family Circle dashboard and consent management routes."""

import json
import mimetypes
import re
from datetime import UTC, date, datetime
from pathlib import Path
from urllib.parse import quote
from uuid import uuid4

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    Header,
    HTTPException,
    Query,
    Response,
    UploadFile,
    status,
)
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import record_audit_log
from app.core.config import Settings, get_settings
from app.core.database import get_db
from app.core.mailer import EmailDeliveryResult, send_caregiver_invite_email
from app.core.telegram_client import send_telegram_message
from app.db.models import (
    AppSetting,
    CareCircle,
    CareCircleMembership,
    CareProfile,
    ChannelLink,
    DoseEvent,
    FamilyMoment,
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
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    """Grant caregiver permissions and email/Telegram-notify the invited family member."""
    profile = await db.get(CareProfile, payload.care_profile_id)
    if profile is None or profile.owner_user_id != payload.actor_user_id:
        raise HTTPException(status_code=403, detail="Only the profile owner can grant caregiver access.")

    owner = await db.get(User, profile.owner_user_id)
    inviter_name = owner.display_name if owner is not None else "CareRakho User"
    rel_label = payload.relationship_label.strip() or "Family Caregiver"
    app_url = settings.frontend_public_url.strip() or "https://care-rakho.vercel.app"

    ident = payload.caregiver_identifier.strip().lower()
    if not ident:
        raise HTTPException(status_code=400, detail="Enter an email address or handle to invite.")

    caregiver = await db.scalar(select(User).where(User.slug == ident))
    target_email: str | None = None
    if caregiver is None:
        cred = await db.scalar(select(UserCredential).where(UserCredential.email == ident))
        if cred is not None:
            caregiver = await db.get(User, cred.user_id)
            target_email = cred.email
    else:
        cred = await db.scalar(select(UserCredential).where(UserCredential.user_id == caregiver.id))
        if cred is not None:
            target_email = cred.email

    if caregiver is not None and caregiver.id == profile.owner_user_id:
        raise HTTPException(status_code=400, detail="Owner already has full access to their own profile.")

    if target_email is None and "@" in ident and "." in ident.split("@", 1)[-1]:
        target_email = ident

    if caregiver is None and target_email is None:
        raise HTTPException(status_code=404, detail="No user found with that handle. Enter a valid email address.")

    membership: CareCircleMembership | None = None
    telegram_sent = False

    if caregiver is not None:
        existing = await db.scalar(
            select(CareCircleMembership).where(
                CareCircleMembership.care_profile_id == profile.id,
                CareCircleMembership.caregiver_user_id == caregiver.id,
            )
        )
        if existing is not None:
            existing.status = "active"
            existing.relationship_label = rel_label
            existing.can_view_adherence = payload.can_view_adherence
            existing.can_receive_alerts = payload.can_receive_alerts
            existing.can_verify_rx = payload.can_verify_rx
            existing.can_view_documents = payload.can_view_documents
            existing.revoked_at = None
            membership = existing
        else:
            circle = await db.scalar(select(CareCircle).order_by(CareCircle.created_at))
            if circle is None:
                circle = CareCircle(name="CareCircle")
                db.add(circle)
                await db.flush()
            membership = CareCircleMembership(
                circle_id=circle.id,
                care_profile_id=profile.id,
                caregiver_user_id=caregiver.id,
                relationship_label=rel_label,
                can_view_adherence=payload.can_view_adherence,
                can_receive_alerts=payload.can_receive_alerts,
                can_verify_rx=payload.can_verify_rx,
                can_view_documents=payload.can_view_documents,
                status="active",
            )
            db.add(membership)
            await db.flush()

        tg_link = await db.scalar(
            select(ChannelLink).where(
                ChannelLink.user_id == caregiver.id,
                ChannelLink.channel == "telegram",
            )
        )
        if tg_link is not None:
            tg_chat = tg_link.sender_handle.replace("tg:", "").strip()
            if tg_chat.isdigit():
                telegram_sent = await send_telegram_message(
                    tg_chat,
                    (
                        f"💚 CareCircle Invite: {inviter_name} added you as {rel_label} "
                        f"for {profile.display_name}. Open {app_url} to view updates."
                    ),
                    settings,
                )

        await record_audit_log(
            db,
            actor_user_id=payload.actor_user_id,
            care_profile_id=profile.id,
            action="caregiver_invited",
            resource_type="care_circle_membership",
            resource_id=membership.id,
            details={"caregiver_user_id": caregiver.id},
        )
    else:
        # Store pending invite so signing up later with that Gmail/email unlocks CareCircle automatically
        assert target_email is not None
        setting_key = f"pending_invite:{target_email}"
        existing_setting = await db.get(AppSetting, setting_key)
        pending_items: list[dict[str, object]] = []
        if existing_setting and existing_setting.value:
            try:
                loaded = json.loads(existing_setting.value)
                if isinstance(loaded, list):
                    pending_items = [x for x in loaded if isinstance(x, dict)]
            except Exception:
                pending_items = []
        pending_items = [x for x in pending_items if x.get("care_profile_id") != profile.id]
        pending_items.append(
            {
                "care_profile_id": profile.id,
                "relationship_label": rel_label,
                "can_view_adherence": payload.can_view_adherence,
                "can_receive_alerts": payload.can_receive_alerts,
                "can_verify_rx": payload.can_verify_rx,
                "can_view_documents": payload.can_view_documents,
            }
        )
        encoded = json.dumps(pending_items)
        if existing_setting is None:
            db.add(AppSetting(key=setting_key, value=encoded, updated_at=datetime.now(UTC)))
        else:
            existing_setting.value = encoded
            existing_setting.updated_at = datetime.now(UTC)

        await record_audit_log(
            db,
            actor_user_id=payload.actor_user_id,
            care_profile_id=profile.id,
            action="caregiver_invite_pending",
            resource_type="care_profile",
            resource_id=profile.id,
            details={"email": target_email},
        )

    await db.commit()

    mail_res = (
        await send_caregiver_invite_email(
            to_email=target_email,
            inviter_name=inviter_name,
            patient_name=profile.display_name,
            relationship_label=rel_label,
            app_url=app_url,
            already_registered=caregiver is not None,
            settings=settings,
        )
        if target_email
        else EmailDeliveryResult(sent=False, provider="none", detail="No email address associated.")
    )

    invite_subject = f"CareRakho Invite: Help care for {profile.display_name}"
    invite_text = (
        f"Namaste! {inviter_name} invited you as {rel_label} on CareRakho for {profile.display_name}. "
        f"Sign {'in' if caregiver else 'up'} with {target_email or ident} at {app_url}"
    )
    mailto_url = (
        f"mailto:{quote(target_email)}?subject={quote(invite_subject)}&body={quote(invite_text)}"
        if target_email
        else ""
    )

    if mail_res.sent:
        msg = (
            f"Access granted and invitation email sent to {target_email}!"
            if caregiver is not None
            else f"Invitation email sent to {target_email}! Access will unlock as soon as they sign up."
        )
    elif telegram_sent:
        msg = f"Access granted for {caregiver.display_name if caregiver else ident} and notified via Telegram."
    elif mail_res.provider == "error" and "403" in mail_res.detail:
        msg = (
            f"{'Access granted' if caregiver else 'Invite saved'} for {target_email}, "
            "but our email sender only allows verified domain recipients right now — tap 'Open Gmail / Mail' below to send it in 1 tap."
        )
    elif mail_res.provider == "not_configured":
        msg = (
            f"{'Access granted' if caregiver else 'Invite saved'} for {target_email or ident}. "
            "Automatic email isn't configured on the server yet — tap 'Open Gmail / Mail' below to send the invite right now."
        )
    else:
        msg = (
            f"{'Access granted' if caregiver else 'Invite saved'} for {target_email or ident}. "
            "Could not auto-send email — tap 'Open Gmail / Mail' below to send it directly."
        )

    return {
        "membership_id": membership.id if membership is not None else None,
        "caregiver_name": caregiver.display_name if caregiver is not None else (target_email or ident),
        "status": "active" if caregiver is not None else "pending_signup",
        "email_sent": mail_res.sent,
        "delivery_method": mail_res.provider,
        "telegram_sent": telegram_sent,
        "message": msg,
        "invite_text": invite_text,
        "mailto_url": mailto_url,
    }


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


FAMILY_CONNECTION_PROMPTS = [
    "Write a short childhood memory about your kids or share how your day went today.",
    "Aaj ka din kaisa raha? Apne bachchon ya family ke liye ek chhoti khushi ya aashirvaad likhein.",
    "Hum or record a 1-minute favorite old song, voice message, or short video to brighten the family's day.",
    "Missing someone today? Send a warm 1-minute reunion story or plan Sunday chai/video time together!",
]


class MomentReactionRequest(BaseModel):
    """Add a warm family reply or reaction to a FamilyMoment."""

    actor_user_id: str
    message: str


class ReunionNudgeRequest(BaseModel):
    """Save a friendly family reunion reminder and ping connected family members."""

    actor_user_id: str
    reunion_schedule: str = "Every Sunday 07:00 PM — Family Video / Chai Time"
    custom_note: str = ""


async def _assert_circle_participant(
    db: AsyncSession, actor_user_id: str, care_profile_id: str
) -> tuple[CareProfile, User]:
    """Allow profile owner OR any active CareCircle family/friend member to view or react to moments."""
    profile = await db.get(CareProfile, care_profile_id)
    actor = await db.get(User, actor_user_id)
    if profile is None or actor is None:
        raise HTTPException(status_code=404, detail="Care profile or user not found.")

    if profile.owner_user_id != actor_user_id:
        membership = await db.scalar(
            select(CareCircleMembership).where(
                CareCircleMembership.care_profile_id == care_profile_id,
                CareCircleMembership.caregiver_user_id == actor_user_id,
                CareCircleMembership.status == "active",
            )
        )
        if membership is None:
            raise HTTPException(
                status_code=403,
                detail="Only the profile owner or active CareCircle family members can view this feed.",
            )
    return profile, actor


def _serialize_moment(m: FamilyMoment) -> dict[str, object]:
    return {
        "id": m.id,
        "care_profile_id": m.care_profile_id,
        "author_user_id": m.author_user_id,
        "author_name": m.author_name,
        "prompt_text": m.prompt_text,
        "mood": m.mood,
        "story_text": m.story_text,
        "song_or_memory_title": m.song_or_memory_title,
        "media_kind": m.media_kind,
        "media_filename": m.media_filename,
        "has_media": bool(m.media_kind != "none" and m.media_path),
        "reunion_schedule": m.reunion_schedule,
        "reactions": list(m.reactions_json or []),
        "created_at": m.created_at.isoformat(),
    }


@router.get("/profiles/{care_profile_id}/moments")
async def list_family_moments(
    care_profile_id: str,
    actor_user_id: str = Query(...),
    db: AsyncSession = Depends(get_db),
) -> dict[str, object]:
    """List shared family stories, songs, 1-min videos & active reunion reminder for a CareCircle."""
    await _assert_circle_participant(db, actor_user_id, care_profile_id)
    rows = list(
        (
            await db.scalars(
                select(FamilyMoment)
                .where(FamilyMoment.care_profile_id == care_profile_id)
                .order_by(FamilyMoment.created_at.desc())
            )
        ).all()
    )
    reunion_row = await db.get(AppSetting, f"reunion_reminder:{care_profile_id}")
    return {
        "care_profile_id": care_profile_id,
        "prompts": FAMILY_CONNECTION_PROMPTS,
        "reunion_schedule": reunion_row.value if reunion_row and reunion_row.value else "Sundays 07:00 PM — Family Catch-Up Call",
        "moments": [_serialize_moment(m) for m in rows],
    }


@router.post("/profiles/{care_profile_id}/moments", status_code=status.HTTP_201_CREATED)
async def create_family_moment(
    care_profile_id: str,
    actor_user_id: str = Form(...),
    mood: str = Form("happy"),
    prompt_text: str = Form(""),
    story_text: str = Form(""),
    song_or_memory_title: str = Form(""),
    reunion_schedule: str = Form(""),
    media_file: UploadFile | None = File(default=None),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    """Save a parent/family story, day update, or 1-min song/video clip and notify CareCircle."""
    profile, actor = await _assert_circle_participant(db, actor_user_id, care_profile_id)
    clean_story = story_text.strip()
    clean_song = song_or_memory_title.strip()[:160]
    clean_mood = mood.strip().lower() if mood.strip().lower() in {"happy", "grateful", "missing_family", "calm"} else "happy"

    media_kind = "none"
    media_filename = ""
    media_path = ""
    if media_file is not None and media_file.filename:
        raw_bytes = await media_file.read()
        if len(raw_bytes) > 15 * 1024 * 1024:
            raise HTTPException(
                status_code=413,
                detail="Clip is over 15 MB. Keep audio/video moments around 1 minute so family can stream smoothly.",
            )
        if raw_bytes:
            safe_name = Path(media_file.filename).name
            ctype = (media_file.content_type or "").lower()
            if ctype.startswith("audio/") or safe_name.lower().endswith((".mp3", ".wav", ".ogg", ".m4a")):
                media_kind = "audio"
            elif ctype.startswith("video/") or safe_name.lower().endswith((".mp4", ".webm", ".mov", ".m4v")):
                media_kind = "video"
            else:
                media_kind = "audio"
            target = settings.upload_path() / f"moment_{uuid4().hex[:10]}_{safe_name}"
            target.write_bytes(raw_bytes)
            media_filename = safe_name[:255]
            media_path = str(target)[:500]

    if not clean_story and not clean_song and media_kind == "none":
        raise HTTPException(
            status_code=400,
            detail="Write a short note/story, add a song title, or record/attach a 1-min clip.",
        )

    clean_reunion = reunion_schedule.strip()[:80]
    if clean_reunion:
        row = await db.get(AppSetting, f"reunion_reminder:{care_profile_id}")
        if row is None:
            db.add(AppSetting(key=f"reunion_reminder:{care_profile_id}", value=clean_reunion, updated_at=datetime.now(UTC)))
        else:
            row.value = clean_reunion
            row.updated_at = datetime.now(UTC)

    moment = FamilyMoment(
        care_profile_id=care_profile_id,
        author_user_id=actor.id,
        author_name=actor.display_name[:120],
        prompt_text=(prompt_text.strip() or FAMILY_CONNECTION_PROMPTS[0])[:255],
        mood=clean_mood,
        story_text=clean_story,
        song_or_memory_title=clean_song,
        media_kind=media_kind,
        media_filename=media_filename,
        media_path=media_path,
        reunion_schedule=clean_reunion,
        reactions_json=[],
    )
    db.add(moment)
    await db.flush()

    await record_audit_log(
        db,
        actor_user_id=actor.id,
        care_profile_id=profile.id,
        action="family_moment_shared",
        resource_type="family_moment",
        resource_id=moment.id,
        details={"mood": clean_mood, "media_kind": media_kind},
    )
    await db.commit()

    # Warm ping to linked Telegram family members (non-blocking best-effort)
    memberships = list(
        (
            await db.scalars(
                select(CareCircleMembership).where(
                    CareCircleMembership.care_profile_id == care_profile_id,
                    CareCircleMembership.status == "active",
                )
            )
        ).all()
    )
    notify_user_ids = {m.caregiver_user_id for m in memberships} | {profile.owner_user_id}
    notify_user_ids.discard(actor.id)
    telegram_notified = 0
    if notify_user_ids:
        links = list(
            (
                await db.scalars(
                    select(ChannelLink).where(
                        ChannelLink.user_id.in_(notify_user_ids),
                        ChannelLink.channel == "telegram",
                    )
                )
            ).all()
        )
        preview = clean_story[:140] or clean_song or "Shared a 1-min voice/video moment!"
        for lk in links:
            chat_id = lk.sender_handle.replace("tg:", "").strip()
            if chat_id.isdigit():
                ok = await send_telegram_message(
                    chat_id,
                    f"💛 Family Moment from {actor.display_name}:\n\"{preview}\"\n\nOpen CareCircle on {settings.frontend_public_url} to reply or call!",
                    settings,
                )
                if ok:
                    telegram_notified += 1

    return {"moment": _serialize_moment(moment), "telegram_notified": telegram_notified}


@router.get("/moments/{moment_id}/media")
async def stream_family_moment_media(
    moment_id: str,
    actor_user_id: str = Query(...),
    db: AsyncSession = Depends(get_db),
) -> Response:
    """Stream uploaded audio song or 1-min video clip to authorized CareCircle members."""
    moment = await db.get(FamilyMoment, moment_id)
    if moment is None or not moment.media_path:
        raise HTTPException(status_code=404, detail="Media moment not found.")
    await _assert_circle_participant(db, actor_user_id, moment.care_profile_id)
    path = Path(moment.media_path)
    if not path.exists():
        raise HTTPException(status_code=404, detail="Media file is no longer available on disk.")
    guessed, _ = mimetypes.guess_type(path.name)
    default_mime = "video/webm" if moment.media_kind == "video" else "audio/webm"
    return Response(content=path.read_bytes(), media_type=guessed or default_mime)


@router.post("/moments/{moment_id}/react")
async def react_to_family_moment(
    moment_id: str,
    payload: MomentReactionRequest,
    db: AsyncSession = Depends(get_db),
) -> dict[str, object]:
    """Append a warm reaction or reply from children, parents, or friends."""
    moment = await db.get(FamilyMoment, moment_id)
    if moment is None:
        raise HTTPException(status_code=404, detail="Family moment not found.")
    _, actor = await _assert_circle_participant(db, payload.actor_user_id, moment.care_profile_id)
    clean_msg = payload.message.strip()[:280]
    if not clean_msg:
        raise HTTPException(status_code=400, detail="Reply message cannot be empty.")

    reactions = list(moment.reactions_json or [])
    reactions.append(
        {
            "id": str(uuid4())[:8],
            "author_user_id": actor.id,
            "author_name": actor.display_name,
            "message": clean_msg,
            "created_at": datetime.now(UTC).isoformat(),
        }
    )
    moment.reactions_json = reactions
    await db.commit()
    return {"moment": _serialize_moment(moment)}


@router.delete("/moments/{moment_id}")
async def delete_family_moment(
    moment_id: str,
    actor_user_id: str = Query(...),
    db: AsyncSession = Depends(get_db),
) -> dict[str, object]:
    """Delete a FamilyMoment authored by this user or on a profile they own."""
    moment = await db.get(FamilyMoment, moment_id)
    if moment is None:
        raise HTTPException(status_code=404, detail="Family moment not found.")
    profile = await db.get(CareProfile, moment.care_profile_id)
    if moment.author_user_id != actor_user_id and (profile is None or profile.owner_user_id != actor_user_id):
        raise HTTPException(status_code=403, detail="Only the author or profile owner can delete this moment.")
    await db.delete(moment)
    await db.commit()
    return {"deleted": True, "moment_id": moment_id}


@router.post("/profiles/{care_profile_id}/reunion-nudge")
async def send_family_reunion_nudge(
    care_profile_id: str,
    payload: ReunionNudgeRequest,
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    """Save friendly family reunion cadence & notify connected Telegram family/friends."""
    profile, actor = await _assert_circle_participant(db, payload.actor_user_id, care_profile_id)
    clean_schedule = payload.reunion_schedule.strip()[:80] or "Sundays 07:00 PM — Family Catch-Up Call"

    row = await db.get(AppSetting, f"reunion_reminder:{care_profile_id}")
    if row is None:
        db.add(AppSetting(key=f"reunion_reminder:{care_profile_id}", value=clean_schedule, updated_at=datetime.now(UTC)))
    else:
        row.value = clean_schedule
        row.updated_at = datetime.now(UTC)

    memberships = list(
        (
            await db.scalars(
                select(CareCircleMembership).where(
                    CareCircleMembership.care_profile_id == care_profile_id,
                    CareCircleMembership.status == "active",
                )
            )
        ).all()
    )
    target_users = {m.caregiver_user_id for m in memberships} | {profile.owner_user_id}
    target_users.discard(actor.id)
    telegram_sent = 0
    note_line = f"\nNote: {payload.custom_note.strip()}" if payload.custom_note.strip() else ""
    share_text = (
        f"💛 Friendly CareRakho Family Reunion Reminder from {actor.display_name}!\n"
        f"Let's stay close & talk ({clean_schedule}).{note_line}\n"
        f"Share a quick story or 1-min song/video on CareCircle: {settings.frontend_public_url}"
    )

    if target_users:
        links = list(
            (
                await db.scalars(
                    select(ChannelLink).where(
                        ChannelLink.user_id.in_(target_users),
                        ChannelLink.channel == "telegram",
                    )
                )
            ).all()
        )
        for lk in links:
            chat_id = lk.sender_handle.replace("tg:", "").strip()
            if chat_id.isdigit() and await send_telegram_message(chat_id, share_text, settings):
                telegram_sent += 1

    await db.commit()
    return {
        "reunion_schedule": clean_schedule,
        "telegram_notified": telegram_sent,
        "share_text": share_text,
        "mailto_url": f"mailto:?subject={quote('CareRakho Family Catch-Up Reminder')}&body={quote(share_text)}",
    }
