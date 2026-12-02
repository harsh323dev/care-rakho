"""Omnichannel WhatsApp, Telegram, Automated Voice Call, and MCP Tool Bridge routes."""

import hashlib
import hmac
import logging
import re
import secrets
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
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
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import record_audit_log
from app.core.config import Settings, get_settings
from app.core.database import get_db
from app.core.security import (
    claim_webhook_event,
    verify_meta_whatsapp_signature,
    verify_telegram_webhook_authenticity,
    verify_twilio_signature,
)
from app.core.telegram_client import (
    CARERAKHO_REPLY_KEYBOARD,
    answer_telegram_callback,
    ensure_telegram_bot_metadata,
    get_effective_telegram_token,
    get_effective_telegram_username,
    inspect_telegram_health,
    normalize_channel_handle_variants,
    persist_telegram_token,
    send_telegram_message,
)
from app.db.models import (
    AppSetting,
    CareCircle,
    CareCircleMembership,
    CareProfile,
    ChannelEvent,
    ChannelLink,
    ChannelLoginCode,
    Document,
    DoseEvent,
    FamilyMoment,
    MedicationRegimen,
    Prescription,
    SafetyAlert,
    User,
)
from app.modules.auth.router import _hash_password
from app.modules.carecircle.connect import load_saved_caretakers
from app.modules.carecircle.permissions import assert_profile_access
from app.modules.carerx.adapters import extract_prescription_content
from app.modules.carerx.router import _create_pending_rx_from_drafts
from app.modules.channels.bot_onboarding import (
    apply_bot_caretaker_step,
    apply_bot_details_step,
    apply_bot_quick_medicine_step,
    build_daily_connect_telegram_payload,
    format_bilingual,
    get_bot_setup_state,
    get_bot_step,
    handle_caretaker_join_start,
    keyboard_for_setup,
    render_setup_status_message,
    score_telegram_quiz_answer,
    set_bot_step,
    setup_inline_keyboard,
)
from app.modules.channels.escalation import (
    IST,
    dose_inline_keyboard,
    evaluate_due_escalations,
    execute_escalation_stage,
)
from app.modules.voice.router import execute_voice_turn

router = APIRouter(prefix="/api/v1", tags=["channels"])
logger = logging.getLogger(__name__)


class ReminderDispatchRequest(BaseModel):
    """Send a dose reminder via WhatsApp/Telegram and escalate to Voice Call if ignored."""

    actor_user_id: str
    care_profile_id: str
    channel: str = "whatsapp"  # whatsapp | telegram
    simulate_unanswered: bool = False
    stage: str | None = None  # pre_15m | platform_due | auto_call_30m | caretaker_call_60m


class RunDueEscalationsRequest(BaseModel):
    """Trigger time-based evaluation of -15m / due / +30m call / +60m caretaker reminders."""

    care_profile_id: str | None = None
    simulated_hour: int | None = None
    simulated_minute: int | None = None


class McpCallRequest(BaseModel):
    """Invoke a CareRakho MCP tool from an external WhatsApp/Telegram/AI agent."""

    tool_name: str
    arguments: dict[str, Any] = {}


class ChannelLinkCodeRequest(BaseModel):
    """Generate a 6-digit code allowing a user to bind Telegram/WhatsApp to an existing CareProfile."""

    actor_user_id: str
    care_profile_id: str
    channel: str = "telegram"


class ManualChannelLinkRequest(BaseModel):
    """Manually bind (or reassign) a Telegram ID or WhatsApp number to an owned CareProfile."""

    actor_user_id: str
    care_profile_id: str
    channel: str = "telegram"
    sender_handle: str


async def _send_telegram_reply(
    chat_id: int | str,
    text: str,
    settings: Settings,
    override_token: str | None = None,
    reply_markup: dict[str, object] | None = CARERAKHO_REPLY_KEYBOARD,
) -> bool:
    return await send_telegram_message(
        chat_id,
        text,
        settings,
        override_token=override_token,
        reply_markup=reply_markup,
    )


async def _download_telegram_file(
    file_id: str, settings: Settings, override_token: str | None = None
) -> tuple[bytes, str] | None:
    token = get_effective_telegram_token(settings, override_token)
    if not token:
        return None
    try:
        async with httpx.AsyncClient(timeout=20.0) as client:
            meta = await client.get(
                f"https://api.telegram.org/bot{token}/getFile",
                params={"file_id": file_id},
            )
            meta.raise_for_status()
            file_path = meta.json()["result"]["file_path"]
            dl = await client.get(f"https://api.telegram.org/file/bot{token}/{file_path}")
            dl.raise_for_status()
            return dl.content, Path(file_path).name
    except Exception:
        return None


async def _send_whatsapp_reply(to_number: str, text: str, settings: Settings) -> bool:
    token = settings.whatsapp_token.strip()
    phone_id = settings.whatsapp_phone_number_id.strip()
    if not token or not phone_id:
        return False
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(
                f"https://graph.facebook.com/v20.0/{phone_id}/messages",
                headers={"Authorization": f"Bearer {token}"},
                json={
                    "messaging_product": "whatsapp",
                    "to": to_number,
                    "type": "text",
                    "text": {"body": text},
                },
            )
            return resp.is_success
    except Exception:
        return False


async def _place_twilio_voice_call(to_number: str, twiml_message: str, settings: Settings) -> bool:
    sid = settings.twilio_account_sid.strip()
    auth_token = settings.twilio_auth_token.strip()
    from_num = settings.twilio_from_number.strip()
    if not sid or not auth_token or not from_num or not to_number.startswith("+"):
        return False
    twiml = (
        f'<Response><Say language="hi-IN">{twiml_message}</Say>'
        '<Say language="en-IN">Please take your scheduled medicine or reply on WhatsApp.</Say></Response>'
    )
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(
                f"https://api.twilio.com/2010-04-01/Accounts/{sid}/Calls.json",
                auth=(sid, auth_token),
                data={"To": to_number, "From": from_num, "Twiml": twiml},
            )
            return resp.is_success
    except Exception:
        return False


async def _ingest_channel_rx_photo(
    *,
    db: AsyncSession,
    settings: Settings,
    care_profile_id: str,
    actor_user_id: str,
    file_bytes: bytes,
    filename: str,
    content_type: str,
    channel: str,
    sender_handle: str,
) -> dict[str, object]:
    """Save a prescription photo sent over WhatsApp/Telegram, extract via CareRx, and log event."""
    checksum = hashlib.sha256(file_bytes).hexdigest()
    safe_name = Path(filename or "whatsapp_rx.jpg").name
    stored_path = settings.upload_path() / f"{checksum[:12]}_{safe_name}"
    stored_path.write_bytes(file_bytes)

    doc = Document(
        care_profile_id=care_profile_id,
        doc_type="prescription",
        filename=safe_name,
        storage_path=str(stored_path),
        sha256=checksum,
        provenance=f"{channel}_upload",
        uploaded_by_user_id=actor_user_id,
    )
    db.add(doc)
    await db.flush()

    extraction = await extract_prescription_content(file_bytes, safe_name, content_type, settings)
    rx = await _create_pending_rx_from_drafts(
        db,
        care_profile_id=care_profile_id,
        actor_user_id=actor_user_id,
        document_id=doc.id,
        doctor_name=extraction.doctor_name,
        clinic_name=f"{channel.title()} Upload ({sender_handle})",
        clinic_phone=extraction.clinic_phone,
        extraction_source=f"{channel}_{extraction.extraction_source}",
        notes=extraction.notice or "Received via messaging bot.",
        drafts=extraction.regimens,
    )

    extracted_names = [d.brand_name for d in extraction.regimens]
    if extracted_names:
        med_str = ", ".join(extracted_names)
        reply_hi = (
            f"✅ आपकी पर्ची ({rx.reference_code}) से {len(extracted_names)} दवाई निकाली गई: {med_str}।\n"
            "नीचे 'हाँ, सभी दवाइयाँ चालू करें' दबाकर शेड्यूल शुरू करें।"
        )
        reply_en = (
            f"Prescription {rx.reference_code} extracted {len(extracted_names)} medicine(s): {med_str}. "
            "Tap below to activate your daily reminders."
        )
    else:
        reply_hi = (
            f"धन्यवाद! आपकी पर्ची ({rx.reference_code}) सुरक्षित सहेजी गई है। "
            "अब चैट में दवाई का नाम लिखें (जैसे: Dolo 650 1-0-1) या वेबसाइट पर जोड़ें।"
        )
        reply_en = (
            f"Received! Prescription {rx.reference_code} is saved. Type a medicine name in chat "
            "(e.g. 'Dolo 650 1-0-1 After food') or review on the CareRakho dashboard."
        )

    event = ChannelEvent(
        care_profile_id=care_profile_id,
        channel=channel,
        direction="inbound",
        message_type="rx_photo",
        sender_handle=sender_handle,
        inbound_text=f"[Rx Photo: {safe_name}]",
        intent="rx_photo_upload",
        response_text=f"{reply_hi} | {reply_en}",
        escalation_level=0,
        status="delivered",
    )
    db.add(event)
    await db.commit()
    return {
        "channel": channel,
        "message_type": "rx_photo",
        "prescription_id": rx.id,
        "reference_code": rx.reference_code,
        "extraction_source": extraction.extraction_source,
        "extracted_medicines": extracted_names,
        "reply_hi": reply_hi,
        "reply_en": reply_en,
        "event_id": event.id,
    }


def _is_placeholder_name(name: str | None) -> bool:
    clean = (name or "").strip()
    return (
        not clean
        or clean.startswith("Patient (")
        or clean.startswith("@")
        or clean in {"CareRakho Friend", "New Friend", "Friend"}
    )


async def _upgrade_placeholder_name(
    db: AsyncSession, user: User | None, prof: CareProfile | None, display_hint: str | None
) -> None:
    clean_hint = (display_hint or "").strip()
    if not clean_hint:
        return
    changed = False
    if user is not None and _is_placeholder_name(user.display_name):
        user.display_name = clean_hint[:120]
        changed = True
    if prof is not None and _is_placeholder_name(prof.display_name):
        prof.display_name = clean_hint[:120]
        changed = True
    if changed:
        await db.flush()


async def _resolve_channel_user_and_profile(
    db: AsyncSession,
    channel: str,
    sender_handle: str,
    care_profile_id: str | None = None,
    external_username: str | None = None,
    display_hint: str | None = None,
) -> tuple[CareProfile, str, bool]:
    """Resolve an existing patient profile for this sender, or auto-onboard a new patient profile!"""
    clean_handle = sender_handle.strip()
    clean_channel = (
        channel.strip().lower() if channel in {"whatsapp", "telegram"} else "whatsapp"
    )
    clean_username = (external_username or "").strip().lstrip("@").lower() or None

    if care_profile_id:
        prof = await db.get(CareProfile, care_profile_id)
        if prof is not None:
            return prof, prof.owner_user_id, False

    variants = normalize_channel_handle_variants(clean_channel, clean_handle)

    # 1. Explicit ChannelLink lookup takes top priority
    link = await db.scalar(
        select(ChannelLink).where(
            ChannelLink.channel == clean_channel,
            ChannelLink.sender_handle.in_(variants),
        )
    )
    if link is not None:
        prof = await db.get(CareProfile, link.care_profile_id)
        if prof is not None:
            if clean_username and link.external_username != clean_username:
                link.external_username = clean_username
                link.display_label = f"@{clean_username} ({clean_handle})"
            user_obj = await db.get(User, link.user_id)
            await _upgrade_placeholder_name(db, user_obj, prof, display_hint)
            return prof, link.user_id, False

    # 2. Legacy User lookup (phone_masked or channel slug)
    clean_slug_suffix = re.sub(r"[^a-z0-9]", "", clean_handle.lower())[:24]
    user = await db.scalar(
        select(User).where(
            User.phone_masked.in_(variants)
            | (User.slug == f"{clean_channel}-{clean_slug_suffix}")
        )
    )
    if user is not None:
        prof = await db.scalar(
            select(CareProfile)
            .where(CareProfile.owner_user_id == user.id)
            .order_by(CareProfile.created_at)
        )
        if prof is not None:
            await _upgrade_placeholder_name(db, user, prof, display_hint)
            # Backfill ChannelLink so users can view and unlink this handle in UI
            existing_link = await db.scalar(
                select(ChannelLink).where(
                    ChannelLink.channel == clean_channel,
                    ChannelLink.sender_handle == clean_handle,
                )
            )
            if existing_link is None and clean_handle not in {"+91-98XXXXXX10", "patient", "whatsapp-user"}:
                db.add(
                    ChannelLink(
                        user_id=user.id,
                        care_profile_id=prof.id,
                        channel=clean_channel,
                        sender_handle=clean_handle,
                        external_username=clean_username,
                        display_label=f"@{clean_username} ({clean_handle})" if clean_username else clean_handle,
                    )
                )
                await db.flush()
            return prof, user.id, False

    # Fallback to existing first profile only if sender handle is generic simulator placeholder
    if clean_handle in {"+91-98XXXXXX10", "patient", "whatsapp-user"}:
        first_prof = await db.scalar(select(CareProfile).order_by(CareProfile.created_at))
        if first_prof is not None:
            return first_prof, first_prof.owner_user_id, False

    # 3. Auto-onboard new user directly from WhatsApp or Telegram with guaranteed-unique slug
    slug = f"{clean_channel}-{clean_slug_suffix or 'user'}-{secrets.token_hex(3)}"[:58]
    friendly_name = (display_hint or "").strip() or "CareRakho Friend"
    new_user = User(
        slug=slug,
        display_name=friendly_name[:120],
        preferred_language="hinglish",
        phone_masked=clean_handle[:160],
    )
    db.add(new_user)
    await db.flush()

    circle = CareCircle(name=f"{new_user.display_name[:105]}'s CareCircle")
    db.add(circle)
    await db.flush()

    new_prof = CareProfile(
        slug=f"{slug}-self"[:64],
        owner_user_id=new_user.id,
        display_name=new_user.display_name,
        age=65,
        relationship_label="Self",
        conditions_json=["General Health / Blood Pressure"],
        emergency_contact="112",
    )
    db.add(new_prof)
    await db.flush()

    db.add(
        ChannelLink(
            user_id=new_user.id,
            care_profile_id=new_prof.id,
            channel=clean_channel,
            sender_handle=clean_handle[:120],
            external_username=clean_username[:120] if clean_username else None,
            display_label=(
                f"@{clean_username} ({clean_handle})" if clean_username else clean_handle
            )[:160],
        )
    )
    await db.flush()
    return new_prof, new_user.id, True


async def _detach_channel_handle(
    db: AsyncSession,
    channel: str,
    sender_handle: str,
) -> int:
    """Completely unlink a Telegram/WhatsApp handle from any existing User/CareProfile."""
    variants = normalize_channel_handle_variants(channel, sender_handle)
    existing_links = list(
        (
            await db.scalars(
                select(ChannelLink).where(
                    ChannelLink.channel == channel,
                    ChannelLink.sender_handle.in_(variants),
                )
            )
        ).all()
    )
    removed = len(existing_links)
    for lk in existing_links:
        await db.delete(lk)

    clean_slug_suffix = re.sub(r"[^a-z0-9]", "", sender_handle.lower())[:24]
    legacy_users = list(
        (
            await db.scalars(
                select(User).where(
                    User.phone_masked.in_(variants)
                    | (User.slug == f"{channel}-{clean_slug_suffix}")
                )
            )
        ).all()
    )
    for u in legacy_users:
        if u.phone_masked in variants:
            u.phone_masked = "unlinked"
        if u.slug.startswith(f"{channel}-"):
            u.slug = f"unlinked-{str(uuid4())[:8]}"

    # Expire any active login PINs bound to the unlinked handle
    now = datetime.now(UTC)
    active_codes = list(
        (
            await db.scalars(
                select(ChannelLoginCode).where(
                    ChannelLoginCode.channel == channel,
                    ChannelLoginCode.sender_handle.in_(variants),
                    ChannelLoginCode.used_at.is_(None),
                )
            )
        ).all()
    )
    for c in active_codes:
        c.used_at = now

    await db.flush()
    return removed + len(legacy_users)


def _maybe_generate_channel_pin(
    db: AsyncSession,
    user_id: str,
    channel: str,
    sender_handle: str,
    text: str,
) -> str | None:
    lower = text.strip().lower()
    trigger_words = ["login", "pin", "portal", "code", "website", "passcode", "otp"]
    if any(w in lower for w in trigger_words):
        raw_pin = f"{secrets.randbelow(900000) + 100000}"
        salt = secrets.token_hex(16)
        code_entry = ChannelLoginCode(
            user_id=user_id,
            channel=channel,
            sender_handle=sender_handle,
            code_hash=_hash_password(raw_pin, salt),
            salt=salt,
            expires_at=datetime.now(UTC) + timedelta(minutes=15),
        )
        db.add(code_entry)
        return raw_pin
    return None


async def _resolve_default_profile(
    db: AsyncSession, care_profile_id: str | None
) -> tuple[CareProfile, str]:
    if care_profile_id:
        prof = await db.get(CareProfile, care_profile_id)
        if prof is not None:
            return prof, prof.owner_user_id
    prof = await db.scalar(select(CareProfile).order_by(CareProfile.created_at))
    if prof is None:
        raise HTTPException(status_code=404, detail="No CareProfile found.")
    return prof, prof.owner_user_id



@router.get("/channels/links")
async def list_channel_links(
    actor_user_id: str = Query(...),
    db: AsyncSession = Depends(get_db),
) -> dict[str, object]:
    """List Telegram and WhatsApp handles linked to profiles owned by the active user."""
    owned_profiles = list(
        (
            await db.scalars(
                select(CareProfile).where(CareProfile.owner_user_id == actor_user_id)
            )
        ).all()
    )
    profile_map = {p.id: p for p in owned_profiles}
    profile_ids = list(profile_map.keys())

    links: list[ChannelLink] = []
    if profile_ids:
        links = list(
            (
                await db.scalars(
                    select(ChannelLink)
                    .where(
                        (ChannelLink.user_id == actor_user_id)
                        | ChannelLink.care_profile_id.in_(profile_ids)
                    )
                    .order_by(ChannelLink.created_at.desc())
                )
            ).all()
        )

    # Also backfill legacy phone_masked handle if it looks like a channel handle and no ChannelLink exists yet
    user = await db.get(User, actor_user_id)
    if (
        user is not None
        and user.phone_masked
        and user.phone_masked not in {"unlinked", ""}
        and "@" not in user.phone_masked
        and owned_profiles
        and not any(lk.sender_handle == user.phone_masked for lk in links)
    ):
        inferred_channel = "telegram" if user.phone_masked.startswith("tg:") else "whatsapp"
        existing_global = await db.scalar(
            select(ChannelLink).where(
                ChannelLink.channel == inferred_channel,
                ChannelLink.sender_handle == user.phone_masked,
            )
        )
        if existing_global is None:
            new_lk = ChannelLink(
                user_id=user.id,
                care_profile_id=owned_profiles[0].id,
                channel=inferred_channel,
                sender_handle=user.phone_masked,
                display_label=user.phone_masked,
            )
            db.add(new_lk)
            await db.commit()
            links.append(new_lk)

    return {
        "links": [
            {
                "id": lk.id,
                "channel": lk.channel,
                "sender_handle": lk.sender_handle,
                "external_username": lk.external_username,
                "display_label": lk.display_label or lk.sender_handle,
                "care_profile_id": lk.care_profile_id,
                "care_profile_name": (
                    profile_map[lk.care_profile_id].display_name
                    if lk.care_profile_id in profile_map
                    else "CareProfile"
                ),
                "created_at": lk.created_at.isoformat(),
            }
            for lk in links
        ]
    }


@router.post("/channels/links/code")
async def create_channel_link_code(
    payload: ChannelLinkCodeRequest,
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    """Generate a 6-digit /link code (and direct Telegram deep link) for an existing CareProfile."""
    profile = await assert_profile_access(
        db, payload.actor_user_id, payload.care_profile_id, required_permission="can_view_adherence"
    )
    if profile.owner_user_id != payload.actor_user_id:
        raise HTTPException(status_code=403, detail="Only the profile owner can link a messaging handle.")

    raw_code = f"{secrets.randbelow(900000) + 100000}"
    salt = secrets.token_hex(16)
    db.add(
        ChannelLoginCode(
            user_id=payload.actor_user_id,
            channel="link_telegram",
            sender_handle=profile.id,
            code_hash=_hash_password(raw_code, salt),
            salt=salt,
            expires_at=datetime.now(UTC) + timedelta(minutes=15),
        )
    )
    bot_username = await ensure_telegram_bot_metadata(settings, db=db)
    if not bot_username:
        bot_username = get_effective_telegram_username(settings)
    await db.commit()
    deep_link = f"https://t.me/{bot_username}?start=link_{raw_code}" if bot_username else None
    return {
        "link_code": raw_code,
        "command": f"/link {raw_code}",
        "deep_link": deep_link,
        "bot_username": bot_username or None,
        "care_profile_id": profile.id,
        "care_profile_name": profile.display_name,
        "expires_in_minutes": 15,
    }


@router.post("/channels/links/manual")
async def link_channel_manually(
    payload: ManualChannelLinkRequest,
    db: AsyncSession = Depends(get_db),
) -> dict[str, object]:
    """Manually attach (and move from any previous profile) a Telegram ID or phone to an owned CareProfile."""
    profile = await assert_profile_access(
        db, payload.actor_user_id, payload.care_profile_id, required_permission="can_view_adherence"
    )
    if profile.owner_user_id != payload.actor_user_id:
        raise HTTPException(status_code=403, detail="Only the profile owner can link a messaging handle.")

    clean_channel = payload.channel if payload.channel in {"whatsapp", "telegram"} else "telegram"
    raw = payload.sender_handle.strip()
    if not raw:
        raise HTTPException(status_code=400, detail="Handle or phone number is required.")

    canonical = f"tg:{raw.lstrip('@')}" if clean_channel == "telegram" and raw.lstrip("@").isdigit() else raw
    await _detach_channel_handle(db, clean_channel, canonical)

    link = ChannelLink(
        user_id=payload.actor_user_id,
        care_profile_id=profile.id,
        channel=clean_channel,
        sender_handle=canonical,
        external_username=raw.lstrip("@").lower() if clean_channel == "telegram" and not raw.lstrip("@").isdigit() else None,
        display_label=canonical,
    )
    db.add(link)
    await db.commit()
    return {
        "status": "linked",
        "link_id": link.id,
        "channel": clean_channel,
        "sender_handle": canonical,
        "care_profile_id": profile.id,
    }


@router.delete("/channels/links/{link_id}")
async def unlink_channel(
    link_id: str,
    actor_user_id: str = Query(...),
    db: AsyncSession = Depends(get_db),
) -> dict[str, object]:
    """Unlink a Telegram or WhatsApp handle from a CareProfile so it can be linked elsewhere."""
    link = await db.get(ChannelLink, link_id)
    if link is None:
        raise HTTPException(status_code=404, detail="Linked channel not found.")

    profile = await db.get(CareProfile, link.care_profile_id)
    if link.user_id != actor_user_id and (profile is None or profile.owner_user_id != actor_user_id):
        raise HTTPException(status_code=403, detail="Only the account owner can unlink this handle.")

    channel = link.channel
    handle = link.sender_handle
    await _detach_channel_handle(db, channel, handle)
    await db.commit()
    return {"status": "unlinked", "channel": channel, "sender_handle": handle}


@router.get("/profiles/{care_profile_id}/channels")
async def list_channel_events(
    care_profile_id: str,
    actor_user_id: str = Query(...),
    db: AsyncSession = Depends(get_db),
) -> dict[str, object]:
    """List WhatsApp, Telegram, Voice Call, and MCP history for caretaker monitoring."""
    await assert_profile_access(
        db, actor_user_id, care_profile_id, required_permission="can_view_adherence"
    )
    events = list(
        (
            await db.scalars(
                select(ChannelEvent)
                .where(ChannelEvent.care_profile_id == care_profile_id)
                .order_by(ChannelEvent.created_at.desc())
                .limit(40)
            )
        ).all()
    )
    return {
        "care_profile_id": care_profile_id,
        "events": [
            {
                "id": ev.id,
                "channel": ev.channel,
                "direction": ev.direction,
                "message_type": ev.message_type,
                "sender_handle": ev.sender_handle,
                "inbound_text": ev.inbound_text,
                "intent": ev.intent,
                "response_text": ev.response_text,
                "escalation_level": ev.escalation_level,
                "status": ev.status,
                "created_at": ev.created_at.isoformat(),
            }
            for ev in events
        ],
    }


@router.post("/channels/simulate")
async def simulate_channel_message(
    care_profile_id: str = Form(...),
    actor_user_id: str = Form(...),
    channel: str = Form("whatsapp"),  # whatsapp | telegram
    message_type: str = Form("text"),  # text | voice_note | rx_photo
    text: str = Form(""),
    sender_handle: str = Form("+91-98XXXXXX10"),
    file: UploadFile | None = File(default=None),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    """Process a WhatsApp or Telegram text, voice note, or prescription photo and sync to website."""
    clean_channel = channel if channel in {"whatsapp", "telegram"} else "whatsapp"
    clean_handle = sender_handle.strip() or "+91-98XXXXXX10"

    # Support auto-onboarding simulation: if handle is custom, resolve or create profile
    target_prof_id = care_profile_id if care_profile_id and care_profile_id != "auto" else None
    if target_prof_id:
        await assert_profile_access(
            db, actor_user_id, target_prof_id, required_permission="can_view_adherence"
        )
    profile, owner_id, is_new = await _resolve_channel_user_and_profile(
        db, clean_channel, clean_handle, target_prof_id
    )

    if message_type == "rx_photo":
        if file is None:
            raise HTTPException(status_code=400, detail="Attach a prescription image or PDF.")
        file_bytes = await file.read()
        if not file_bytes:
            raise HTTPException(status_code=400, detail="Uploaded prescription file is empty.")
        res = await _ingest_channel_rx_photo(
            db=db,
            settings=settings,
            care_profile_id=profile.id,
            actor_user_id=owner_id,
            file_bytes=file_bytes,
            filename=file.filename or "rx_photo.jpg",
            content_type=file.content_type or "image/jpeg",
            channel=clean_channel,
            sender_handle=clean_handle,
        )
        return {"is_new_user": is_new, "care_profile_id": profile.id, **res}

    generated_pin = _maybe_generate_channel_pin(db, owner_id, clean_channel, clean_handle, text)
    if generated_pin:
        pin_hi = (
            f"Aapka CareRakho Web Login PIN: 🔑 {generated_pin} (15 min valid).\n"
            "CareRakho website par 'WhatsApp / Telegram PIN Login' mein ye code daalkar bina password ke dashboard open karein!"
        )
        pin_en = (
            f"Your CareRakho Web Login PIN is: 🔑 {generated_pin} (valid 15 mins).\n"
            "Open the CareRakho website, click 'WhatsApp / Telegram PIN Login', and enter this PIN to access your dashboard without a password!"
        )
        event = ChannelEvent(
            care_profile_id=profile.id,
            channel=clean_channel,
            direction="inbound",
            message_type="text",
            sender_handle=clean_handle,
            inbound_text=text,
            intent="request_portal_pin",
            response_text=f"{pin_hi} | {pin_en}",
            escalation_level=0,
            status="delivered",
        )
        db.add(event)
        await db.commit()
        return {
            "event_id": event.id,
            "channel": clean_channel,
            "message_type": message_type,
            "is_new_user": is_new,
            "generated_pin": generated_pin,
            "reply_hi": pin_hi,
            "reply_en": pin_en,
            "intent": "request_portal_pin",
            "care_profile_id": profile.id,
        }

    if text.strip() and _looks_like_family_story(text) and "dawai" not in text.lower() and "login" not in text.lower():
        mood_val = _categorize_mood(text, fallback="happy")
        await _capture_channel_family_moment(
            db=db,
            settings=settings,
            profile=profile,
            actor_user_id=owner_id,
            author_name=profile.display_name,
            channel=clean_channel,
            story_text=text.strip(),
            mood=mood_val,
        )
        reply_hi = f"💛 Bahut accha! Aapki baat/kahani ('{mood_val.replace('_', ' ')}') CareCircle website par save ho gayi hai. Parivar ab ise dekh aur reply kar sakta hai!"
        reply_en = f"💛 Saved your story/moment ('{mood_val.replace('_', ' ')}') directly to CareCircle Family Moments!"
        event = ChannelEvent(
            care_profile_id=profile.id,
            channel=clean_channel,
            direction="inbound",
            message_type=message_type,
            sender_handle=clean_handle,
            inbound_text=text.strip(),
            intent="family_moment_captured",
            response_text=f"{reply_hi} | {reply_en}",
            escalation_level=0,
            status="delivered",
        )
        db.add(event)
        await db.commit()
        return {
            "event_id": event.id,
            "channel": clean_channel,
            "message_type": message_type,
            "is_new_user": is_new,
            "generated_pin": None,
            "reply_hi": reply_hi,
            "reply_en": reply_en,
            "intent": "family_moment_captured",
            "care_profile_id": profile.id,
        }

    audio_bytes = (
        await file.read()
        if (message_type == "voice_note" and file is not None and not text.strip())
        else None
    )
    voice_res = await execute_voice_turn(
        db=db,
        settings=settings,
        care_profile_id=profile.id,
        actor_user_id=owner_id,
        transcript=text,
        audio_bytes=audio_bytes,
        audio_filename=(file.filename if file else None) or "voice_note.ogg",
    )

    reply_hi = str(voice_res.get("reply_hi") or "")
    reply_en = str(voice_res.get("reply_en") or "")
    intent = str(voice_res.get("intent") or "unknown")

    if is_new:
        welcome_prefix = (
            f"Namaste! 🙏 Swagatam CareRakho mein. Aapka account ({clean_handle}) automatically create ho gaya hai. "
            "Aap yahan bina kisi app ke apni parchi ki photo bhej sakte hain, ya bol kar puch sakte hain 'aaj kaunsi dawai leni hai?'. "
            "Website par login ke liye 'LOGIN' likhein.\n\n"
        )
        reply_hi = f"{welcome_prefix}{reply_hi}"
        reply_en = f"Welcome to CareRakho! Your account ({clean_handle}) has been created automatically. You can send Rx photos or ask any medicine questions here anytime. Type 'LOGIN' to get a web dashboard PIN.\n\n{reply_en}"

    event = ChannelEvent(
        care_profile_id=profile.id,
        channel=clean_channel,
        direction="inbound",
        message_type=message_type,
        sender_handle=clean_handle,
        inbound_text=str(voice_res.get("transcript") or text or "[Voice Note]"),
        intent=intent,
        response_text=f"{reply_hi} | {reply_en}",
        escalation_level=2 if voice_res.get("is_urgent") else 0,
        status="escalated_call" if voice_res.get("is_urgent") else "delivered",
    )
    db.add(event)
    await db.commit()

    return {
        "event_id": event.id,
        "channel": clean_channel,
        "message_type": message_type,
        "is_new_user": is_new,
        "generated_pin": None,
        "reply_hi": reply_hi,
        "reply_en": reply_en,
        "intent": intent,
        "care_profile_id": profile.id,
    }


@router.post("/channels/reminders/dispatch")
async def dispatch_reminder_or_escalate(
    payload: ReminderDispatchRequest,
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    """Send dose reminder over WhatsApp/Telegram; auto-escalate to Voice Call if ignored/unapproved."""
    profile: CareProfile = await assert_profile_access(
        db, payload.actor_user_id, payload.care_profile_id, required_permission="can_view_adherence"
    )
    clean_channel = payload.channel if payload.channel in {"whatsapp", "telegram"} else "whatsapp"
    today = date.today()

    pending_doses = list(
        (
            await db.scalars(
                select(DoseEvent).where(
                    DoseEvent.care_profile_id == payload.care_profile_id,
                    DoseEvent.scheduled_date == today,
                    DoseEvent.status.in_(["scheduled", "unconfirmed_intake"]),
                )
            )
        ).all()
    )
    if not pending_doses:
        return {
            "status": "no_pending_doses",
            "escalation_level": 0,
            "message": "All scheduled doses for today are already confirmed or missed.",
        }

    regimens = list(
        (
            await db.scalars(
                select(MedicationRegimen).where(MedicationRegimen.care_profile_id == payload.care_profile_id)
            )
        ).all()
    )
    reg_map = {r.id: r for r in regimens}
    med_list = ", ".join(
        f"{reg_map[d.regimen_id].brand_name} ({d.slot_label})"
        for d in pending_doses
        if d.regimen_id in reg_map
    )

    if payload.stage in {"pre_15m", "platform_due", "auto_call_30m", "caretaker_call_60m"}:
        stage_res = await execute_escalation_stage(
            db,
            profile=profile,
            pending_doses=pending_doses,
            med_summary=med_list,
            stage=payload.stage,
            settings=settings,
            actor_user_id=payload.actor_user_id,
            preferred_channel=clean_channel,
            twiml_callback=_place_twilio_voice_call,
        )
        await db.commit()
        return {
            "status": (
                "caretaker_escalated"
                if payload.stage == "caretaker_call_60m"
                else ("escalated_to_voice_call" if payload.stage == "auto_call_30m" else "reminder_sent")
            ),
            "stage": payload.stage,
            "escalation_level": stage_res.get("escalation_level", 1),
            "channel": clean_channel,
            "reminder_text": stage_res.get("message", ""),
            "voice_call": (
                {
                    "live_twilio_placed": stage_res.get("live_twilio_placed", False),
                    "call_script": stage_res.get("call_script"),
                }
                if stage_res.get("call_script")
                else None
            ),
            "caretakers_pinged_telegram": stage_res.get("caretakers_pinged_telegram", 0),
        }

    # Check if an unanswered Stage 1 reminder already exists today
    prior_unanswered = await db.scalar(
        select(ChannelEvent).where(
            ChannelEvent.care_profile_id == payload.care_profile_id,
            ChannelEvent.message_type == "reminder",
            ChannelEvent.status == "awaiting_reply",
        )
    )

    should_escalate_call = payload.simulate_unanswered or prior_unanswered is not None
    reminder_text = (
        f"⏰ 15-Min Pre-Reminder — Namaste {profile.display_name} ji! Aapki dawai ({med_list}) lene ka samay ho raha hai. "
        "Kripya 'Haan, Dawai Le Li' button dabayein ya voice note bhejein."
    )

    reminder_ev = ChannelEvent(
        care_profile_id=payload.care_profile_id,
        channel=clean_channel,
        direction="outbound",
        message_type="reminder",
        sender_handle="CareRakho Bot (-15m Pre-Alert)",
        inbound_text="",
        intent="dose_reminder",
        response_text=reminder_text,
        escalation_level=1,
        status="escalated_call" if should_escalate_call else "awaiting_reply",
    )
    db.add(reminder_ev)
    await db.flush()

    if clean_channel == "telegram":
        tg_link = await db.scalar(
            select(ChannelLink).where(
                ChannelLink.care_profile_id == payload.care_profile_id,
                ChannelLink.channel == "telegram",
            )
        )
        if tg_link is not None:
            tg_chat = tg_link.sender_handle.replace("tg:", "").strip()
            if tg_chat.isdigit():
                prefix = "📞 Urgent Care Call Reminder" if should_escalate_call else "⏰ CareRakho 15-Min Reminder"
                await _send_telegram_reply(
                    tg_chat,
                    f"{prefix}:\n{reminder_text}",
                    settings,
                    reply_markup=dose_inline_keyboard(settings.frontend_public_url),
                )

    call_event_payload = None
    caretakers_pinged = 0
    if should_escalate_call:
        if prior_unanswered is not None:
            prior_unanswered.status = "escalated_call"

        call_script = (
            f"Namaste {profile.display_name} ji, CareRakho se health reminder call hai. "
            f"Aapki {med_list} lene ka samay ho gaya hai. Kripya apni dawai le lein aur "
            "confirm karne ke liye Haan Le Li dabayein ya Telegram par reply karein."
        )
        live_called = await _place_twilio_voice_call(profile.emergency_contact, call_script, settings)
        call_ev = ChannelEvent(
            care_profile_id=payload.care_profile_id,
            channel="voice_call",
            direction="outbound",
            message_type="call_escalation",
            sender_handle="CareRakho Auto-Caller",
            inbound_text="Unanswered message reminder escalation",
            intent="voice_call_reminder",
            response_text=call_script,
            escalation_level=2,
            status="delivered" if live_called else "escalated_call",
        )
        db.add(call_ev)
        # Also trigger Stage 4 caretaker alert so connected CareCircle caregivers call to clarify!
        cg_res = await execute_escalation_stage(
            db,
            profile=profile,
            pending_doses=pending_doses,
            med_summary=med_list,
            stage="caretaker_call_60m",
            settings=settings,
            actor_user_id=payload.actor_user_id,
            preferred_channel=clean_channel,
        )
        caretakers_pinged = int(cg_res.get("caretakers_pinged_telegram") or 0)
        await db.flush()
        call_event_payload = {
            "event_id": call_ev.id,
            "live_twilio_placed": live_called,
            "call_script": call_script,
        }

    await record_audit_log(
        db,
        actor_user_id=payload.actor_user_id,
        care_profile_id=payload.care_profile_id,
        action="channel_reminder_escalated" if should_escalate_call else "channel_reminder_sent",
        resource_type="channel_event",
        resource_id=reminder_ev.id,
        details={"channel": clean_channel, "escalated_to_call": should_escalate_call},
    )
    await db.commit()
    return {
        "status": "escalated_to_voice_call" if should_escalate_call else "reminder_sent",
        "escalation_level": 2 if should_escalate_call else 1,
        "channel": clean_channel,
        "reminder_text": reminder_text,
        "voice_call": call_event_payload,
        "caretakers_pinged_telegram": caretakers_pinged,
    }


@router.post("/channels/reminders/run-due")
async def run_due_reminder_escalations(
    payload: RunDueEscalationsRequest | None = None,
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    """Evaluate all due dose reminders across -15m -> 0m platform -> +30m call -> +60m caretaker stages."""
    now_ist = datetime.now(IST)
    if payload and payload.simulated_hour is not None and payload.simulated_minute is not None:
        now_ist = now_ist.replace(
            hour=max(0, min(23, payload.simulated_hour)),
            minute=max(0, min(59, payload.simulated_minute)),
            second=0,
            microsecond=0,
        )
    actions = await evaluate_due_escalations(
        db,
        settings,
        care_profile_id=payload.care_profile_id if payload else None,
        now_ist=now_ist,
        twiml_callback=_place_twilio_voice_call,
    )
    return {"checked_at": now_ist.isoformat(), "actions_count": len(actions), "actions": actions}


def _extract_name_update(text: str) -> str | None:
    """Extract a first/display name from '/name Harsh', 'Mera naam Harsh hai', or 'My name is Harsh'."""
    clean = text.strip()
    if clean.lower().startswith("/name"):
        rest = clean[5:].strip()
        return rest[:80] if rest else ""
    m = re.match(
        r"^(?:mera\s+naam|my\s+name\s+is|i\s+am|main)\s+([a-zA-Z\u0900-\u097F][a-zA-Z\u0900-\u097F\s.'-]{1,40})(?:\s+hai|\s+hoon)?[.!]*$",
        clean,
        re.IGNORECASE,
    )
    if m:
        return m.group(1).strip()
    return None


@router.get("/channels/telegram/health")
async def telegram_health(
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    """Expose non-secret Telegram Bot & Webhook status so setup issues are caught instantly."""
    return await inspect_telegram_health(settings, db=db)


def _family_moment_keyboard(frontend_url: str, magic_url: str | None = None) -> dict[str, object]:
    """Elderly-friendly clickable Telegram inline buttons for sharing daily moods, songs & videos."""
    family_url = magic_url or f"{frontend_url.rstrip('/')}/?tab=family"
    return {
        "inline_keyboard": [
            [
                {"text": "😊 Khush Hoon (Happy)", "callback_data": "mood:happy"},
                {"text": "🙏 Shukraguzar", "callback_data": "mood:grateful"},
            ],
            [
                {"text": "💛 Apno Ki Yaad (Missing)", "callback_data": "mood:missing_family"},
                {"text": "📞 Sunday Reunion Ping", "callback_data": "cmd:reunion"},
            ],
            [{"text": "🎬 CareCircle Website Kholein", "url": family_url}],
        ]
    }


def _categorize_mood(text: str, fallback: str = "happy") -> str:
    lowered = text.lower()
    if any(w in lowered for w in ("miss", "yaad", "akela", "lonely", "bachon", "kids")):
        return "missing_family"
    if any(w in lowered for w in ("thank", "shukr", "blessed", "grateful", "dhanyawad", "aashirvaad")):
        return "grateful"
    if any(w in lowered for w in ("peace", "shant", "calm", "chai", "dhoop", "park")):
        return "calm"
    if any(w in lowered for w in ("happy", "khush", "badhiya", "maza", "good", "accha")):
        return "happy"
    return fallback


def _looks_like_family_story(text: str) -> bool:
    lowered = text.lower()
    keywords = (
        "story",
        "kahani",
        "family",
        "parivar",
        "kids",
        "bachon",
        "bacchon",
        "song",
        "gaana",
        "video",
        "miss you",
        "yaad aa",
        "aaj ka din",
        "happy day",
        "khush hoon",
        "reunion",
    )
    return any(k in lowered for k in keywords)


async def _capture_channel_family_moment(
    *,
    db: AsyncSession,
    settings: Settings,
    profile: CareProfile,
    actor_user_id: str,
    author_name: str,
    channel: str,
    story_text: str,
    mood: str,
    media_bytes: bytes | None = None,
    media_filename: str = "",
    media_kind: str = "none",
    song_or_memory_title: str = "",
) -> FamilyMoment:
    """Persist story, mood, or audio/video clip sent over Telegram/WhatsApp into CareCircle FamilyMoment."""
    saved_path = ""
    saved_name = ""
    if media_bytes and media_filename:
        safe_name = Path(media_filename).name
        target = settings.upload_path() / f"bot_moment_{uuid4().hex[:8]}_{safe_name}"
        target.write_bytes(media_bytes)
        saved_path = str(target)[:500]
        saved_name = safe_name[:255]

    moment = FamilyMoment(
        care_profile_id=profile.id,
        author_user_id=actor_user_id,
        author_name=(author_name or profile.display_name)[:120],
        prompt_text=f"Shared effortlessly via {channel.title()} Bot",
        mood=mood if mood in {"happy", "grateful", "missing_family", "calm"} else "happy",
        story_text=story_text.strip(),
        song_or_memory_title=(song_or_memory_title or (f"{channel.title()} Clip" if media_kind != "none" else ""))[:160],
        media_kind=media_kind if saved_path else "none",
        media_filename=saved_name,
        media_path=saved_path,
        reunion_schedule="",
        reactions_json=[],
    )
    db.add(moment)
    await db.flush()
    await record_audit_log(
        db,
        actor_user_id=actor_user_id,
        care_profile_id=profile.id,
        action=f"{channel}_family_moment_captured",
        resource_type="family_moment",
        resource_id=moment.id,
        details={"mood": moment.mood, "media_kind": moment.media_kind},
    )

    # Notify connected family members on Telegram
    memberships = list(
        (
            await db.scalars(
                select(CareCircleMembership).where(
                    CareCircleMembership.care_profile_id == profile.id,
                    CareCircleMembership.status == "active",
                )
            )
        ).all()
    )
    targets = {m.caregiver_user_id for m in memberships} - {actor_user_id}
    if targets:
        links = list(
            (
                await db.scalars(
                    select(ChannelLink).where(
                        ChannelLink.user_id.in_(targets),
                        ChannelLink.channel == "telegram",
                    )
                )
            ).all()
        )
        preview = (moment.story_text[:120] or moment.song_or_memory_title or "Sent a 1-min clip!")
        for lk in links:
            cid = lk.sender_handle.replace("tg:", "").strip()
            if cid.isdigit():
                await send_telegram_message(
                    cid,
                    f"💛 {moment.author_name} ({moment.mood}) shared via {channel.title()}:\n\"{preview}\"\n\nOpen CareCircle to view & reply: {settings.frontend_public_url}/?tab=family",
                    settings,
                )
    return moment


async def _handle_telegram_callback(
    *,
    cb: dict[str, Any],
    effective_token: str,
    care_profile_id: str | None,
    db: AsyncSession,
    settings: Settings,
) -> dict[str, object]:
    """Handle 1-tap Telegram inline button clicks for elderly users & caretakers."""
    cb_id = str(cb.get("id") or "")
    data = str(cb.get("data") or "").strip()
    msg = cb.get("message") or {}
    chat_id = (msg.get("chat") or {}).get("id") or (cb.get("from") or {}).get("id")
    cb_from = cb.get("from") or {}
    sender = f"tg:{chat_id}"
    tg_username = str(cb_from.get("username") or "").strip().lstrip("@").lower() or None
    tg_full_name = " ".join(
        p for p in [str(cb_from.get("first_name") or "").strip(), str(cb_from.get("last_name") or "").strip()] if p
    ).strip()

    await answer_telegram_callback(cb_id, "Done! CareRakho updated ✓", settings, override_token=effective_token)
    if chat_id is None:
        return {"ok": True, "ignored": True}

    profile, owner_id, _ = await _resolve_channel_user_and_profile(
        db, "telegram", sender, care_profile_id, external_username=tg_username, display_hint=tg_full_name or None
    )
    app_url = settings.frontend_public_url.rstrip("/")

    if data in {"setup:details", "setup:caretaker", "setup:rx"}:
        step_target = {
            "setup:details": "await_details",
            "setup:caretaker": "await_caretaker",
            "setup:rx": "await_rx",
        }[data]
        await set_bot_step(db, sender, step_target)
        await db.commit()
        prompts_map = {
            "setup:details": format_bilingual(
                "कृपया अपना नाम, उम्र और फ़ोन नंबर लिखकर भेजें।\nउदाहरण: रमेश शर्मा, 68, +919876543210",
                "Please reply with your Full Name, Age & Phone.\nExample: Ramesh Sharma, 68, +919876543210",
            ),
            "setup:caretaker": format_bilingual(
                "कृपया केयरटेकर / परिवार सदस्य का नाम, रिश्ता और WhatsApp/फ़ोन नंबर या @Telegram या Email भेजें।\nउदाहरण: Priya, Daughter, +919876543210",
                "Send Caretaker Name, Relationship & WhatsApp/Phone, @Telegram, or Email.\nExample: Priya, Daughter, +919876543210",
            ),
            "setup:rx": format_bilingual(
                "📸 अपनी डॉक्टर की पर्ची (Prescription) की फ़ोटो या PDF भेजें!\nया सीधे दवाई लिखें, जैसे: Dolo 650 1-0-1 After food 5 days",
                "Send a photo/PDF of your prescription, OR type a medicine directly (e.g. 'Dolo 650 1-0-1 After food 5 days').",
            ),
        }
        setup_state = await get_bot_setup_state(db, profile)
        await _send_telegram_reply(
            chat_id,
            prompts_map[data],
            settings,
            override_token=effective_token,
            reply_markup=keyboard_for_setup(setup_state),
        )
        return {"ok": True, "callback": data, "reply": prompts_map[data]}

    if data.startswith("rx_activate:"):
        rx_id = data.split(":", 1)[1]
        regs = list(
            (await db.scalars(select(MedicationRegimen).where(MedicationRegimen.prescription_id == rx_id))).all()
        )
        rx_obj = await db.get(Prescription, rx_id)
        if rx_obj is not None:
            rx_obj.verification_status = "verified"
            rx_obj.verified_by_user_id = owner_id
            rx_obj.verified_at = datetime.now(UTC)
        today = date.today()
        names: list[str] = []
        for reg in regs:
            reg.confidence_status = "high"
            reg.uncertain_fields_json = []
            reg.is_active = True
            names.append(reg.brand_name)
            for s in (reg.schedule_slots_json or ["morning"]):
                if s == "sos":
                    continue
                db.add(
                    DoseEvent(
                        regimen_id=reg.id,
                        care_profile_id=reg.care_profile_id,
                        scheduled_date=today,
                        slot_label=s,
                        scheduled_time_label={"morning": "08:00 AM", "afternoon": "01:30 PM", "night": "09:00 PM"}.get(s, "09:00 AM"),
                        status="scheduled",
                        confirmation_source="system_schedule",
                    )
                )
        await db.commit()
        setup_state = await get_bot_setup_state(db, profile)
        msg_done = format_bilingual(
            f"✅ {', '.join(names)} अब आपके रोज़ के शेड्यूल में चालू हो गई हैं!",
            f"Activated {', '.join(names)}! Daily reminders & Bot menu updated.",
        )
        await _send_telegram_reply(
            chat_id, msg_done, settings, override_token=effective_token, reply_markup=keyboard_for_setup(setup_state)
        )
        return {"ok": True, "callback": data, "reply": msg_done}

    if data == "cmd:daily_connect":
        dc_text, dc_kb = build_daily_connect_telegram_payload(profile, app_url)
        await _send_telegram_reply(
            chat_id, dc_text, settings, override_token=effective_token, reply_markup=dc_kb
        )
        return {"ok": True, "callback": data, "reply": dc_text}

    if data.startswith("quiz:"):
        parts = data.split(":")
        puzzle_id = parts[2] if len(parts) > 2 else "p1"
        choice = int(parts[3]) if len(parts) > 3 and parts[3].isdigit() else 0
        actor_u = await db.get(User, owner_id) or User(id=owner_id, slug="member", display_name=profile.display_name)
        ok, awarded, total_pts, correct_ans = await score_telegram_quiz_answer(
            db, profile=profile, actor=actor_u, puzzle_id=puzzle_id, selected_idx=choice
        )
        q_msg = format_bilingual(
            (f"🎉 बिल्कुल सही जवाब! +{awarded} अंक (कुल: {total_pts} अंक)!" if ok else f"😊 अच्छा प्रयास! सही उत्तर था: {correct_ans} (आपके कुल अंक: {total_pts})।"),
            (f"Correct answer! +{awarded} Brain Points (Total: {total_pts} pts)." if ok else f"Good try! Correct answer: {correct_ans} (Total score: {total_pts} pts)."),
        )
        setup_state = await get_bot_setup_state(db, profile)
        await _send_telegram_reply(
            chat_id, q_msg, settings, override_token=effective_token, reply_markup=keyboard_for_setup(setup_state)
        )
        return {"ok": True, "callback": data, "reply": q_msg}

    if data in {"dose:confirm", "dose:miss"}:
        transcript = "Haan, dawai le li" if data == "dose:confirm" else "Skipped dose"
        res = await execute_voice_turn(
            db=db, settings=settings, care_profile_id=profile.id, actor_user_id=owner_id, transcript=transcript
        )
        reply_msg = format_bilingual(str(res.get("reply_hi") or ""), str(res.get("reply_en") or ""))
        if data == "dose:confirm":
            reply_msg += "\n\n💛 अपनों के लिए 1-मिनट वीडियो, गाना या आज की बात साझा करें / Share a short moment with family:"
        await db.commit()
        await _send_telegram_reply(
            chat_id, reply_msg, settings, override_token=effective_token, reply_markup=_family_moment_keyboard(app_url)
        )
        return {"ok": True, "callback": data, "reply": reply_msg}

    if data == "cmd:meds":
        res = await execute_voice_turn(
            db=db, settings=settings, care_profile_id=profile.id, actor_user_id=owner_id, transcript="Aaj kaunsi dawai leni hai?"
        )
        reply_msg = format_bilingual(str(res.get("reply_hi") or ""), str(res.get("reply_en") or ""))
        await _send_telegram_reply(
            chat_id, reply_msg, settings, override_token=effective_token, reply_markup=dose_inline_keyboard(app_url)
        )
        return {"ok": True, "callback": data, "reply": reply_msg}

    if data == "cmd:moment_prompt":
        row = await db.get(AppSetting, f"bot_moment_mode:{sender}")
        if row is None:
            db.add(AppSetting(key=f"bot_moment_mode:{sender}", value="happy", updated_at=datetime.now(UTC)))
        else:
            row.value = "happy"
            row.updated_at = datetime.now(UTC)
        await db.commit()
        prompt_msg = (
            f"💛 Namaste {profile.display_name} ji! Aaj ka din kaisa raha?\n\n"
            "Neeche apna mood chunein, ya seedha yahan apni aawaz, ek chhota gaana, 1-minute video, ya bacchon ke liye 2-line kahani bhej dein — "
            "sab apne-aap CareCircle website par save ho jayega!"
        )
        await _send_telegram_reply(
            chat_id, prompt_msg, settings, override_token=effective_token, reply_markup=_family_moment_keyboard(app_url)
        )
        return {"ok": True, "callback": data, "reply": prompt_msg}

    if data.startswith("mood:"):
        mood_val = data.split(":", 1)[1]
        row = await db.get(AppSetting, f"bot_moment_mode:{sender}")
        if row is None:
            db.add(AppSetting(key=f"bot_moment_mode:{sender}", value=mood_val, updated_at=datetime.now(UTC)))
        else:
            row.value = mood_val
            row.updated_at = datetime.now(UTC)
        await _capture_channel_family_moment(
            db=db,
            settings=settings,
            profile=profile,
            actor_user_id=owner_id,
            author_name=profile.display_name,
            channel="telegram",
            story_text=f"{profile.display_name} tapped mood check-in: {mood_val.replace('_', ' ').title()}",
            mood=mood_val,
        )
        await db.commit()
        mood_msg = (
            f"✅ Aapka '{mood_val.replace('_', ' ')}' check-in CareCircle par save ho gaya!\n\n"
            "Ab aap chaahein toh turant ek 1-minute video, voice note, gaana, ya chhoti kahani yahan bhej dein — woh bhi isi moment mein jud jayegi."
        )
        await _send_telegram_reply(
            chat_id, mood_msg, settings, override_token=effective_token, reply_markup=_family_moment_keyboard(app_url)
        )
        return {"ok": True, "callback": data, "reply": mood_msg}

    if data == "cmd:reunion":
        pin = _maybe_generate_channel_pin(db, owner_id, "telegram", sender, "LOGIN")
        magic_url = f"{app_url}/?channel=telegram&handle={sender}&pin={pin}&tab=family" if pin else f"{app_url}/?tab=family"
        reunion_msg = (
            "📞 Sunday Family Reunion Reminder!\n"
            "Aapke parivar ko pyaara reminder bhejne ya apni Family Story dekhne ke liye neeche button dabayein:"
        )
        await db.commit()
        await _send_telegram_reply(
            chat_id, reunion_msg, settings, override_token=effective_token, reply_markup=_family_moment_keyboard(app_url, magic_url)
        )
        return {"ok": True, "callback": data, "reply": reunion_msg}

    if data.startswith(("cg_confirm:", "cg_miss:")):
        action_word = "confirm" if data.startswith("cg_confirm:") else "miss"
        target_pid = data.split(":", 1)[1]
        today = date.today()
        pending = list(
            (
                await db.scalars(
                    select(DoseEvent).where(
                        DoseEvent.care_profile_id == target_pid,
                        DoseEvent.scheduled_date == today,
                        DoseEvent.status.in_(["scheduled", "unconfirmed_intake"]),
                    )
                )
            ).all()
        )
        for d in pending:
            d.status = "confirmed_intake" if action_word == "confirm" else "reported_missed"
            d.confirmation_source = "caretaker_telegram_call_clarified"
            d.logged_at = datetime.now(UTC)
        open_alerts = list(
            (
                await db.scalars(
                    select(SafetyAlert).where(
                        SafetyAlert.care_profile_id == target_pid,
                        SafetyAlert.is_acknowledged.is_(False),
                        SafetyAlert.alert_type == "missed_dose",
                    )
                )
            ).all()
        )
        for al in open_alerts:
            al.is_acknowledged = True
            al.acknowledged_by_user_id = owner_id
        await record_audit_log(
            db,
            actor_user_id=owner_id,
            care_profile_id=target_pid,
            action="caretaker_call_clarified",
            resource_type="care_profile",
            resource_id=target_pid,
            details={"doses_updated": len(pending), "resolution": action_word},
        )
        await db.commit()
        cg_done = f"✅ Dhanyawad! Caretaker confirmation save ho gaya ({len(pending)} dose updated & alert resolved)."
        await _send_telegram_reply(chat_id, cg_done, settings, override_token=effective_token)
        return {"ok": True, "callback": data, "reply": cg_done}

    return {"ok": True, "ignored": True}


@router.post("/channels/telegram/webhook")
@router.post("/channels/telegram/webhook/{bot_token}")
async def telegram_webhook(
    request: Request,
    bot_token: str | None = None,
    token: str | None = Query(default=None),
    care_profile_id: str | None = Query(default=None),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    """Receive real Telegram Bot updates (callbacks, videos, voice, Rx photos, text) and reply cleanly."""
    explicit_token = (bot_token or token or "").strip()
    effective_token = get_effective_telegram_token(settings, explicit_token)
    verify_telegram_webhook_authenticity(request, settings, explicit_token, effective_token)
    try:
        update = await request.json()
    except Exception:
        return {"ok": True, "ignored": True}

    update_id = update.get("update_id")
    if update_id is not None:
        fresh = await claim_webhook_event(db, provider="telegram", event_id=str(update_id))
        if not fresh:
            return {"ok": True, "duplicate_ignored": True}
    if update.get("callback_query"):
        try:
            if explicit_token:
                await persist_telegram_token(db, explicit_token)
                effective_token = get_effective_telegram_token(settings, explicit_token)
            return await _handle_telegram_callback(
                cb=update["callback_query"],
                effective_token=effective_token,
                care_profile_id=care_profile_id,
                db=db,
                settings=settings,
            )
        except Exception as exc:
            logger.exception("Telegram callback error: %s", exc)
            try:
                await db.rollback()
            except Exception:
                pass
            return {"ok": True, "recovered_error": str(exc)}

    msg = update.get("message") or update.get("edited_message") or {}
    chat_id = (msg.get("chat") or {}).get("id")
    if chat_id is None:
        return {"ok": True, "ignored": True}

    effective_token = get_effective_telegram_token(settings, explicit_token)
    try:
        if explicit_token:
            await persist_telegram_token(db, explicit_token)
            effective_token = get_effective_telegram_token(settings, explicit_token)

        result = await _handle_telegram_message(
            chat_id=chat_id,
            msg=msg,
            care_profile_id=care_profile_id,
            effective_token=effective_token,
            db=db,
            settings=settings,
        )
        if effective_token:
            await ensure_telegram_bot_metadata(settings, override_token=effective_token, db=db)
            await db.commit()
        return result
    except Exception as exc:
        logger.exception("Telegram webhook error for chat %s: %s", chat_id, exc)
        try:
            await db.rollback()
        except Exception:
            pass
        await _send_telegram_reply(
            chat_id,
            "Namaste! 🙏 Abhi server par chhota technical error aaya hai. Kripya ek second baad dobara '/start' ya apna sawal bhejein.",
            settings,
            override_token=effective_token,
            reply_markup=None,
        )
        return {"ok": True, "recovered_error": str(exc)}


async def _handle_telegram_message(
    *,
    chat_id: int | str,
    msg: dict[str, Any],
    care_profile_id: str | None,
    effective_token: str,
    db: AsyncSession,
    settings: Settings,
) -> dict[str, object]:

    sender = f"tg:{chat_id}"
    msg_from = msg.get("from") or {}
    tg_username = str(msg_from.get("username") or "").strip().lstrip("@").lower() or None
    tg_full_name = " ".join(
        part
        for part in [
            str(msg_from.get("first_name") or "").strip(),
            str(msg_from.get("last_name") or "").strip(),
        ]
        if part
    ).strip()

    text = str(msg.get("text") or msg.get("caption") or "").strip()

    # Command 1: /unlink (or "unlink") -> detach this Telegram account from its current CareProfile immediately
    if text.lower().startswith("/unlink") or text.lower().strip() == "unlink":
        await _detach_channel_handle(db, "telegram", sender)
        await db.commit()
        unlink_msg = (
            "✅ Aapka Telegram is CareRakho profile se unlink ho gaya hai.\n\n"
            "• Naya profile shuru karne ke liye /start bhejein.\n"
            "• Apne web email account se jodne ke liye website ke 'Bot & Call' tab se 'Link Telegram' dabayein ya '/link 123456' bhejein."
        )
        await _send_telegram_reply(chat_id, unlink_msg, settings, override_token=effective_token)
        return {"ok": True, "status": "unlinked", "reply": unlink_msg}

    # Support deep-link "/start link_123456" just like "/link 123456"
    start_link_match = re.match(r"^/start(?:@\S+)?\s+link[_-](\d{6})$", text, re.IGNORECASE)
    extracted_link_code: str | None = None
    if start_link_match:
        extracted_link_code = start_link_match.group(1)
    elif text.lower().startswith("/link") or re.match(r"^link\s+\d{6}$", text.lower()):
        parts = text.split()
        extracted_link_code = parts[1].strip() if len(parts) > 1 else ""

    # Command 2: /link <code> or /start link_<code>
    if extracted_link_code is not None:
        if not extracted_link_code:
            help_link = (
                "Kripya CareRakho website par Sign In karke 'Bot & Call -> Link Telegram' button dabayein, "
                "ya 6-digit code lekar bhejein: /link 123456"
            )
            await _send_telegram_reply(chat_id, help_link, settings, override_token=effective_token)
            return {"ok": True, "reply": help_link}

        now = datetime.now(UTC)
        candidates = list(
            (
                await db.scalars(
                    select(ChannelLoginCode)
                    .where(
                        ChannelLoginCode.channel == "link_telegram",
                        ChannelLoginCode.used_at.is_(None),
                    )
                    .order_by(ChannelLoginCode.created_at.desc())
                )
            ).all()
        )
        matched_link_code: ChannelLoginCode | None = None
        for c in candidates:
            exp = c.expires_at if c.expires_at.tzinfo else c.expires_at.replace(tzinfo=UTC)
            if exp < now:
                continue
            if hmac.compare_digest(_hash_password(extracted_link_code, c.salt), c.code_hash):
                matched_link_code = c
                break

        if matched_link_code is None:
            bad_link_msg = "❌ Yeh Link Code galat hai ya expire ho gaya hai. Website se naya code generate karein."
            await _send_telegram_reply(chat_id, bad_link_msg, settings, override_token=effective_token)
            return {"ok": False, "reply": bad_link_msg}

        target_profile = await db.get(CareProfile, matched_link_code.sender_handle)
        if target_profile is None:
            return {"ok": False, "reply": "Target profile not found."}

        matched_link_code.used_at = now
        await _detach_channel_handle(db, "telegram", sender)
        db.add(
            ChannelLink(
                user_id=matched_link_code.user_id,
                care_profile_id=target_profile.id,
                channel="telegram",
                sender_handle=sender,
                external_username=tg_username,
                display_label=f"@{tg_username} ({chat_id})" if tg_username else sender,
            )
        )
        await db.commit()
        linked_msg = (
            f"🎉 Badhai ho! Aapka Telegram ab '{target_profile.display_name}' ke CareRakho profile se jud gaya hai.\n\n"
            "Ab aap yahan prescription photo bhej sakte hain, dawai poochh sakte hain, ya 'LOGIN' likhkar web PIN paa sakte hain."
        )
        await _send_telegram_reply(chat_id, linked_msg, settings, override_token=effective_token)
        return {"ok": True, "status": "linked", "care_profile_id": target_profile.id, "reply": linked_msg}

    profile, owner_id, is_new = await _resolve_channel_user_and_profile(
        db,
        "telegram",
        sender,
        care_profile_id,
        external_username=tg_username,
        display_hint=tg_full_name or None,
    )

    # Support deep-link "/start join_<profile_slug>" so invited caretakers join via Bot immediately!
    join_match = re.match(r"^/start(?:@\S+)?\s+join_([a-z0-9-]+)$", text, re.IGNORECASE)
    if join_match:
        joiner_user = await db.get(User, owner_id)
        if joiner_user is not None:
            _, join_reply = await handle_caretaker_join_start(
                db,
                profile_slug=join_match.group(1).lower(),
                joiner_user=joiner_user,
                joiner_profile_id=profile.id,
                settings=settings,
            )
            setup_state = await get_bot_setup_state(db, profile)
            await _send_telegram_reply(
                chat_id, join_reply, settings, override_token=effective_token, reply_markup=keyboard_for_setup(setup_state)
            )
            return {"ok": True, "status": "caretaker_joined", "reply": join_reply}

    if msg.get("photo"):
        largest = msg["photo"][-1]
        downloaded = await _download_telegram_file(largest["file_id"], settings, override_token=effective_token)
        if downloaded:
            file_bytes, fname = downloaded
            res = await _ingest_channel_rx_photo(
                db=db,
                settings=settings,
                care_profile_id=profile.id,
                actor_user_id=owner_id,
                file_bytes=file_bytes,
                filename=fname,
                content_type="image/jpeg",
                channel="telegram",
                sender_handle=sender,
            )
            await set_bot_step(db, sender, None)
            await db.commit()
            extracted_names = list(res.get("extracted_medicines") or [])
            setup_state = await get_bot_setup_state(db, profile)
            rx_kb: dict[str, object] = (
                {
                    "inline_keyboard": [
                        [{"text": "✅ हाँ, सभी दवाइयाँ चालू करें (Activate Schedule)", "callback_data": f"rx_activate:{res['prescription_id']}"}],
                    ]
                }
                if extracted_names
                else keyboard_for_setup(setup_state)
            )
            await _send_telegram_reply(
                chat_id,
                format_bilingual(str(res["reply_hi"]), str(res["reply_en"])),
                settings,
                override_token=effective_token,
                reply_markup=rx_kb,
            )
            return {"ok": True, **res}

    # Explicit /name or conversational name update ("Mera naam Harsh hai")
    name_update = _extract_name_update(text)
    if name_update is not None:
        if not name_update:
            ask_name = format_bilingual("कृपया अपना पहला नाम लिखें, जैसे: /name Harsh", "Please send your first name, e.g. /name Harsh")
            await _send_telegram_reply(chat_id, ask_name, settings, override_token=effective_token)
            return {"ok": True, "reply": ask_name}
        owner_user = await db.get(User, owner_id)
        if owner_user is not None:
            owner_user.display_name = name_update[:120]
        profile.display_name = name_update[:120]
        await db.commit()
        setup_state = await get_bot_setup_state(db, profile)
        named_msg = format_bilingual(
            f"बहुत अच्छा {profile.display_name} जी! 🙏 मैंने आपका नाम सेव कर लिया है।",
            f"Saved your name as {profile.display_name} ji! Finish any remaining setup steps below.",
        )
        await _send_telegram_reply(
            chat_id, named_msg, settings, override_token=effective_token, reply_markup=setup_inline_keyboard(setup_state)
        )
        return {"ok": True, "reply": named_msg}

    # Guided Setup Step Buttons
    if text.startswith("📝") or "मेरा विवरण" in text or text.lower() in {"/details", "add details"}:
        await set_bot_step(db, sender, "await_details")
        await db.commit()
        msg_d = format_bilingual(
            "कृपया अपना नाम, उम्र और फ़ोन नंबर लिखें।\nउदाहरण: रमेश शर्मा, 68, +919876543210",
            "Please send your Full Name, Age & Phone.\nExample: Ramesh Sharma, 68, +919876543210",
        )
        await _send_telegram_reply(chat_id, msg_d, settings, override_token=effective_token)
        return {"ok": True, "reply": msg_d}

    if text.startswith("👨‍👩‍👧 2.") or "केयरटेकर जोड़ें" in text or text.lower().startswith("/caretaker"):
        await set_bot_step(db, sender, "await_caretaker")
        await db.commit()
        msg_c = format_bilingual(
            "केयरटेकर / परिवार सदस्य का नाम, रिश्ता और WhatsApp/फ़ोन नंबर या @Telegram या Email भेजें।\nउदाहरण: Priya, Daughter, +919876543210",
            "Send Caretaker Name, Relationship & WhatsApp/Phone, @Telegram, or Email.\nExample: Priya, Daughter, +919876543210",
        )
        await _send_telegram_reply(chat_id, msg_c, settings, override_token=effective_token)
        return {"ok": True, "reply": msg_c}

    if text.startswith("💊 3.") or "दवाई / पर्चा जोड़ें" in text or "और दवाई / केयरटेकर" in text or text.lower() == "/addmed":
        await set_bot_step(db, sender, "await_rx")
        await db.commit()
        msg_r = format_bilingual(
            "📸 डॉक्टर की पर्ची की फ़ोटो या PDF भेजें!\nया सीधे चैट में दवाई लिखें (जैसे: Dolo 650 1-0-1 After food 5 days)।\nअधिक केयरटेकर जोड़ने के लिए /caretaker लिखें।",
            "Send your prescription photo/PDF OR type medicine shorthand (e.g. 'Dolo 650 1-0-1 After food 5 days'). Send /caretaker to add another caretaker.",
        )
        await _send_telegram_reply(chat_id, msg_r, settings, override_token=effective_token)
        return {"ok": True, "reply": msg_r}

    if text.startswith("📊") or "सेटअप स्थिति" in text or text.lower().startswith("/setup"):
        setup_state = await get_bot_setup_state(db, profile)
        status_msg = render_setup_status_message(profile, setup_state)
        await _send_telegram_reply(
            chat_id, status_msg, settings, override_token=effective_token, reply_markup=setup_inline_keyboard(setup_state)
        )
        return {"ok": True, "setup": setup_state, "reply": status_msg}

    # Handle active multi-step setup replies before other intents
    active_step = await get_bot_step(db, sender)
    if active_step and text and not text.startswith("/") and "LOGIN" not in text.upper() and "लॉगिन" not in text:
        if active_step == "await_details":
            ok_d, reply_d = await apply_bot_details_step(
                db, profile=profile, owner=await db.get(User, owner_id), raw_text=text
            )
            if ok_d:
                await set_bot_step(db, sender, None)
                await db.commit()
                setup_state = await get_bot_setup_state(db, profile)
                full_d = render_setup_status_message(profile, setup_state)
                await _send_telegram_reply(
                    chat_id, full_d, settings, override_token=effective_token, reply_markup=setup_inline_keyboard(setup_state)
                )
                return {"ok": True, "status": "details_saved", "reply": full_d}
            await _send_telegram_reply(chat_id, reply_d, settings, override_token=effective_token)
            return {"ok": True, "reply": reply_d}

        if active_step == "await_caretaker":
            ok_c, reply_c, inline_c = await apply_bot_caretaker_step(
                db, profile=profile, owner_id=owner_id, raw_text=text, settings=settings
            )
            if ok_c:
                await set_bot_step(db, sender, None)
                await db.commit()
            setup_state = await get_bot_setup_state(db, profile)
            await _send_telegram_reply(
                chat_id,
                reply_c,
                settings,
                override_token=effective_token,
                reply_markup=inline_c or keyboard_for_setup(setup_state),
            )
            if ok_c:
                await _send_telegram_reply(
                    chat_id,
                    render_setup_status_message(profile, setup_state),
                    settings,
                    override_token=effective_token,
                    reply_markup=keyboard_for_setup(setup_state),
                )
            return {"ok": True, "status": "caretaker_saved" if ok_c else "retry", "reply": reply_c}

        if active_step == "await_rx":
            ok_r, reply_r = await apply_bot_quick_medicine_step(
                db, profile=profile, actor_user_id=owner_id, raw_text=text
            )
            if ok_r:
                await set_bot_step(db, sender, None)
                await db.commit()
            setup_state = await get_bot_setup_state(db, profile)
            await _send_telegram_reply(
                chat_id, reply_r, settings, override_token=effective_token, reply_markup=keyboard_for_setup(setup_state)
            )
            return {"ok": True, "status": "rx_added" if ok_r else "blocked", "reply": reply_r}

    # Normalize keyboard / slash shortcuts BEFORE setup gate
    if text.lower().startswith("/login") or re.match(r"^/start(?:@\S+)?\s+login$", text, re.IGNORECASE) or "लॉगिन" in text:
        text = "LOGIN"
    elif text.lower().startswith("/meds") or "आज कौन सी दवाई" in text or "aaj kaunsi dawai" in text.lower():
        text = "Aaj kaunsi dawai leni hai?"
    elif text.startswith("✅") or "दवाई ले ली" in text:
        text = "Haan, dawai le li"
    elif "खाना खा लूँ" in text:
        text = "Abhi khana khalu?"

    # Allow /start, /login, LOGIN, /help, and story media seamlessly; gate daily clinical/game actions if setup incomplete
    setup_state = await get_bot_setup_state(db, profile)
    active_kb = keyboard_for_setup(setup_state)

    if text.startswith("👨‍👩‍👧 केयरटेकर"):
        saved_cgs = await load_saved_caretakers(db, profile.id)
        cg_lines = "\n".join(
            f"• {c.get('name')} ({c.get('relationship')}) — {c.get('phone_number') or c.get('email') or '@' + c.get('telegram_username', '')}"
            for c in saved_cgs
        ) or "कोई नहीं"
        cg_msg = format_bilingual(
            f"जुड़े हुए केयरटेकर:\n{cg_lines}\n\nनया केयरटेकर जोड़ने के लिए /caretaker लिखें या परिवार को रविवार रीयूनियन रिमाइंडर भेजें:",
            f"Connected Caretakers:\n{cg_lines}\n\nType /caretaker to add more, or send a Reunion Nudge:",
        )
        await _send_telegram_reply(
            chat_id, cg_msg, settings, override_token=effective_token, reply_markup=_family_moment_keyboard(settings.frontend_public_url)
        )
        return {"ok": True, "reply": cg_msg}

    is_game_cmd = text.lower().startswith("/game") or "ब्रेन गेम" in text or "brain game" in text.lower()
    is_story_cmd = text.lower().startswith("/story") or "आज की बात" in text or "aaj ki baat" in text.lower() or "family story" in text.lower()
    is_daily_gated_cmd = (
        is_game_cmd
        or is_story_cmd
        or text in {"Aaj kaunsi dawai leni hai?", "Haan, dawai le li", "Abhi khana khalu?"}
        or "केयर कॉल" in text
        or "care call" in text.lower()
    )
    if is_daily_gated_cmd and not setup_state["setup_complete"]:
        gate_msg = render_setup_status_message(profile, setup_state)
        await _send_telegram_reply(
            chat_id, gate_msg, settings, override_token=effective_token, reply_markup=setup_inline_keyboard(setup_state)
        )
        await _send_telegram_reply(
            chat_id,
            format_bilingual("नीचे दिए सेटअप बटन चुनें:", "Use the onboarding buttons below first:"),
            settings,
            override_token=effective_token,
            reply_markup=active_kb,
        )
        return {"ok": True, "status": "setup_required", "setup": setup_state, "reply": gate_msg}

    if is_game_cmd:
        dc_text, dc_kb = build_daily_connect_telegram_payload(profile, settings.frontend_public_url)
        await _send_telegram_reply(
            chat_id, dc_text, settings, override_token=effective_token, reply_markup=dc_kb
        )
        return {"ok": True, "status": "daily_connect_game", "reply": dc_text}

    # Interactive Family Moment / Story trigger from reply keyboard or command
    if text.lower().startswith("/story") or "aaj ki baat" in text.lower() or "family story" in text.lower():
        row = await db.get(AppSetting, f"bot_moment_mode:{sender}")
        if row is None:
            db.add(AppSetting(key=f"bot_moment_mode:{sender}", value="happy", updated_at=datetime.now(UTC)))
        else:
            row.value = "happy"
            row.updated_at = datetime.now(UTC)
        await db.commit()
        pin = _maybe_generate_channel_pin(db, owner_id, "telegram", sender, "LOGIN")
        await db.commit()
        magic_url = f"{settings.frontend_public_url.rstrip('/')}/?channel=telegram&handle={sender}&pin={pin}&tab=family" if pin else f"{settings.frontend_public_url.rstrip('/')}/?tab=family"
        story_prompt = (
            f"💛 Namaste {profile.display_name} ji! Chaliye aaj parivar ke liye ek pyaara moment banayein:\n\n"
            "• Neeche button dabayein (Khush / Shukraguzar / Yaad)\n"
            "• Ya seedha yahan 1-minute video, gaana, voice note, ya bacchon ke liye chhoti kahani bhejein!\n\n"
            "Sab kuch sidha CareCircle website par parivar ke liye save ho jayega."
        )
        await _send_telegram_reply(
            chat_id,
            story_prompt,
            settings,
            override_token=effective_token,
            reply_markup=_family_moment_keyboard(settings.frontend_public_url, magic_url),
        )
        return {"ok": True, "status": "moment_prompt", "reply": story_prompt}

    if "care call" in text.lower():
        call_reply = (
            f"📞 Namaste {profile.display_name} ji! CareRakho par aapki helpline aur dawai reminders ready hain.\n"
            f"Emergency: 112 • Ambulance: 108 • Family SOS: {profile.emergency_contact}"
        )
        await _send_telegram_reply(
            chat_id,
            call_reply,
            settings,
            override_token=effective_token,
            reply_markup=dose_inline_keyboard(settings.frontend_public_url),
        )
        return {"ok": True, "reply": call_reply}

    # Capture Video / Round 1-min Video Note / Audio Song sent on Telegram straight into FamilyMoment!
    media_obj = msg.get("video_note") or msg.get("video") or msg.get("audio")
    if media_obj:
        media_kind = "video" if (msg.get("video_note") or msg.get("video")) else "audio"
        downloaded = await _download_telegram_file(media_obj["file_id"], settings, override_token=effective_token)
        media_bytes, media_name = downloaded if downloaded else (b"", "")
        mood_row = await db.get(AppSetting, f"bot_moment_mode:{sender}")
        mood_val = _categorize_mood(text, fallback=mood_row.value if mood_row and mood_row.value else "happy")
        await _capture_channel_family_moment(
            db=db,
            settings=settings,
            profile=profile,
            actor_user_id=owner_id,
            author_name=profile.display_name,
            channel="telegram",
            story_text=text or f"{profile.display_name} shared a 1-minute {media_kind} moment on Telegram!",
            mood=mood_val,
            media_bytes=media_bytes,
            media_filename=media_name or (f"telegram_{media_kind}.mp4" if media_kind == "video" else "telegram_song.mp3"),
            media_kind=media_kind,
            song_or_memory_title=str(media_obj.get("title") or text[:60] or f"Telegram {media_kind.title()} Moment"),
        )
        if mood_row is not None:
            await db.delete(mood_row)
        await db.commit()
        pin = _maybe_generate_channel_pin(db, owner_id, "telegram", sender, "LOGIN")
        await db.commit()
        magic_url = f"{settings.frontend_public_url.rstrip('/')}/?channel=telegram&handle={sender}&pin={pin}&tab=family" if pin else f"{settings.frontend_public_url.rstrip('/')}/?tab=family"
        saved_reply = (
            f"🎉 Bahut pyaara! Aapka {media_kind} moment ('{mood_val.replace('_', ' ')}') CareCircle website par save ho gaya hai aur family ko update kar diya hai!"
        )
        await _send_telegram_reply(
            chat_id,
            saved_reply,
            settings,
            override_token=effective_token,
            reply_markup=_family_moment_keyboard(settings.frontend_public_url, magic_url),
        )
        return {"ok": True, "status": "moment_saved", "media_kind": media_kind, "reply": saved_reply}

    # Text/Voice story capture when bot_moment_mode is active or message mentions family/story/mood
    mood_row = await db.get(AppSetting, f"bot_moment_mode:{sender}")
    if text and not text.startswith("/") and (mood_row is not None or _looks_like_family_story(text)) and "dawai" not in text.lower() and "login" not in text.lower():
        mood_val = _categorize_mood(text, fallback=mood_row.value if mood_row and mood_row.value else "happy")
        await _capture_channel_family_moment(
            db=db,
            settings=settings,
            profile=profile,
            actor_user_id=owner_id,
            author_name=profile.display_name,
            channel="telegram",
            story_text=text,
            mood=mood_val,
        )
        if mood_row is not None:
            await db.delete(mood_row)
        await db.commit()
        pin = _maybe_generate_channel_pin(db, owner_id, "telegram", sender, "LOGIN")
        await db.commit()
        magic_url = f"{settings.frontend_public_url.rstrip('/')}/?channel=telegram&handle={sender}&pin={pin}&tab=family" if pin else f"{settings.frontend_public_url.rstrip('/')}/?tab=family"
        story_saved = (
            f"💛 Bahut accha! Aapki baat/kahani ('{mood_val.replace('_', ' ')}') CareCircle website par save ho gayi hai. Family ab ise padh aur reply kar sakti hai!"
        )
        await _send_telegram_reply(
            chat_id,
            story_saved,
            settings,
            override_token=effective_token,
            reply_markup=_family_moment_keyboard(settings.frontend_public_url, magic_url),
        )
        return {"ok": True, "status": "moment_saved", "mood": mood_val, "reply": story_saved}

    # /help shortcut command
    if text.lower().startswith("/help"):
        help_msg = (
            f"Namaste {profile.display_name} ji! 🙏 CareRakho Bot Commands:\n\n"
            "• /meds — Aaj ki dawai aur khane ka samay dekhein\n"
            "• /login — Website dashboard ke liye 6-digit PIN paayein\n"
            "• /name <Naam> — Apna ya patient ka naam set karein (jaise /name Ramesh)\n"
            "• /unlink — Telegram ko is profile se alag karein\n"
            "• 📸 Parchi Photo — Camera se prescription photo bhejein"
        )
        await _send_telegram_reply(chat_id, help_msg, settings, override_token=effective_token)
        return {"ok": True, "reply": help_msg}

    # Explicit /start handler for fresh or returning Telegram users (respecting 3-step setup gate!)
    if text.lower().startswith("/start"):
        has_real_name = not _is_placeholder_name(profile.display_name)
        name_greeting_hi = f"नमस्ते {profile.display_name} जी!" if has_real_name else "नमस्ते जी!"
        name_greeting_en = f"Namaste {profile.display_name} ji!" if has_real_name else "Namaste!"
        if not setup_state["setup_complete"]:
            start_msg = (
                format_bilingual(
                    f"{name_greeting_hi} 🙏 CareRakho हेल्थ बॉट में स्वागत है।\n"
                    + ("" if has_real_name else "शुरू करने के लिए अपना नाम लिखें (जैसे: /name Harsh)!\n\n")
                    + "पहले नीचे दिए 3 आसान कदम पूरे करें (विवरण -> केयरटेकर -> दवाई/पर्चा), उसके बाद सभी रोज़ के बटन खुल जाएंगे।",
                    f"{name_greeting_en} Welcome to CareRakho! "
                    + ("" if has_real_name else "First set your name using /name Harsh.\n")
                    + f"Complete the 3-step setup (Details -> Caretaker -> Prescription) below to unlock daily medicines, stories & brain games.\n\nTelegram ID: {chat_id}",
                )
            )
            markup_to_send = setup_inline_keyboard(setup_state)
        else:
            start_msg = format_bilingual(
                f"{name_greeting_hi} 🙏 आपका CareRakho बॉट पूरी तरह तैयार है!\nनीचे दिए बटन दबाकर दवाई पूछें, हाँ दर्ज करें, परिवार के साथ कहानी/वीडियो भेजें या ब्रेन गेम खेलें।",
                f"{name_greeting_en} Your CareRakho Bot is ready! Use the menu buttons below for meds, meals, family stories, and daily brain games.\nTelegram ID: {chat_id}",
            )
            markup_to_send = active_kb

        db.add(
            ChannelEvent(
                care_profile_id=profile.id,
                channel="telegram",
                direction="inbound",
                message_type="text",
                sender_handle=sender,
                inbound_text="/start",
                intent="telegram_start",
                response_text=start_msg,
                escalation_level=0,
                status="delivered",
            )
        )
        await db.commit()
        await _send_telegram_reply(
            chat_id, start_msg, settings, override_token=effective_token, reply_markup=active_kb
        )
        if not setup_state["setup_complete"]:
            await _send_telegram_reply(
                chat_id,
                render_setup_status_message(profile, setup_state),
                settings,
                override_token=effective_token,
                reply_markup=markup_to_send,
            )
        return {"ok": True, "reply": start_msg}

    generated_pin = _maybe_generate_channel_pin(db, owner_id, "telegram", sender, text)
    if generated_pin:
        magic_url = f"{settings.frontend_public_url.rstrip('/')}/?channel=telegram&handle={sender}&pin={generated_pin}"
        name_tip = (
            "\n\nTip: Apna naam set karne ke liye `/name Harsh` bhejein."
            if _is_placeholder_name(profile.display_name)
            else ""
        )
        reply_msg = (
            f"🔑 CareRakho Web Login PIN: {generated_pin}\n"
            f"🆔 Telegram ID: {chat_id} ({sender})\n"
            f"👤 Profile: {profile.display_name}\n\n"
            f"⚡ 1-Tap Auto Login Link (is par click karein):\n{magic_url}\n\n"
            f"Ya CareRakho website par 'Chat PIN ⚡' mein bas yeh 6-digit PIN daalein (15 min valid).{name_tip}"
        )
        db.add(
            ChannelEvent(
                care_profile_id=profile.id,
                channel="telegram",
                direction="inbound",
                message_type="text",
                sender_handle=sender,
                inbound_text=text,
                intent="request_portal_pin",
                response_text=reply_msg,
                escalation_level=0,
                status="delivered",
            )
        )
        await db.commit()
        await _send_telegram_reply(chat_id, reply_msg, settings, override_token=effective_token)
        return {"ok": True, "reply": reply_msg, "generated_pin": generated_pin}

    audio_bytes: bytes | None = None
    audio_name = "voice.ogg"
    if msg.get("voice"):
        downloaded = await _download_telegram_file(msg["voice"]["file_id"], settings, override_token=effective_token)
        if downloaded:
            audio_bytes, audio_name = downloaded

    voice_res = await execute_voice_turn(
        db=db,
        settings=settings,
        care_profile_id=profile.id,
        actor_user_id=owner_id,
        transcript=text,
        audio_bytes=audio_bytes,
        audio_filename=audio_name,
    )
    reply_msg = format_bilingual(str(voice_res.get("reply_hi") or ""), str(voice_res.get("reply_en") or ""))
    if is_new:
        reply_msg = (
            "🙏 CareRakho में स्वागत है! पहले /setup से 3 कदम पूरे करें।\n\n"
            f"{reply_msg}"
        )

    db.add(
        ChannelEvent(
            care_profile_id=profile.id,
            channel="telegram",
            direction="inbound",
            message_type="voice_note" if audio_bytes else "text",
            sender_handle=sender,
            inbound_text=str(voice_res.get("transcript") or text),
            intent=str(voice_res.get("intent") or ""),
            response_text=reply_msg,
            escalation_level=2 if voice_res.get("is_urgent") else 0,
            status="escalated_call" if voice_res.get("is_urgent") else "delivered",
        )
    )
    await db.commit()
    await _send_telegram_reply(
        chat_id, reply_msg, settings, override_token=effective_token, reply_markup=active_kb
    )
    return {"ok": True, "reply": reply_msg}


@router.get("/channels/whatsapp/webhook")
async def whatsapp_verify_webhook(
    hub_mode: str = Query(default="", alias="hub.mode"),
    hub_verify_token: str = Query(default="", alias="hub.verify_token"),
    hub_challenge: str = Query(default="", alias="hub.challenge"),
    settings: Settings = Depends(get_settings),
) -> Response:
    """Meta WhatsApp Cloud API webhook verification challenge."""
    if hub_mode == "subscribe" and hub_verify_token == settings.whatsapp_verify_token:
        return Response(content=hub_challenge, media_type="text/plain")
    raise HTTPException(status_code=403, detail="Invalid WhatsApp verify token.")


@router.post("/channels/whatsapp/webhook", response_model=None)
async def whatsapp_inbound_webhook(
    request: Request,
    care_profile_id: str | None = Query(default=None),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
):
    """Receive WhatsApp messages from either Meta WhatsApp Cloud API (JSON) or Twilio WhatsApp Sandbox (Form)."""
    content_type = request.headers.get("content-type", "").lower()
    raw_body = await request.body()

    # 1. Twilio WhatsApp Sandbox support (x-www-form-urlencoded)
    if "form" in content_type:
        form_data = await request.form()
        twilio_sig = (request.headers.get("x-twilio-signature") or "").strip()
        if settings.twilio_auth_token.strip() or twilio_sig or settings.environment.strip().lower() == "production":
            params = {str(k): str(v) for k, v in form_data.items()}
            if not verify_twilio_signature(
                str(request.url), params, twilio_sig, settings.twilio_auth_token.strip()
            ):
                raise HTTPException(status_code=403, detail="Invalid or missing Twilio webhook signature.")
        msg_sid = str(form_data.get("MessageSid") or "").strip()
        if msg_sid and not await claim_webhook_event(db, provider="twilio_whatsapp", event_id=msg_sid):
            return Response(content='<?xml version="1.0" encoding="UTF-8"?><Response></Response>', media_type="application/xml")
        from_raw = str(form_data.get("From") or "")
        from_num = from_raw.replace("whatsapp:", "").strip() or "whatsapp-user"
        body_text = str(form_data.get("Body") or "").strip()
        if not body_text:
            body_text = "Aaj kaunsi dawai leni hai?"

        profile, owner_id, is_new = await _resolve_channel_user_and_profile(
            db, "whatsapp", from_num, care_profile_id
        )

        generated_pin = _maybe_generate_channel_pin(db, owner_id, "whatsapp", from_num, body_text)
        if generated_pin:
            reply_msg = (
                f"Aapka CareRakho Web Login PIN: 🔑 {generated_pin} (valid for 15 mins).\n\n"
                "CareRakho website (care-rakho.vercel.app) par 'WhatsApp / Telegram PIN Login' chuniye "
                "aur ye code daalkar bina password ke turant dashboard open karein!"
            )
        else:
            voice_res = await execute_voice_turn(
                db=db,
                settings=settings,
                care_profile_id=profile.id,
                actor_user_id=owner_id,
                transcript=body_text,
            )
            reply_msg = f"{voice_res.get('reply_hi', '')}\n\n{voice_res.get('reply_en', '')}".strip()
            if is_new:
                reply_msg = f"Namaste! 🙏 Swagatam CareRakho mein. Aapka WhatsApp account link ho gaya hai.\n\n{reply_msg}"

        db.add(
            ChannelEvent(
                care_profile_id=profile.id,
                channel="whatsapp",
                direction="inbound",
                message_type="text",
                sender_handle=from_num,
                inbound_text=body_text,
                intent="twilio_whatsapp",
                response_text=reply_msg,
                escalation_level=0,
                status="delivered",
            )
        )
        await db.commit()
        twiml_reply = f'<?xml version="1.0" encoding="UTF-8"?><Response><Message>{reply_msg}</Message></Response>'
        return Response(content=twiml_reply, media_type="application/xml")

    # 2. Meta WhatsApp Cloud API (JSON payload)
    meta_sig = (request.headers.get("x-hub-signature-256") or "").strip()
    if settings.whatsapp_app_secret.strip() or meta_sig or settings.environment.strip().lower() == "production":
        if not verify_meta_whatsapp_signature(raw_body, meta_sig, settings.whatsapp_app_secret.strip()):
            raise HTTPException(status_code=403, detail="Invalid or missing Meta WhatsApp webhook signature.")
    payload = await request.json()
    entries = payload.get("entry") or []
    for entry in entries:
        for change in entry.get("changes") or []:
            value = change.get("value") or {}
            for msg in value.get("messages") or []:
                msg_id = str(msg.get("id") or "").strip()
                if msg_id and not await claim_webhook_event(db, provider="meta_whatsapp", event_id=msg_id):
                    continue
                from_num = str(msg.get("from") or "whatsapp-user")
                profile, owner_id, is_new = await _resolve_channel_user_and_profile(
                    db, "whatsapp", from_num, care_profile_id
                )
                msg_type = str(msg.get("type") or "text")
                text = str((msg.get("text") or {}).get("body") or (msg.get(msg_type) or {}).get("caption") or "").strip()
                if msg_type in {"video", "audio"} or (text and _looks_like_family_story(text) and "dawai" not in text.lower() and "login" not in text.lower()):
                    m_kind = "video" if msg_type == "video" else ("audio" if msg_type == "audio" else "none")
                    mood_val = _categorize_mood(text, fallback="happy")
                    await _capture_channel_family_moment(
                        db=db,
                        settings=settings,
                        profile=profile,
                        actor_user_id=owner_id,
                        author_name=profile.display_name,
                        channel="whatsapp",
                        story_text=text or f"{profile.display_name} shared a {m_kind} clip via WhatsApp!",
                        mood=mood_val,
                        song_or_memory_title=f"WhatsApp {m_kind.title()} Moment" if m_kind != "none" else "",
                    )
                    reply_msg = (
                        f"💛 Dhanyawad {profile.display_name} ji! Aapka Family Moment ('{mood_val.replace('_', ' ')}') "
                        f"CareCircle website ({settings.frontend_public_url}/?tab=family) par save ho gaya hai!"
                    )
                    db.add(
                        ChannelEvent(
                            care_profile_id=profile.id,
                            channel="whatsapp",
                            direction="inbound",
                            message_type=msg_type,
                            sender_handle=from_num,
                            inbound_text=text or f"[{msg_type}]",
                            intent="family_moment_captured",
                            response_text=reply_msg,
                            escalation_level=0,
                            status="delivered",
                        )
                    )
                    await db.commit()
                    await _send_whatsapp_reply(from_num, reply_msg, settings)
                    continue

                if not text:
                    text = "Aaj kaunsi dawai leni hai?"

                generated_pin = _maybe_generate_channel_pin(db, owner_id, "whatsapp", from_num, text)
                if generated_pin:
                    reply_msg = (
                        f"Aapka CareRakho Web Login PIN: 🔑 {generated_pin} (valid for 15 mins).\n\n"
                        "CareRakho website (care-rakho.vercel.app) par 'WhatsApp / Telegram PIN Login' chuniye "
                        "aur ye code daalkar bina password ke turant dashboard open karein!"
                    )
                    db.add(
                        ChannelEvent(
                            care_profile_id=profile.id,
                            channel="whatsapp",
                            direction="inbound",
                            message_type="text",
                            sender_handle=from_num,
                            inbound_text=text,
                            intent="request_portal_pin",
                            response_text=reply_msg,
                            escalation_level=0,
                            status="delivered",
                        )
                    )
                    await db.commit()
                    await _send_whatsapp_reply(from_num, reply_msg, settings)
                    continue

                voice_res = await execute_voice_turn(
                    db=db,
                    settings=settings,
                    care_profile_id=profile.id,
                    actor_user_id=owner_id,
                    transcript=text,
                )
                reply_msg = f"{voice_res.get('reply_hi', '')}\n\n{voice_res.get('reply_en', '')}".strip()
                if is_new:
                    reply_msg = (
                        f"Namaste! 🙏 Swagatam CareRakho mein. Aapka WhatsApp account link ho gaya hai.\n\n"
                        f"{reply_msg}"
                    )

                db.add(
                    ChannelEvent(
                        care_profile_id=profile.id,
                        channel="whatsapp",
                        direction="inbound",
                        message_type=str(msg.get("type") or "text"),
                        sender_handle=from_num,
                        inbound_text=text,
                        intent=str(voice_res.get("intent") or ""),
                        response_text=reply_msg,
                        escalation_level=2 if voice_res.get("is_urgent") else 0,
                        status="escalated_call" if voice_res.get("is_urgent") else "delivered",
                    )
                )
                await db.commit()
                await _send_whatsapp_reply(from_num, reply_msg, settings)
    return {"status": "received"}


@router.post("/channels/voice-call/twiml")
async def voice_call_twiml(
    care_profile_id: str | None = Query(default=None),
    db: AsyncSession = Depends(get_db),
) -> Response:
    """Return bilingual TwiML voice prompt for automated reminder phone calls."""
    profile, _ = await _resolve_default_profile(db, care_profile_id)
    twiml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<Response><Say language="hi-IN">Namaste {profile.display_name} ji, CareRakho se dawai reminder call hai. '
        'Kripya apni aaj ki dawai le lein aur WhatsApp ya website par confirm karein.</Say></Response>'
    )
    return Response(content=twiml, media_type="application/xml")


@router.get("/mcp/tools")
async def list_mcp_tools() -> dict[str, object]:
    """Expose CareRakho domain tools in MCP-compatible schema for external bots/agents."""
    return {
        "server": "carerakho-mcp",
        "version": "1.0.0",
        "tools": [
            {
                "name": "ask_care_assistant",
                "description": "Answer patient schedule, food-timing, allergy, or health queries via CareSafe + patient context.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "care_profile_id": {"type": "string"},
                        "query": {"type": "string"},
                    },
                    "required": ["query"],
                },
            },
            {
                "name": "trigger_reminder_escalation",
                "description": "Dispatch WhatsApp/Telegram dose reminder and escalate to automated voice call if unanswered.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "care_profile_id": {"type": "string"},
                        "channel": {"type": "string", "enum": ["whatsapp", "telegram"]},
                        "simulate_unanswered": {"type": "boolean"},
                    },
                },
            },
            {
                "name": "get_caretaker_channel_log",
                "description": "Fetch omnichannel WhatsApp, Telegram, and voice call history for caretaker visibility.",
                "input_schema": {
                    "type": "object",
                    "properties": {"care_profile_id": {"type": "string"}},
                },
            },
        ],
    }


@router.post("/mcp/call")
async def invoke_mcp_tool(
    payload: McpCallRequest,
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    """Execute a CareRakho MCP tool call and track it in ChannelEvent for caretaker visibility."""
    args = payload.arguments or {}
    profile, owner_id = await _resolve_default_profile(db, args.get("care_profile_id"))

    if payload.tool_name == "ask_care_assistant":
        query = str(args.get("query") or "").strip()
        if not query:
            raise HTTPException(status_code=400, detail="Argument 'query' is required.")
        res = await execute_voice_turn(
            db=db,
            settings=settings,
            care_profile_id=profile.id,
            actor_user_id=owner_id,
            transcript=query,
        )
        db.add(
            ChannelEvent(
                care_profile_id=profile.id,
                channel="mcp_agent",
                direction="inbound",
                message_type="text",
                sender_handle="MCP Client",
                inbound_text=query,
                intent=str(res.get("intent") or ""),
                response_text=f"{res.get('reply_hi', '')} | {res.get('reply_en', '')}",
                escalation_level=2 if res.get("is_urgent") else 0,
                status="delivered",
            )
        )
        await db.commit()
        return {"tool": payload.tool_name, "result": res}

    if payload.tool_name == "trigger_reminder_escalation":
        res = await dispatch_reminder_or_escalate(
            ReminderDispatchRequest(
                actor_user_id=owner_id,
                care_profile_id=profile.id,
                channel=str(args.get("channel") or "whatsapp"),
                simulate_unanswered=bool(args.get("simulate_unanswered", False)),
            ),
            db=db,
            settings=settings,
        )
        return {"tool": payload.tool_name, "result": res}

    if payload.tool_name == "get_caretaker_channel_log":
        res = await list_channel_events(profile.id, actor_user_id=owner_id, db=db)
        return {"tool": payload.tool_name, "result": res}

    raise HTTPException(status_code=404, detail=f"Unknown MCP tool: {payload.tool_name}")
