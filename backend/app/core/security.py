"""CareRakho security core: verified sessions, CSRF/Origin checks, rate limiting, upload validation, and webhook verification."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import time
from collections import defaultdict, deque
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

from fastapi import Depends, HTTPException, Request, Response, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.db.models import WebhookReplayEvent

SESSION_COOKIE_NAME = "carerakho_session"
CSRF_COOKIE_NAME = "carerakho_csrf"
ALLOWED_URL_SCHEMES = frozenset({"https", "http", "tel", "mailto", "sms"})

MAX_RX_UPLOAD_BYTES = 8 * 1024 * 1024  # 8 MB
MAX_MOMENT_UPLOAD_BYTES = 15 * 1024 * 1024  # 15 MB

ALLOWED_RX_EXTENSIONS = frozenset({".png", ".jpg", ".jpeg", ".webp", ".pdf", ".txt"})
ALLOWED_RX_MIME_PREFIXES = ("image/png", "image/jpeg", "image/webp", "application/pdf", "text/plain")

ALLOWED_MOMENT_EXTENSIONS = frozenset({".webm", ".mp3", ".m4a", ".wav", ".ogg", ".mp4", ".mov"})
ALLOWED_MOMENT_MIME_PREFIXES = ("audio/", "video/", "application/ogg")

_SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._-]+")


@dataclass(frozen=True)
class SessionContext:
    """Verified identity extracted strictly from a signed Bearer token or HttpOnly session cookie."""

    user_id: str
    slug: str
    auth_source: str  # bearer | cookie


def verify_signed_token(token: str, secret: str) -> dict[str, object] | None:
    """Verify HMAC-SHA256 signature and expiration of a CareRakho session token."""
    try:
        encoded_payload, sig = token.split(".", 1)
    except ValueError:
        return None
    expected_sig = hmac.new(
        secret.encode("utf-8"), encoded_payload.encode("ascii"), hashlib.sha256
    ).hexdigest()
    if not hmac.compare_digest(sig, expected_sig):
        return None
    try:
        payload = json.loads(
            base64.urlsafe_b64decode(encoded_payload.encode("ascii")).decode("utf-8")
        )
    except Exception:
        return None
    if int(payload.get("exp", 0)) < int(time.time()):
        return None
    return dict(payload)


def set_auth_cookies(response: Response, token: str, csrf_token: str, settings: Settings) -> None:
    """Set HttpOnly session cookie and readable double-submit CSRF cookie."""
    is_prod = settings.environment.strip().lower() == "production"
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        httponly=True,
        secure=is_prod,
        samesite="lax",
        max_age=60 * 60 * 24 * 7,
        path="/",
    )
    response.set_cookie(
        key=CSRF_COOKIE_NAME,
        value=csrf_token,
        httponly=False,
        secure=is_prod,
        samesite="lax",
        max_age=60 * 60 * 24 * 7,
        path="/",
    )


def clear_auth_cookies(response: Response) -> None:
    """Clear session and CSRF cookies on logout."""
    response.delete_cookie(SESSION_COOKIE_NAME, path="/")
    response.delete_cookie(CSRF_COOKIE_NAME, path="/")


def _extract_origin_host(url_value: str) -> str:
    parsed = urlparse(url_value.strip())
    if not parsed.scheme or not parsed.netloc:
        return ""
    return f"{parsed.scheme.lower()}://{parsed.netloc.lower()}"


def _enforce_csrf_for_cookie_auth(request: Request, settings: Settings) -> None:
    """Enforce Origin/Referer allowlist and double-submit CSRF token on cookie state-changes."""
    if request.method.upper() in {"GET", "HEAD", "OPTIONS"}:
        return

    allowed_origins = {
        _extract_origin_host(o) for o in settings.cors_allow_origins_list() if _extract_origin_host(o)
    }
    if settings.frontend_public_url:
        pub = _extract_origin_host(settings.frontend_public_url)
        if pub:
            allowed_origins.add(pub)
    # Allow same-host testserver / local origin derived from request base_url
    req_origin = _extract_origin_host(str(request.base_url))
    if req_origin:
        allowed_origins.add(req_origin)

    origin = _extract_origin_host(request.headers.get("origin", ""))
    referer = _extract_origin_host(request.headers.get("referer", ""))
    source_origin = origin or referer

    if not source_origin or source_origin not in allowed_origins:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Forbidden: invalid or missing request Origin for cookie-authenticated mutation.",
        )

    cookie_csrf = (request.cookies.get(CSRF_COOKIE_NAME) or "").strip()
    header_csrf = (request.headers.get("x-csrf-token") or "").strip()
    if cookie_csrf and (not header_csrf or not hmac.compare_digest(cookie_csrf, header_csrf)):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Forbidden: CSRF token mismatch.",
        )


def extract_verified_session(request: Request, settings: Settings) -> SessionContext | None:
    """Extract verified session strictly from Authorization Bearer header or HttpOnly cookie."""
    auth_header = (request.headers.get("authorization") or "").strip()
    if auth_header.lower().startswith("bearer "):
        raw_token = auth_header.split(" ", 1)[1].strip()
        claims = verify_signed_token(raw_token, settings.app_secret_key)
        if claims is None or not claims.get("sub"):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid or expired session token.",
            )
        return SessionContext(
            user_id=str(claims["sub"]),
            slug=str(claims.get("slug") or ""),
            auth_source="bearer",
        )

    cookie_token = (request.cookies.get(SESSION_COOKIE_NAME) or "").strip()
    if cookie_token:
        claims = verify_signed_token(cookie_token, settings.app_secret_key)
        if claims is None or not claims.get("sub"):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid or expired session cookie.",
            )
        _enforce_csrf_for_cookie_auth(request, settings)
        return SessionContext(
            user_id=str(claims["sub"]),
            slug=str(claims.get("slug") or ""),
            auth_source="cookie",
        )

    return None


async def require_verified_session(
    request: Request,
    settings: Settings = Depends(get_settings),
) -> SessionContext:
    """FastAPI dependency requiring a verified signed Bearer or HttpOnly cookie session."""
    session = extract_verified_session(request, settings)
    if session is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required. Sign in with a verified session.",
        )
    return session


def resolve_actor_user_id(
    request: Request,
    settings: Settings,
    claimed_actor_id: str | None = None,
) -> str:
    """Derive actor identity from verified session; reject body/query spoofing."""
    session = extract_verified_session(request, settings)
    clean_claim = (claimed_actor_id or "").strip()

    if session is not None:
        if clean_claim and clean_claim not in {session.user_id, session.slug}:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Access denied: actor claim does not match verified session.",
            )
        return session.user_id

    if settings.environment.strip().lower() == "production":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required in production.",
        )

    if not clean_claim:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication or development actor identifier required.",
        )
    return clean_claim


def validate_safe_url(url: str) -> str:
    """Validate that rendered or redirected external URLs only use safe explicit schemes."""
    clean = (url or "").strip()
    if not clean:
        return ""
    parsed = urlparse(clean)
    if parsed.scheme and parsed.scheme.lower() not in ALLOWED_URL_SCHEMES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Blocked unsafe URL scheme: {parsed.scheme}",
        )
    return clean


def sanitize_and_validate_upload(
    *,
    file_bytes: bytes,
    filename: str | None,
    content_type: str | None,
    allowed_extensions: frozenset[str],
    allowed_mime_prefixes: tuple[str, ...],
    max_bytes: int,
    default_ext: str,
) -> str:
    """Enforce upload size limits, extension/MIME allowlists, and path-traversal-safe filenames."""
    if not file_bytes:
        raise HTTPException(status_code=400, detail="Uploaded file is empty.")
    if len(file_bytes) > max_bytes:
        raise HTTPException(
            status_code=413,
            detail=f"Uploaded file exceeds maximum allowed size of {max_bytes // (1024 * 1024)} MB.",
        )

    raw_name = Path((filename or f"upload{default_ext}").replace("\x00", "")).name
    sanitized = _SAFE_FILENAME_RE.sub("_", raw_name).strip("._") or f"upload{default_ext}"
    ext = Path(sanitized).suffix.lower()
    if ext not in allowed_extensions:
        raise HTTPException(
            status_code=415,
            detail=f"Unsupported file extension '{ext or 'none'}'. Allowed: {', '.join(sorted(allowed_extensions))}.",
        )

    clean_mime = (content_type or "").split(";")[0].strip().lower()
    if clean_mime and not any(clean_mime.startswith(pref) for pref in allowed_mime_prefixes):
        raise HTTPException(
            status_code=415,
            detail=f"Unsupported MIME content-type '{clean_mime}'.",
        )
    return sanitized[:160]


class LocalSlidingWindowRateLimiter:
    """In-process sliding window rate limiter.

    PRODUCTION NOTE:
    This limiter runs in local process memory (is_shared_store=False) and is NOT safe
    for multi-instance/multi-worker horizontal production deployments until backed by
    a shared store (e.g., Redis). Callers and readiness reports must disclose this.
    """

    is_shared_store: bool = False

    def __init__(self) -> None:
        self._buckets: dict[str, deque[float]] = defaultdict(deque)

    def reset(self) -> None:
        """Reset all counters (used in automated threshold/reset tests)."""
        self._buckets.clear()

    def check(self, bucket: str, identity_key: str, limit: int, window_seconds: int) -> None:
        """Enforce rate threshold; raise HTTP 429 with Retry-After when exceeded."""
        now = time.monotonic()
        cutoff = now - max(1, window_seconds)
        composite = f"{bucket}:{identity_key}"
        q = self._buckets[composite]
        while q and q[0] <= cutoff:
            q.popleft()
        if len(q) >= limit:
            retry_after = max(1, int(window_seconds - (now - q[0])) + 1)
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Rate limit exceeded. Please retry later.",
                headers={"Retry-After": str(retry_after)},
            )
        q.append(now)


rate_limiter = LocalSlidingWindowRateLimiter()


def resolve_rate_limit_key(
    request: Request,
    settings: Settings,
    actor_id: str | None = None,
    tenant_id: str | None = None,
) -> str:
    """Derive a trusted rate-limit key without blindly trusting spoofed forwarded headers."""
    peer_ip = request.client.host if request.client and request.client.host else "local"
    if settings.trust_proxy_headers:
        forwarded = (request.headers.get("x-forwarded-for") or "").strip()
        if forwarded:
            # Rightmost hop added by trusted reverse proxy, never leftmost spoofable client value
            peer_ip = forwarded.split(",")[-1].strip() or peer_ip

    parts = [peer_ip]
    if tenant_id:
        parts.append(f"t:{tenant_id}")
    if actor_id:
        parts.append(f"a:{actor_id}")
    return "|".join(parts)


def enforce_rate_limit(
    request: Request,
    settings: Settings,
    *,
    bucket: str,
    limit: int,
    window_seconds: int = 60,
    actor_id: str | None = None,
    tenant_id: str | None = None,
) -> None:
    """Rate limit helper keeping thresholds independent of feature flags."""
    key = resolve_rate_limit_key(request, settings, actor_id=actor_id, tenant_id=tenant_id)
    rate_limiter.check(bucket, key, limit=limit, window_seconds=window_seconds)


def verify_meta_whatsapp_signature(raw_body: bytes, header_sig: str, app_secret: str) -> bool:
    """Verify Meta X-Hub-Signature-256 header (`sha256=<hex>`) using HMAC-SHA256."""
    if not app_secret or not header_sig.startswith("sha256="):
        return False
    provided = header_sig.split("=", 1)[1].strip().lower()
    expected = hmac.new(app_secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest().lower()
    return hmac.compare_digest(provided, expected)


def verify_twilio_signature(url: str, params: dict[str, str], header_sig: str, auth_token: str) -> bool:
    """Verify Twilio X-Twilio-Signature header (base64 HMAC-SHA1 over URL + sorted params)."""
    if not auth_token or not header_sig:
        return False
    concat = url + "".join(f"{k}{params[k]}" for k in sorted(params))
    digest = hmac.new(auth_token.encode("utf-8"), concat.encode("utf-8"), hashlib.sha1).digest()
    expected = base64.b64encode(digest).decode("ascii")
    return hmac.compare_digest(header_sig.strip(), expected)


def verify_telegram_webhook_authenticity(
    request: Request,
    settings: Settings,
    explicit_path_token: str,
    effective_bot_token: str,
) -> None:
    """Verify Telegram webhook using secret token header or matching configured bot token."""
    configured_secret = settings.telegram_webhook_secret.strip()
    header_secret = (request.headers.get("x-telegram-bot-api-secret-token") or "").strip()

    if configured_secret:
        if not header_secret or not hmac.compare_digest(header_secret, configured_secret):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Invalid Telegram webhook secret token.",
            )
        return

    # If a secret header was sent even without server secret configured, reject unverifiable token
    if header_secret:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Unverifiable Telegram webhook secret token.",
        )

    configured_bot_token = settings.telegram_bot_token.strip()
    if configured_bot_token and explicit_path_token:
        if not hmac.compare_digest(explicit_path_token, configured_bot_token):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Webhook token does not match configured bot token.",
            )
    elif settings.environment.strip().lower() == "production" and not effective_bot_token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Unverified Telegram webhook rejected.",
        )


async def claim_webhook_event(
    db: AsyncSession,
    *,
    provider: str,
    event_id: str,
) -> bool:
    """Deduplicate inbound webhook events by stable provider+event_id. Returns True on first claim."""
    clean_event = (event_id or "").strip()[:120]
    if not clean_event:
        return True
    existing = await db.scalar(
        select(WebhookReplayEvent).where(
            WebhookReplayEvent.provider == provider[:32],
            WebhookReplayEvent.event_id == clean_event,
        )
    )
    if existing is not None:
        return False
    db.add(WebhookReplayEvent(provider=provider[:32], event_id=clean_event))
    await db.flush()
    return True
