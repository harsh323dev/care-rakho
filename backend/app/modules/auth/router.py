"""Open-source zero-key authentication (PBKDF2-SHA256 + HMAC-SHA256 signed tokens)."""

import base64
import hashlib
import hmac
import json
import re
import secrets
import time
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import record_audit_log
from app.core.config import Settings, get_settings
from app.core.database import get_db
from app.core.mailer import send_password_reset_email
from app.core.security import (
    clear_auth_cookies,
    enforce_rate_limit,
    extract_verified_session,
    set_auth_cookies,
)
from app.core.telegram_client import (
    load_persisted_telegram_config,
    normalize_channel_handle_variants,
    send_telegram_message,
)
from app.db.models import (
    AppSetting,
    CareCircle,
    CareCircleMembership,
    CareProfile,
    ChannelLink,
    ChannelLoginCode,
    PasswordResetToken,
    PatientAllergy,
    User,
    UserCredential,
)
from app.modules.caresafe.rules import normalize_allergy_substance

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


class RegisterRequest(BaseModel):
    """Create a real CareRakho user account and initial patient health profile."""

    display_name: str = Field(..., max_length=120)
    email: str = Field(..., max_length=160)
    password: str = Field(..., max_length=128)
    age: int = Field(default=35, ge=1, le=120)
    preferred_language: str = Field(default="hinglish", max_length=16)
    phone_masked: str = Field(default="", max_length=160)
    conditions: list[str] = []
    allergies: list[str] = []
    emergency_contact: str = Field(default="112", max_length=64)
    set_cookie: bool = False


class LoginRequest(BaseModel):
    """Authenticate an existing CareRakho account."""

    email: str
    password: str
    set_cookie: bool = False


class ForgotPasswordRequest(BaseModel):
    """Request a time-limited password reset code for an email account."""

    email: str


class ResetPasswordRequest(BaseModel):
    """Verify a reset code and replace password with a fresh PBKDF2-SHA256 hash."""

    email: str
    reset_code: str
    new_password: str
    set_cookie: bool = False


class ChannelPinRequest(BaseModel):
    """Request a 6-digit login PIN via WhatsApp or Telegram for instant passwordless login."""

    channel: str = "whatsapp"  # whatsapp | telegram
    sender_handle: str  # Phone number (e.g. +91-9876543210) or Telegram chat ID


class ChannelPinLoginRequest(BaseModel):
    """Verify 6-digit PIN requested over WhatsApp or Telegram and return signed session token."""

    channel: str = "whatsapp"
    sender_handle: str = ""
    pin: str
    set_cookie: bool = False



def _hash_password(password: str, salt: str) -> str:
    derived = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 120_000)
    return derived.hex()


def _sign_token(user_id: str, slug: str, secret: str, ttl_seconds: int = 60 * 60 * 24 * 7) -> str:
    payload = {"sub": user_id, "slug": slug, "exp": int(time.time()) + ttl_seconds}
    encoded_payload = base64.urlsafe_b64encode(json.dumps(payload).encode("utf-8")).decode("ascii")
    sig = hmac.new(secret.encode("utf-8"), encoded_payload.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{encoded_payload}.{sig}"


def verify_token(token: str, secret: str) -> dict[str, object] | None:
    """Verify HMAC-SHA256 signature and expiration of a CareRakho session token."""
    try:
        encoded_payload, sig = token.split(".", 1)
    except ValueError:
        return None
    expected_sig = hmac.new(secret.encode("utf-8"), encoded_payload.encode("ascii"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expected_sig):
        return None
    try:
        payload = json.loads(base64.urlsafe_b64decode(encoded_payload.encode("ascii")).decode("utf-8"))
    except Exception:
        return None
    if int(payload.get("exp", 0)) < int(time.time()):
        return None
    return dict(payload)


def _slugify(value: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-") or "member"
    return f"{base[:32]}-{str(uuid4())[:4]}"


@router.post("/register", status_code=status.HTTP_201_CREATED)
async def register_user(
    payload: RegisterRequest,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    """Register a new real user with their own CareProfile and optional allergies."""
    enforce_rate_limit(
        request,
        settings,
        bucket="auth_register",
        limit=settings.rate_limit_auth_max,
        window_seconds=settings.rate_limit_window_seconds,
    )
    clean_email = payload.email.strip().lower()
    if "@" not in clean_email or len(clean_email) < 5:
        raise HTTPException(status_code=400, detail="Please enter a valid email address.")
    if len(payload.password) < 6:
        raise HTTPException(status_code=400, detail="Password must be at least 6 characters.")
    if not payload.display_name.strip():
        raise HTTPException(status_code=400, detail="Display name is required.")

    existing = await db.scalar(select(UserCredential).where(UserCredential.email == clean_email))
    if existing is not None:
        raise HTTPException(status_code=409, detail="An account with this email already exists.")

    slug = _slugify(payload.display_name)
    clean_name = payload.display_name.strip()[:120]
    user = User(
        slug=slug[:64],
        display_name=clean_name,
        preferred_language=(payload.preferred_language or "hinglish")[:16],
        phone_masked=(payload.phone_masked.strip() or clean_email)[:160],
    )
    db.add(user)
    await db.flush()

    salt = secrets.token_hex(16)
    cred = UserCredential(
        user_id=user.id,
        email=clean_email[:160],
        salt=salt,
        password_hash=_hash_password(payload.password, salt),
    )
    db.add(cred)

    circle = CareCircle(name=f"{user.display_name[:105]}'s CareCircle")
    db.add(circle)
    await db.flush()

    profile = CareProfile(
        slug=f"{slug}-self"[:64],
        owner_user_id=user.id,
        display_name=user.display_name,
        age=max(1, min(120, payload.age)),
        relationship_label="Self",
        conditions_json=[c.strip() for c in payload.conditions if c.strip()],
        emergency_contact=(payload.emergency_contact.strip() or "112")[:64],
    )
    db.add(profile)
    await db.flush()

    for raw_allergy in payload.allergies:
        clean_allergy = raw_allergy.strip()
        if not clean_allergy:
            continue
        db.add(
            PatientAllergy(
                care_profile_id=profile.id,
                substance_name=clean_allergy,
                normalized_salt=normalize_allergy_substance(clean_allergy),
                severity="high",
                provenance="patient_reported",
            )
        )

    await record_audit_log(
        db,
        actor_user_id=user.id,
        care_profile_id=profile.id,
        action="account_registered",
        resource_type="user",
        resource_id=user.id,
        details={"email": clean_email},
    )

    # Activate any pending CareCircle email invites sent before this user registered
    pending_row = await db.get(AppSetting, f"pending_invite:{clean_email}")
    if pending_row is not None and pending_row.value:
        try:
            invites = json.loads(pending_row.value)
        except Exception:
            invites = []
        if isinstance(invites, list):
            for inv in invites:
                if not isinstance(inv, dict):
                    continue
                target_profile_id = str(inv.get("care_profile_id") or "")
                if not target_profile_id:
                    continue
                existing_member = await db.scalar(
                    select(CareCircleMembership).where(
                        CareCircleMembership.care_profile_id == target_profile_id,
                        CareCircleMembership.caregiver_user_id == user.id,
                    )
                )
                if existing_member is None:
                    db.add(
                        CareCircleMembership(
                            circle_id=circle.id,
                            care_profile_id=target_profile_id,
                            caregiver_user_id=user.id,
                            relationship_label=str(inv.get("relationship_label") or "Caregiver"),
                            can_view_adherence=bool(inv.get("can_view_adherence", True)),
                            can_receive_alerts=bool(inv.get("can_receive_alerts", True)),
                            can_verify_rx=bool(inv.get("can_verify_rx", True)),
                            can_view_documents=bool(inv.get("can_view_documents", False)),
                            status="active",
                        )
                    )
        await db.delete(pending_row)

    await db.commit()

    token = _sign_token(user.id, user.slug, settings.app_secret_key)
    csrf_token = secrets.token_urlsafe(24)
    if payload.set_cookie:
        set_auth_cookies(response, token, csrf_token, settings)
    return {
        "token": token,
        "csrf_token": csrf_token,
        "user": {
            "id": user.id,
            "slug": user.slug,
            "display_name": user.display_name,
            "preferred_language": user.preferred_language,
            "email": clean_email,
        },
        "care_profile_id": profile.id,
    }


@router.post("/login")
async def login_user(
    payload: LoginRequest,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    """Verify email/password and return signed CareRakho session token + HttpOnly cookie."""
    clean_email = payload.email.strip().lower()
    enforce_rate_limit(
        request,
        settings,
        bucket="auth_login",
        limit=settings.rate_limit_auth_max,
        window_seconds=settings.rate_limit_window_seconds,
        actor_id=hashlib.sha256(clean_email.encode("utf-8")).hexdigest()[:16] if clean_email else "anon",
    )
    cred = await db.scalar(select(UserCredential).where(UserCredential.email == clean_email))
    # Always run PBKDF2 timing work even on unknown accounts to prevent timing/existence oracle
    dummy_salt = "00000000000000000000000000000000"
    if cred is None:
        _hash_password(payload.password, dummy_salt)
        raise HTTPException(status_code=401, detail="Invalid email or password.")

    computed = _hash_password(payload.password, cred.salt)
    if not hmac.compare_digest(computed, cred.password_hash):
        raise HTTPException(status_code=401, detail="Invalid email or password.")

    user = await db.get(User, cred.user_id)
    if user is None:
        raise HTTPException(status_code=401, detail="Invalid email or password.")

    token = _sign_token(user.id, user.slug, settings.app_secret_key)
    csrf_token = secrets.token_urlsafe(24)
    if payload.set_cookie:
        set_auth_cookies(response, token, csrf_token, settings)
    return {
        "token": token,
        "csrf_token": csrf_token,
        "user": {
            "id": user.id,
            "slug": user.slug,
            "display_name": user.display_name,
            "preferred_language": user.preferred_language,
            "email": clean_email,
        },
    }


@router.post("/cookie-session")
async def issue_cookie_session(
    request: Request,
    response: Response,
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    """Bind a verified Bearer session into an HttpOnly cookie + CSRF double-submit token."""
    auth_header = (request.headers.get("authorization") or "").strip()
    if not auth_header.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="Bearer token required to bind cookie session.")
    raw_token = auth_header.split(" ", 1)[1].strip()
    claims = verify_token(raw_token, settings.app_secret_key)
    if claims is None or not claims.get("sub"):
        raise HTTPException(status_code=401, detail="Invalid or expired session token.")
    csrf_token = secrets.token_urlsafe(24)
    set_auth_cookies(response, raw_token, csrf_token, settings)
    return {"ok": True, "csrf_token": csrf_token}


@router.post("/logout")
async def logout_user(response: Response) -> dict[str, bool]:
    """Clear HttpOnly session and CSRF cookies."""
    clear_auth_cookies(response)
    return {"ok": True}


@router.post("/forgot-password")
async def request_password_reset(
    payload: ForgotPasswordRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    """Generate a 15-minute salted reset code and deliver it via Resend/SMTP (or Telegram fallback)."""
    enforce_rate_limit(
        request,
        settings,
        bucket="auth_forgot_password",
        limit=settings.rate_limit_auth_max,
        window_seconds=settings.rate_limit_window_seconds,
    )
    clean_email = payload.email.strip().lower()
    cred = await db.scalar(select(UserCredential).where(UserCredential.email == clean_email))
    if cred is None:
        return {
            "status": "ok",
            "email_sent": False,
            "delivery_method": "none",
            "message": "If an account exists for that email, a reset code has been sent.",
            "prototype_reset_code": None,
        }

    raw_code = f"{secrets.randbelow(900000) + 100000}"
    salt = secrets.token_hex(16)
    reset_entry = PasswordResetToken(
        user_id=cred.user_id,
        code_hash=_hash_password(raw_code, salt),
        salt=salt,
        expires_at=datetime.now(UTC) + timedelta(minutes=15),
    )
    db.add(reset_entry)
    await db.commit()

    # 1. Try real email delivery via Resend API or SMTP
    mail_res = await send_password_reset_email(clean_email, raw_code, settings)
    if mail_res.sent:
        return {
            "status": "ok",
            "email_sent": True,
            "delivery_method": mail_res.provider,
            "message": f"6-digit reset code sent to {clean_email} via {mail_res.provider.upper()} (valid 15 mins). Check inbox or spam.",
            "prototype_reset_code": None,
        }

    # 2. If user has a linked Telegram account and a bot token is available, send securely via Telegram
    tg_link = await db.scalar(
        select(ChannelLink).where(
            ChannelLink.user_id == cred.user_id,
            ChannelLink.channel == "telegram",
        )
    )
    if tg_link is not None:
        tg_chat = tg_link.sender_handle.replace("tg:", "").strip()
        if tg_chat.isdigit():
            tg_sent = await send_telegram_message(
                tg_chat,
                (
                    f"🔑 CareRakho Password Reset Code for {clean_email}: {raw_code}\n\n"
                    "This code is valid for 15 minutes. Enter it on the Reset Password screen."
                ),
                settings,
            )
            if tg_sent:
                return {
                    "status": "ok",
                    "email_sent": False,
                    "delivery_method": "telegram",
                    "message": "Email server is not configured yet, so we sent your 6-digit reset code to your linked Telegram bot!",
                    "prototype_reset_code": None,
                }

    # 3. Local dev/test environment helper
    if settings.environment in {"development", "test"} and mail_res.provider == "not_configured":
        return {
            "status": "ok",
            "email_sent": False,
            "delivery_method": "dev_preview",
            "message": "Dev mode: 6-digit reset code generated (configure RESEND_API_KEY or SMTP_* for real emails).",
            "prototype_reset_code": raw_code,
        }

    # 4. Honest failure instead of silently pretending an email went out
    if mail_res.provider == "error":
        raise HTTPException(
            status_code=502,
            detail=f"Email delivery failed ({mail_res.detail}). Please check your Resend/SMTP settings.",
        )

    raise HTTPException(
        status_code=503,
        detail=(
            "Email service is not configured on the backend server yet. "
            "Set RESEND_API_KEY or SMTP_HOST/SMTP_USER/SMTP_PASSWORD in Render Environment Variables "
            "(or link your Telegram account to receive codes there)."
        ),
    )


@router.post("/reset-password")
async def reset_password(
    payload: ResetPasswordRequest,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    """Verify a 6-digit reset code, store a fresh salted PBKDF2-SHA256 hash, and issue a session token."""
    enforce_rate_limit(
        request,
        settings,
        bucket="auth_reset_password",
        limit=settings.rate_limit_auth_max,
        window_seconds=settings.rate_limit_window_seconds,
    )
    clean_email = payload.email.strip().lower()
    if len(payload.new_password) < 6:
        raise HTTPException(status_code=400, detail="New password must be at least 6 characters.")

    cred = await db.scalar(select(UserCredential).where(UserCredential.email == clean_email))
    if cred is None:
        raise HTTPException(status_code=400, detail="Invalid email or reset code.")

    tokens = list(
        (
            await db.scalars(
                select(PasswordResetToken)
                .where(
                    PasswordResetToken.user_id == cred.user_id,
                    PasswordResetToken.used_at.is_(None),
                )
                .order_by(PasswordResetToken.created_at.desc())
            )
        ).all()
    )
    now = datetime.now(UTC)
    matched_token: PasswordResetToken | None = None
    for tok in tokens:
        expires = tok.expires_at if tok.expires_at.tzinfo else tok.expires_at.replace(tzinfo=UTC)
        if expires < now:
            continue
        if hmac.compare_digest(_hash_password(payload.reset_code.strip(), tok.salt), tok.code_hash):
            matched_token = tok
            break

    if matched_token is None:
        raise HTTPException(status_code=400, detail="Invalid or expired reset code.")

    user = await db.get(User, cred.user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="User account not found.")

    new_salt = secrets.token_hex(16)
    cred.salt = new_salt
    cred.password_hash = _hash_password(payload.new_password, new_salt)
    matched_token.used_at = now
    await db.commit()

    token = _sign_token(user.id, user.slug, settings.app_secret_key)
    csrf_token = secrets.token_urlsafe(24)
    if payload.set_cookie:
        set_auth_cookies(response, token, csrf_token, settings)
    return {
        "status": "ok",
        "message": "Password updated cleanly.",
        "token": token,
        "csrf_token": csrf_token,
        "user": {
            "id": user.id,
            "slug": user.slug,
            "display_name": user.display_name,
            "preferred_language": user.preferred_language,
            "email": clean_email,
        },
    }


class UpdateProfileNameRequest(BaseModel):
    """Update the signed-in user's display name (and default self CareProfile name)."""

    display_name: str


@router.get("/me")
async def get_current_user(
    request: Request,
    authorization: str | None = Header(default=None),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    """Return the authenticated user represented by Bearer token or HttpOnly session cookie."""
    session = extract_verified_session(request, settings)
    if session is None:
        raise HTTPException(status_code=401, detail="Missing or invalid session.")
    user = await db.get(User, session.user_id)
    if user is None:
        raise HTTPException(status_code=401, detail="User not found.")
    return {
        "user": {
            "id": user.id,
            "slug": user.slug,
            "display_name": user.display_name,
            "preferred_language": user.preferred_language,
        },
        "auth_source": session.auth_source,
    }


@router.patch("/me")
async def update_current_user(
    payload: UpdateProfileNameRequest,
    request: Request,
    authorization: str | None = Header(default=None),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    """Update the signed-in user's display name and self profile name."""
    session = extract_verified_session(request, settings)
    if session is None:
        raise HTTPException(status_code=401, detail="Missing or invalid session.")
    user = await db.get(User, session.user_id)
    if user is None:
        raise HTTPException(status_code=401, detail="User not found.")

    clean_name = payload.display_name.strip()
    if len(clean_name) < 2:
        raise HTTPException(status_code=400, detail="Please enter at least 2 characters for your name.")

    user.display_name = clean_name[:120]
    self_prof = await db.scalar(
        select(CareProfile).where(
            CareProfile.owner_user_id == user.id,
            CareProfile.relationship_label == "Self",
        )
    )
    if self_prof is not None:
        self_prof.display_name = clean_name[:120]
    await db.commit()
    return {
        "user": {
            "id": user.id,
            "slug": user.slug,
            "display_name": user.display_name,
            "preferred_language": user.preferred_language,
        }
    }


@router.post("/channel-pin/request")
async def request_channel_pin(
    payload: ChannelPinRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    """Generate a 6-digit portal login PIN for a WhatsApp phone or Telegram handle, auto-onboarding if new."""
    enforce_rate_limit(
        request,
        settings,
        bucket="auth_channel_pin_request",
        limit=settings.rate_limit_auth_max,
        window_seconds=settings.rate_limit_window_seconds,
    )
    await load_persisted_telegram_config(db)
    raw_handle = payload.sender_handle.strip()
    clean_channel = (
        payload.channel.strip().lower() if payload.channel in {"whatsapp", "telegram"} else "whatsapp"
    )
    if not raw_handle:
        raise HTTPException(
            status_code=400, detail="Sender handle (phone number or Telegram ID) is required."
        )

    variants = normalize_channel_handle_variants(clean_channel, raw_handle)
    clean_handle = (
        f"tg:{raw_handle.lstrip('@')}"
        if clean_channel == "telegram" and raw_handle.lstrip("@").isdigit()
        else raw_handle
    )

    # Check ChannelLink first (by handle variants or username)
    link = await db.scalar(
        select(ChannelLink).where(
            ChannelLink.channel == clean_channel,
            (
                ChannelLink.sender_handle.in_(variants)
                | ChannelLink.external_username.in_([v.lstrip("@").lower() for v in variants])
            ),
        )
    )

    user: User | None = None
    profile: CareProfile | None = None
    if link is not None:
        clean_handle = link.sender_handle
        user = await db.get(User, link.user_id)
        profile = await db.get(CareProfile, link.care_profile_id)

    clean_slug_suffix = re.sub(r"[^a-z0-9]", "", clean_handle.lower())[:24]
    if user is None:
        user = await db.scalar(
            select(User).where(
                User.phone_masked.in_(variants)
                | (User.slug == f"{clean_channel}-{clean_slug_suffix}")
            )
        )

    # For Telegram: bots cannot message an unlinked @username first (Telegram API requires numeric chat_id).
    # Require the user to message 'LOGIN' or '/start' in the Telegram Bot if no numeric chat_id is linked yet.
    if clean_channel == "telegram" and user is None and not raw_handle.lstrip("@").isdigit():
        raise HTTPException(
            status_code=400,
            detail=(
                f"Cannot send PIN to {raw_handle} yet because it hasn't messaged the bot. "
                "Open CareRakho Health Bot in Telegram and send 'LOGIN' — you will receive your 6-digit PIN & 1-Tap link inside Telegram!"
            ),
        )

    is_new = False
    if user is None:
        is_new = True
        slug = f"{clean_channel}-{clean_slug_suffix or secrets.token_hex(4)}"
        user = User(
            slug=slug,
            display_name=f"Patient ({clean_handle})",
            preferred_language="hinglish",
            phone_masked=clean_handle,
        )
        db.add(user)
        await db.flush()

        circle = CareCircle(name=f"{user.display_name}'s CareCircle")
        db.add(circle)
        await db.flush()

        profile = CareProfile(
            slug=f"{slug}-self",
            owner_user_id=user.id,
            display_name=user.display_name,
            age=65,
            relationship_label="Self",
            conditions_json=["General Health / Blood Pressure"],
            emergency_contact="112",
        )
        db.add(profile)
        await db.flush()
    elif profile is None:
        profile = await db.scalar(
            select(CareProfile)
            .where(CareProfile.owner_user_id == user.id)
            .order_by(CareProfile.created_at)
        )

    if profile is not None and link is None:
        existing_link = await db.scalar(
            select(ChannelLink).where(
                ChannelLink.channel == clean_channel,
                ChannelLink.sender_handle == clean_handle,
            )
        )
        if existing_link is None:
            db.add(
                ChannelLink(
                    user_id=user.id,
                    care_profile_id=profile.id,
                    channel=clean_channel,
                    sender_handle=clean_handle,
                    display_label=clean_handle,
                )
            )
            await db.flush()

    raw_pin = f"{secrets.randbelow(900000) + 100000}"
    salt = secrets.token_hex(16)
    code_entry = ChannelLoginCode(
        user_id=user.id,
        channel=clean_channel,
        sender_handle=clean_handle,
        code_hash=_hash_password(raw_pin, salt),
        salt=salt,
        expires_at=datetime.now(UTC) + timedelta(minutes=15),
    )
    db.add(code_entry)
    await db.commit()

    sent_live_telegram = False
    if clean_channel == "telegram":
        tg_chat = clean_handle.replace("tg:", "").strip()
        if tg_chat.isdigit():
            magic_url = f"{settings.frontend_public_url.rstrip('/')}/?channel=telegram&handle={clean_handle}&pin={raw_pin}"
            sent_live_telegram = await send_telegram_message(
                tg_chat,
                (
                    f"🔑 Aapka CareRakho Web Login PIN: {raw_pin} (15 min valid)\n"
                    f"🆔 Telegram ID: {tg_chat}\n\n"
                    f"1-Tap Auto-Login Link:\n{magic_url}"
                ),
                settings,
            )
        if not sent_live_telegram:
            raise HTTPException(
                status_code=400,
                detail=(
                    "Could not push PIN to Telegram automatically. "
                    "Open CareRakho Health Bot on Telegram and send 'LOGIN' directly — the bot will send your 6-digit PIN there!"
                ),
            )

        return {
            "status": "ok",
            "channel": clean_channel,
            "sender_handle": clean_handle,
            "is_new_user": is_new,
            "sent_live_telegram": True,
            "message": "6-digit PIN sent directly to your Telegram Bot chat! Check Telegram to view it or tap the 1-Tap Login link.",
            "pin": None,
        }

    msg = (
        f"Aapka CareRakho Web Login PIN hai: 🔑 {raw_pin} (valid for 15 mins).\n\n"
        "Website par 'Chat PIN ⚡' chuniye aur ye code daalkar bina password ke turant login karein."
    )
    return {
        "status": "ok",
        "channel": clean_channel,
        "sender_handle": clean_handle,
        "is_new_user": is_new,
        "sent_live_telegram": False,
        "message": msg,
        "pin": raw_pin if settings.environment != "production" else None,
    }


@router.post("/channel-pin/login")
async def login_with_channel_pin(
    payload: ChannelPinLoginRequest,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    """Verify 6-digit PIN requested via WhatsApp/Telegram and return authenticated session."""
    enforce_rate_limit(
        request,
        settings,
        bucket="auth_channel_pin_login",
        limit=settings.rate_limit_auth_max,
        window_seconds=settings.rate_limit_window_seconds,
    )
    raw_handle = payload.sender_handle.strip()
    clean_channel = (
        payload.channel.strip().lower() if payload.channel in {"whatsapp", "telegram"} else "whatsapp"
    )
    clean_pin = payload.pin.strip()

    if not clean_pin:
        raise HTTPException(status_code=400, detail="6-digit PIN is required.")

    base_query = select(ChannelLoginCode).where(
        ChannelLoginCode.channel == clean_channel,
        ChannelLoginCode.used_at.is_(None),
    )

    if raw_handle:
        variants = normalize_channel_handle_variants(clean_channel, raw_handle)
        usernames = [v.lstrip("@").lower() for v in variants]
        # Also resolve linked handles / user IDs matching @username or handle variants
        linked_rows = list(
            (
                await db.scalars(
                    select(ChannelLink).where(
                        ChannelLink.channel == clean_channel,
                        (
                            ChannelLink.sender_handle.in_(variants)
                            | ChannelLink.external_username.in_(usernames)
                        ),
                    )
                )
            ).all()
        )
        for lr in linked_rows:
            if lr.sender_handle not in variants:
                variants.append(lr.sender_handle)
        linked_user_ids = [lr.user_id for lr in linked_rows]

        if linked_user_ids:
            base_query = base_query.where(
                ChannelLoginCode.sender_handle.in_(variants)
                | ChannelLoginCode.user_id.in_(linked_user_ids)
            )
        else:
            base_query = base_query.where(ChannelLoginCode.sender_handle.in_(variants))

    codes = list((await db.scalars(base_query.order_by(ChannelLoginCode.created_at.desc()))).all())

    # If user typed a handle (e.g. @username) for Telegram whose link didn't record username yet,
    # also allow verifying against unexpired Telegram PINs so a valid 6-digit PIN from the bot never fails.
    if not codes and clean_channel == "telegram" and raw_handle:
        codes = list(
            (
                await db.scalars(
                    select(ChannelLoginCode)
                    .where(
                        ChannelLoginCode.channel == "telegram",
                        ChannelLoginCode.used_at.is_(None),
                    )
                    .order_by(ChannelLoginCode.created_at.desc())
                )
            ).all()
        )

    now = datetime.now(UTC)
    matched_entry: ChannelLoginCode | None = None
    for c in codes:
        exp = c.expires_at if c.expires_at.tzinfo else c.expires_at.replace(tzinfo=UTC)
        if exp < now:
            continue
        if hmac.compare_digest(_hash_password(clean_pin, c.salt), c.code_hash):
            matched_entry = c
            break

    if matched_entry is None:
        raise HTTPException(
            status_code=401,
            detail="Invalid or expired 6-digit PIN. Send 'LOGIN' to your CareRakho bot to get a fresh PIN.",
        )

    matched_entry.used_at = now
    user = await db.get(User, matched_entry.user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="User account not found.")

    link = await db.scalar(
        select(ChannelLink).where(
            ChannelLink.channel == clean_channel,
            ChannelLink.sender_handle == matched_entry.sender_handle,
        )
    )
    profile = await db.get(CareProfile, link.care_profile_id) if link else None
    if profile is None:
        profile = await db.scalar(
            select(CareProfile)
            .where(CareProfile.owner_user_id == user.id)
            .order_by(CareProfile.created_at)
        )
    profile_id = profile.id if profile else ""

    await record_audit_log(
        db,
        actor_user_id=user.id,
        care_profile_id=profile_id,
        action="channel_pin_login",
        resource_type="user",
        resource_id=user.id,
        details={"channel": clean_channel, "sender_handle": matched_entry.sender_handle},
    )
    await db.commit()

    token = _sign_token(user.id, user.slug, settings.app_secret_key)
    csrf_token = secrets.token_urlsafe(24)
    if payload.set_cookie:
        set_auth_cookies(response, token, csrf_token, settings)
    return {
        "token": token,
        "csrf_token": csrf_token,
        "user": {
            "id": user.id,
            "slug": user.slug,
            "display_name": user.display_name,
            "preferred_language": user.preferred_language,
            "phone_masked": user.phone_masked,
        },
        "care_profile_id": profile_id,
    }

