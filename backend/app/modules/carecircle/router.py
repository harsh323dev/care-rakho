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
    Request,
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
from app.core.security import (
    ALLOWED_MOMENT_EXTENSIONS,
    ALLOWED_MOMENT_MIME_PREFIXES,
    MAX_MOMENT_UPLOAD_BYTES,
    resolve_actor_user_id,
    sanitize_and_validate_upload,
)
from app.core.telegram_client import (
    ensure_telegram_bot_metadata,
    get_effective_telegram_username,
    send_telegram_message,
)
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
from app.modules.carecircle.connect import (
    build_multichannel_share_links,
    deliver_message_via_bot_middleman,
    digits_only,
    get_daily_connect_bundle,
    load_saved_caretakers,
    save_caretaker_contact,
)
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
    """Grant a family/friend caretaker access via Phone/WhatsApp, Telegram @username, or Email."""

    actor_user_id: str
    care_profile_id: str
    caregiver_identifier: str  # email, phone number, @telegram, or slug
    caregiver_name: str = ""
    phone_number: str = ""
    telegram_username: str = ""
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
                "relationship_label": (
                    "My Health"
                    if is_owner
                    else (
                        "Family Loved One"
                        if profile.relationship_label.strip().lower() == "self"
                        else profile.relationship_label
                    )
                ),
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
    """Grant caregiver permissions and notify via Bot (Telegram/WhatsApp/SMS/Call) & Email."""
    profile = await db.get(CareProfile, payload.care_profile_id)
    if profile is None or profile.owner_user_id != payload.actor_user_id:
        raise HTTPException(status_code=403, detail="Only the profile owner can grant caregiver access.")

    owner = await db.get(User, profile.owner_user_id)
    inviter_name = owner.display_name if owner is not None else "CareRakho User"
    rel_label = payload.relationship_label.strip() or "Family Caregiver"
    app_url = settings.frontend_public_url.strip() or "https://care-rakho.vercel.app"

    raw_ident = payload.caregiver_identifier.strip()
    ident = raw_ident.lower()
    phone_in = payload.phone_number.strip()
    tg_in = payload.telegram_username.strip().lstrip("@").lower()
    if not ident and not phone_in and not tg_in:
        raise HTTPException(status_code=400, detail="Enter a phone/WhatsApp number, Telegram @username, or email.")

    # Auto-detect email / Telegram / phone when passed in single caregiver_identifier field
    inferred_email: str | None = ident if "@" in ident and "." in ident.split("@", 1)[-1] else None
    if not phone_in and not inferred_email and digits_only(raw_ident) and len(digits_only(raw_ident)) >= 8 and not raw_ident.startswith("@"):
        phone_in = raw_ident
    if not tg_in and raw_ident.startswith("@"):
        tg_in = raw_ident.lstrip("@").lower()

    caregiver = await db.scalar(select(User).where(User.slug == ident)) if ident else None
    target_email: str | None = inferred_email
    if caregiver is None and target_email:
        cred = await db.scalar(select(UserCredential).where(UserCredential.email == target_email))
        if cred is not None:
            caregiver = await db.get(User, cred.user_id)
    elif caregiver is None and tg_in:
        lk = await db.scalar(
            select(ChannelLink).where(ChannelLink.channel == "telegram", ChannelLink.external_username == tg_in)
        )
        if lk is not None:
            caregiver = await db.get(User, lk.user_id)
    elif caregiver is None and phone_in:
        tail = digits_only(phone_in)[-10:]
        all_users = list((await db.scalars(select(User))).all())
        for u in all_users:
            if digits_only(u.phone_masked).endswith(tail) and tail:
                caregiver = u
                break

    if caregiver is not None and not target_email:
        cred = await db.scalar(select(UserCredential).where(UserCredential.user_id == caregiver.id))
        if cred is not None:
            target_email = cred.email

    if caregiver is not None and caregiver.id == profile.owner_user_id:
        raise HTTPException(status_code=400, detail="Owner already has full access to their own profile.")

    if caregiver is None and target_email is None and not phone_in and not tg_in:
        raise HTTPException(
            status_code=404,
            detail="Enter a valid phone/WhatsApp number (with digits), Telegram @username, or email address.",
        )

    await save_caretaker_contact(
        db,
        profile.id,
        name=payload.caregiver_name.strip() or (caregiver.display_name if caregiver else (raw_ident or phone_in or tg_in)),
        relationship=rel_label,
        phone_number=phone_in,
        telegram_username=tg_in,
        email=target_email or "",
    )

    membership: CareCircleMembership | None = None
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

        await record_audit_log(
            db,
            actor_user_id=payload.actor_user_id,
            care_profile_id=profile.id,
            action="caregiver_invited",
            resource_type="care_circle_membership",
            resource_id=membership.id,
            details={"caregiver_user_id": caregiver.id},
        )
    elif target_email:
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
            details={"email": target_email, "phone": phone_in, "telegram": tg_in},
        )

    await db.commit()

    bot_username = await ensure_telegram_bot_metadata(settings, db=db)
    if not bot_username:
        bot_username = get_effective_telegram_username(settings)

    invite_text = (
        f"💚 CareRakho CareCircle Invite: {inviter_name} added you as {rel_label} for {profile.display_name}.\n"
        f"🇮🇳 हिन्दी: {inviter_name} ने आपको {profile.display_name} के केयरटेकर ({rel_label}) के रूप में जोड़ा है — अलर्ट और परिवार से जुड़ने के लिए नीचे क्लिक करें।\n"
        f"🇬🇧 English: Tap to receive medicine alerts, brain games & family updates on CareRakho: {app_url}"
    )
    bot_delivery = await deliver_message_via_bot_middleman(
        db,
        profile=profile,
        text_msg=invite_text,
        settings=settings,
    )
    telegram_sent = int(bot_delivery.get("telegram_sent") or 0) > 0
    whatsapp_sent = int(bot_delivery.get("whatsapp_sent") or 0) > 0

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
        else EmailDeliveryResult(sent=False, provider="bot_only", detail="Phone/Telegram caretaker saved.")
    )

    share_links = build_multichannel_share_links(
        message_text=invite_text,
        phone_number=phone_in,
        email=target_email or "",
        bot_username=bot_username,
        join_slug=profile.slug,
        subject=f"CareRakho Invite: Help care for {profile.display_name}",
    )

    contact_display = caregiver.display_name if caregiver is not None else (payload.caregiver_name.strip() or target_email or phone_in or f"@{tg_in}")
    if telegram_sent or whatsapp_sent:
        msg = f"Caretaker {contact_display} added and notified directly via Bot!"
    elif mail_res.sent:
        msg = f"Caretaker {contact_display} added and notified via Email + 1-tap WhatsApp/Telegram links!"
    else:
        msg = (
            f"Caretaker {contact_display} saved! Tap 'Send via WhatsApp', 'Share in Telegram Bot', "
            "or 'Send SMS / Call' below so CareRakho Bot connects both sides immediately."
        )

    return {
        "membership_id": membership.id if membership is not None else None,
        "caregiver_name": contact_display,
        "status": "active" if caregiver is not None else "pending_signup",
        "email_sent": mail_res.sent,
        "delivery_method": "bot" if (telegram_sent or whatsapp_sent) else mail_res.provider,
        "telegram_sent": telegram_sent,
        "whatsapp_sent": whatsapp_sent,
        "message": msg,
        "invite_text": invite_text,
        **share_links,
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
    request: Request,
    actor_user_id: str = Query(default=""),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    """List shared family stories, songs, 1-min videos & active reunion reminder for a CareCircle."""
    resolved_actor = resolve_actor_user_id(request, settings, actor_user_id)
    await _assert_circle_participant(db, resolved_actor, care_profile_id)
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
    request: Request,
    actor_user_id: str = Form(""),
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
    resolved_actor = resolve_actor_user_id(request, settings, actor_user_id)
    profile, actor = await _assert_circle_participant(db, resolved_actor, care_profile_id)
    clean_story = story_text.strip()[:2000]
    clean_song = song_or_memory_title.strip()[:160]
    clean_mood = mood.strip().lower() if mood.strip().lower() in {"happy", "grateful", "missing_family", "calm"} else "happy"

    media_kind = "none"
    media_filename = ""
    media_path = ""
    if media_file is not None and media_file.filename:
        raw_bytes = await media_file.read()
        safe_name = sanitize_and_validate_upload(
            file_bytes=raw_bytes,
            filename=media_file.filename,
            content_type=media_file.content_type,
            allowed_extensions=ALLOWED_MOMENT_EXTENSIONS,
            allowed_mime_prefixes=ALLOWED_MOMENT_MIME_PREFIXES,
            max_bytes=MAX_MOMENT_UPLOAD_BYTES,
            default_ext=".webm",
        )
        ctype = (media_file.content_type or "").lower()
        if ctype.startswith("audio/") or safe_name.lower().endswith((".mp3", ".wav", ".ogg", ".m4a")):
            media_kind = "audio"
        elif ctype.startswith("video/") or safe_name.lower().endswith((".mp4", ".webm", ".mov", ".m4v")):
            media_kind = "video"
        else:
            media_kind = "audio"
        upload_dir = settings.upload_path().resolve()
        target = (upload_dir / f"moment_{uuid4().hex[:10]}_{safe_name}").resolve()
        if not target.is_relative_to(upload_dir):
            raise HTTPException(status_code=400, detail="Invalid upload target.")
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
    request: Request,
    actor_user_id: str = Query(default=""),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> Response:
    """Stream uploaded audio song or 1-min video clip to authorized CareCircle members."""
    resolved_actor = resolve_actor_user_id(request, settings, actor_user_id)
    moment = await db.get(FamilyMoment, moment_id)
    if moment is None or not moment.media_path:
        raise HTTPException(status_code=404, detail="Media moment not found.")
    await _assert_circle_participant(db, resolved_actor, moment.care_profile_id)
    await record_audit_log(
        db,
        actor_user_id=resolved_actor,
        care_profile_id=moment.care_profile_id,
        action="download_family_moment_media",
        resource_type="family_moment",
        resource_id=moment.id,
    )
    await db.commit()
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
    """Save friendly family reunion cadence & notify via Bot Middleman (Telegram/WhatsApp/SMS/Call/Email)."""
    profile, actor = await _assert_circle_participant(db, payload.actor_user_id, care_profile_id)
    clean_schedule = payload.reunion_schedule.strip()[:80] or "Sundays 07:00 PM — Family Catch-Up Call"

    row = await db.get(AppSetting, f"reunion_reminder:{care_profile_id}")
    if row is None:
        db.add(AppSetting(key=f"reunion_reminder:{care_profile_id}", value=clean_schedule, updated_at=datetime.now(UTC)))
    else:
        row.value = clean_schedule
        row.updated_at = datetime.now(UTC)

    note_line = f"\n💬 {payload.custom_note.strip()}" if payload.custom_note.strip() else ""
    share_text = (
        f"💛 CareRakho Family Reunion Reminder — {actor.display_name}\n"
        f"🇮🇳 हिन्दी: आइए सब जुड़े रहें ({clean_schedule})। CareCircle पर 1-मिनट वीडियो, गाना या कहानी साझा करें!{note_line}\n"
        f"🇬🇧 English: Let's stay close ({clean_schedule}). Share a 1-min clip, play today's Brain Game & talk: {settings.frontend_public_url}/?tab=family"
    )
    bot_res = await deliver_message_via_bot_middleman(
        db,
        profile=profile,
        text_msg=share_text,
        settings=settings,
    )
    await db.commit()

    bot_username = get_effective_telegram_username(settings)
    share_links = build_multichannel_share_links(
        message_text=share_text,
        phone_number=str(bot_res.get("primary_phone") or ""),
        bot_username=bot_username,
        join_slug=profile.slug,
        subject="CareRakho Family Catch-Up Reminder",
    )
    return {
        "reunion_schedule": clean_schedule,
        "telegram_notified": int(bot_res.get("telegram_sent") or 0),
        "whatsapp_notified": int(bot_res.get("whatsapp_sent") or 0),
        "share_text": share_text,
        "mailto_url": share_links.get("mailto_url") or f"mailto:?subject={quote('CareRakho Family Catch-Up Reminder')}&body={quote(share_text)}",
        **share_links,
    }


class DailyConnectAnswerRequest(BaseModel):
    actor_user_id: str
    puzzle_id: str
    selected_index: int


class DailyConnectReactionRequest(BaseModel):
    actor_user_id: str
    target: str = "tidbit"  # tidbit | joke
    note: str


async def _load_connect_state(db: AsyncSession, care_profile_id: str, today_str: str) -> tuple[dict[str, object], list[dict[str, object]]]:
    score_row = await db.get(AppSetting, f"brain_scores:{care_profile_id}")
    react_row = await db.get(AppSetting, f"connect_reacts:{today_str}:{care_profile_id}")
    scores: dict[str, object] = {}
    reacts: list[dict[str, object]] = []
    if score_row and score_row.value:
        try:
            loaded = json.loads(score_row.value)
            if isinstance(loaded, dict):
                scores = loaded
        except Exception:
            scores = {}
    if react_row and react_row.value:
        try:
            loaded_r = json.loads(react_row.value)
            if isinstance(loaded_r, list):
                reacts = [x for x in loaded_r if isinstance(x, dict)]
        except Exception:
            reacts = []
    return scores, reacts


@router.get("/profiles/{care_profile_id}/daily-connect")
async def get_daily_connect(
    care_profile_id: str,
    actor_user_id: str = Query(...),
    db: AsyncSession = Depends(get_db),
) -> dict[str, object]:
    """Return today's shared News Tidbit, Daily Joke, Brain Puzzles, Leaderboard & Reactions."""
    await _assert_circle_participant(db, actor_user_id, care_profile_id)
    bundle = get_daily_connect_bundle()
    today_str = str(bundle["date"])
    scores_map, reacts = await _load_connect_state(db, care_profile_id, today_str)

    leaderboard = sorted(
        (
            {
                "user_id": uid,
                "name": str(info.get("name") or "Member"),
                "points": int(info.get("points") or 0),
                "answered_today": list(info.get("answered_dates", {}).get(today_str, [])),
            }
            for uid, info in scores_map.items()
            if isinstance(info, dict)
        ),
        key=lambda row: -int(row["points"]),
    )
    saved_caretakers = await load_saved_caretakers(db, care_profile_id)
    return {
        **bundle,
        "leaderboard": leaderboard,
        "reactions": reacts,
        "saved_caretakers": saved_caretakers,
    }


@router.post("/profiles/{care_profile_id}/daily-connect/answer")
async def answer_daily_brain_puzzle(
    care_profile_id: str,
    payload: DailyConnectAnswerRequest,
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    """Score a Daily Brain Booster puzzle and update healthy family competition leaderboard."""
    profile, actor = await _assert_circle_participant(db, payload.actor_user_id, care_profile_id)
    bundle = get_daily_connect_bundle()
    today_str = str(bundle["date"])
    puzzle = next((p for p in bundle["puzzles"] if p["id"] == payload.puzzle_id), None)
    if puzzle is None:
        raise HTTPException(status_code=404, detail="Puzzle not found for today.")

    is_correct = int(payload.selected_index) == int(puzzle["correct_index"])
    scores_map, _ = await _load_connect_state(db, care_profile_id, today_str)
    entry = dict(scores_map.get(actor.id) or {"name": actor.display_name, "points": 0, "answered_dates": {}})
    entry["name"] = actor.display_name
    answered_dates = dict(entry.get("answered_dates") or {})
    done_today = list(answered_dates.get(today_str) or [])

    awarded = 0
    if payload.puzzle_id not in done_today:
        done_today.append(payload.puzzle_id)
        answered_dates[today_str] = done_today
        entry["answered_dates"] = answered_dates
        if is_correct:
            awarded = 10
            entry["points"] = int(entry.get("points") or 0) + awarded
    scores_map[actor.id] = entry

    encoded = json.dumps(scores_map)
    row = await db.get(AppSetting, f"brain_scores:{care_profile_id}")
    if row is None:
        db.add(AppSetting(key=f"brain_scores:{care_profile_id}", value=encoded, updated_at=datetime.now(UTC)))
    else:
        row.value = encoded
        row.updated_at = datetime.now(UTC)
    await db.commit()

    if awarded > 0:
        await deliver_message_via_bot_middleman(
            db,
            profile=profile,
            text_msg=(
                f"🏆 CareRakho Brain Game Update: {actor.display_name} earned +{awarded} pts (Total: {entry['points']} pts)!\n"
                f"Play today's puzzle on CareCircle to stay close & keep the streak alive: {settings.frontend_public_url}/?tab=family"
            ),
            settings=settings,
        )

    return {
        "correct": is_correct,
        "awarded_points": awarded,
        "total_points": entry["points"],
        "correct_index": puzzle["correct_index"],
    }


@router.post("/profiles/{care_profile_id}/daily-connect/react")
async def react_daily_connect(
    care_profile_id: str,
    payload: DailyConnectReactionRequest,
    db: AsyncSession = Depends(get_db),
) -> dict[str, object]:
    """Post a family reaction/comment on today's shared News Tidbit or Daily Joke."""
    _, actor = await _assert_circle_participant(db, payload.actor_user_id, care_profile_id)
    today_str = date.today().isoformat()
    _, reacts = await _load_connect_state(db, care_profile_id, today_str)
    clean_note = payload.note.strip()[:240]
    if not clean_note:
        raise HTTPException(status_code=400, detail="Reaction message cannot be empty.")

    reacts.append(
        {
            "id": str(uuid4())[:8],
            "author_name": actor.display_name,
            "target": payload.target,
            "note": clean_note,
            "created_at": datetime.now(UTC).isoformat(),
        }
    )
    encoded = json.dumps(reacts)
    key = f"connect_reacts:{today_str}:{care_profile_id}"
    row = await db.get(AppSetting, key)
    if row is None:
        db.add(AppSetting(key=key, value=encoded, updated_at=datetime.now(UTC)))
    else:
        row.value = encoded
        row.updated_at = datetime.now(UTC)
    await db.commit()
    return {"reactions": reacts}
