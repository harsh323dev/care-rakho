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

from fastapi import APIRouter, Depends, Header, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import record_audit_log
from app.core.config import Settings, get_settings
from app.core.database import get_db
from app.db.models import (
    CareCircle,
    CareProfile,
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

    display_name: str
    email: str
    password: str
    age: int = 35
    preferred_language: str = "hinglish"
    phone_masked: str = ""
    conditions: list[str] = []
    allergies: list[str] = []
    emergency_contact: str = "112"


class LoginRequest(BaseModel):
    """Authenticate an existing CareRakho account."""

    email: str
    password: str


class ForgotPasswordRequest(BaseModel):
    """Request a time-limited password reset code for an email account."""

    email: str


class ResetPasswordRequest(BaseModel):
    """Verify a reset code and replace password with a fresh PBKDF2-SHA256 hash."""

    email: str
    reset_code: str
    new_password: str


class ChannelPinRequest(BaseModel):
    """Request a 6-digit login PIN via WhatsApp or Telegram for instant passwordless login."""

    channel: str = "whatsapp"  # whatsapp | telegram
    sender_handle: str  # Phone number (e.g. +91-9876543210) or Telegram chat ID


class ChannelPinLoginRequest(BaseModel):
    """Verify 6-digit PIN requested over WhatsApp or Telegram and return signed session token."""

    channel: str = "whatsapp"
    sender_handle: str
    pin: str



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
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    """Register a new real user with their own CareProfile and optional allergies."""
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
    user = User(
        slug=slug,
        display_name=payload.display_name.strip(),
        preferred_language=payload.preferred_language or "hinglish",
        phone_masked=payload.phone_masked.strip() or clean_email,
    )
    db.add(user)
    await db.flush()

    salt = secrets.token_hex(16)
    cred = UserCredential(
        user_id=user.id,
        email=clean_email,
        salt=salt,
        password_hash=_hash_password(payload.password, salt),
    )
    db.add(cred)

    circle = CareCircle(name=f"{user.display_name}'s CareCircle")
    db.add(circle)
    await db.flush()

    profile = CareProfile(
        slug=f"{slug}-self",
        owner_user_id=user.id,
        display_name=user.display_name,
        age=max(1, min(120, payload.age)),
        relationship_label="Self",
        conditions_json=[c.strip() for c in payload.conditions if c.strip()],
        emergency_contact=payload.emergency_contact.strip() or "112",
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
    await db.commit()

    token = _sign_token(user.id, user.slug, settings.app_secret_key)
    return {
        "token": token,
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
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    """Verify email/password and return signed CareRakho session token."""
    clean_email = payload.email.strip().lower()
    cred = await db.scalar(select(UserCredential).where(UserCredential.email == clean_email))
    if cred is None:
        raise HTTPException(status_code=401, detail="Invalid email or password.")

    computed = _hash_password(payload.password, cred.salt)
    if not hmac.compare_digest(computed, cred.password_hash):
        raise HTTPException(status_code=401, detail="Invalid email or password.")

    user = await db.get(User, cred.user_id)
    if user is None:
        raise HTTPException(status_code=401, detail="Account not found.")

    token = _sign_token(user.id, user.slug, settings.app_secret_key)
    return {
        "token": token,
        "user": {
            "id": user.id,
            "slug": user.slug,
            "display_name": user.display_name,
            "preferred_language": user.preferred_language,
            "email": clean_email,
        },
    }


@router.post("/forgot-password")
async def request_password_reset(
    payload: ForgotPasswordRequest,
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    """Generate a 15-minute salted, hashed password reset code without exposing account existence."""
    clean_email = payload.email.strip().lower()
    cred = await db.scalar(select(UserCredential).where(UserCredential.email == clean_email))
    if cred is None:
        return {
            "status": "ok",
            "message": "If an account exists for that email, a reset code has been generated.",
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

    return {
        "status": "ok",
        "message": "6-digit reset code generated (valid for 15 minutes). Connect SMTP later to email this automatically.",
        "prototype_reset_code": raw_code if settings.environment != "production" else None,
    }


@router.post("/reset-password")
async def reset_password(
    payload: ResetPasswordRequest,
    db: AsyncSession = Depends(get_db),
) -> dict[str, object]:
    """Verify a 6-digit reset code and store a fresh salted PBKDF2-SHA256 password hash."""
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

    new_salt = secrets.token_hex(16)
    cred.salt = new_salt
    cred.password_hash = _hash_password(payload.new_password, new_salt)
    matched_token.used_at = now
    await db.commit()
    return {"status": "ok", "message": "Password updated cleanly. You can sign in now."}


@router.get("/me")
async def get_current_user(
    authorization: str | None = Header(default=None),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    """Return the authenticated user represented by the Bearer token."""
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="Missing bearer token.")
    token = authorization.split(" ", 1)[1].strip()
    claims = verify_token(token, settings.app_secret_key)
    if claims is None:
        raise HTTPException(status_code=401, detail="Invalid or expired session token.")
    user = await db.get(User, str(claims["sub"]))
    if user is None:
        raise HTTPException(status_code=401, detail="User not found.")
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
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    """Generate a 6-digit portal login PIN for a WhatsApp phone or Telegram handle, auto-onboarding if new."""
    clean_handle = payload.sender_handle.strip()
    clean_channel = (
        payload.channel.strip().lower() if payload.channel in {"whatsapp", "telegram"} else "whatsapp"
    )
    if not clean_handle:
        raise HTTPException(
            status_code=400, detail="Sender handle (phone number or chat ID) is required."
        )

    clean_slug_suffix = re.sub(r"[^a-z0-9]", "", clean_handle.lower())[:24]
    user = await db.scalar(
        select(User).where(
            (User.phone_masked == clean_handle)
            | (User.slug == f"{clean_channel}-{clean_slug_suffix}")
        )
    )
    is_new = False
    if user is None:
        is_new = True
        slug = f"{clean_channel}-{clean_slug_suffix}"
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

    msg = (
        f"Aapka CareRakho Web Login PIN hai: 🔑 {raw_pin} (valid for 15 mins).\n\n"
        "Website par 'WhatsApp / Telegram PIN Login' chuniye aur ye code daalkar bina password ke turant login karein."
    )
    return {
        "status": "ok",
        "channel": clean_channel,
        "sender_handle": clean_handle,
        "is_new_user": is_new,
        "message": msg,
        "pin": raw_pin,
    }


@router.post("/channel-pin/login")
async def login_with_channel_pin(
    payload: ChannelPinLoginRequest,
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    """Verify 6-digit PIN requested via WhatsApp/Telegram and return authenticated session."""
    clean_handle = payload.sender_handle.strip()
    clean_channel = (
        payload.channel.strip().lower() if payload.channel in {"whatsapp", "telegram"} else "whatsapp"
    )
    clean_pin = payload.pin.strip()

    if not clean_handle or not clean_pin:
        raise HTTPException(
            status_code=400, detail="Sender handle and 6-digit PIN are required."
        )

    codes = list(
        (
            await db.scalars(
                select(ChannelLoginCode)
                .where(
                    ChannelLoginCode.sender_handle == clean_handle,
                    ChannelLoginCode.channel == clean_channel,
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
        raise HTTPException(status_code=401, detail="Invalid or expired 6-digit PIN.")

    matched_entry.used_at = now
    user = await db.get(User, matched_entry.user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="User account not found.")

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
        details={"channel": clean_channel, "sender_handle": clean_handle},
    )
    await db.commit()

    token = _sign_token(user.id, user.slug, settings.app_secret_key)
    return {
        "token": token,
        "user": {
            "id": user.id,
            "slug": user.slug,
            "display_name": user.display_name,
            "preferred_language": user.preferred_language,
            "phone_masked": user.phone_masked,
        },
        "care_profile_id": profile_id,
    }

