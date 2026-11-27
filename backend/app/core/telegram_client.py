"""Shared Telegram Bot API helpers with PostgreSQL-persisted token & username fallback."""

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.db.models import AppSetting, utc_now

_RUNTIME_TELEGRAM_TOKEN: str = ""
_RUNTIME_TELEGRAM_USERNAME: str = ""
_COMMANDS_CONFIGURED: bool = False

CARERAKHO_REPLY_KEYBOARD: dict[str, object] = {
    "keyboard": [
        [{"text": "💊 Aaj kaunsi dawai?"}, {"text": "🍲 Abhi khana khalu?"}],
        [{"text": "🔑 LOGIN (Web PIN)"}, {"text": "🔓 /unlink"}],
    ],
    "resize_keyboard": True,
    "is_persistent": True,
}


def remember_telegram_token(token: str | None) -> None:
    """Cache the bot token in process memory."""
    global _RUNTIME_TELEGRAM_TOKEN
    clean = (token or "").strip()
    if clean and ":" in clean:
        _RUNTIME_TELEGRAM_TOKEN = clean


async def _upsert_setting(db: AsyncSession, key: str, value: str) -> None:
    row = await db.get(AppSetting, key)
    if row is None:
        db.add(AppSetting(key=key, value=value, updated_at=utc_now()))
    else:
        row.value = value
        row.updated_at = utc_now()
    await db.flush()


async def persist_telegram_username(db: AsyncSession, username: str) -> str:
    """Persist bot @username to memory and PostgreSQL for permanent t.me deep links."""
    global _RUNTIME_TELEGRAM_USERNAME
    clean = username.strip().lstrip("@")
    if clean:
        _RUNTIME_TELEGRAM_USERNAME = clean
        await _upsert_setting(db, "telegram_bot_username", clean)
    return clean


async def persist_telegram_token(db: AsyncSession, token: str | None) -> None:
    """Persist bot token to memory and PostgreSQL so Render restarts never lose it."""
    clean = (token or "").strip()
    if not clean or ":" not in clean:
        return
    remember_telegram_token(clean)
    try:
        await _upsert_setting(db, "telegram_bot_token", clean)
    except Exception:
        pass


async def load_persisted_telegram_config(db: AsyncSession) -> None:
    """Hydrate in-memory bot token & username cache from PostgreSQL on startup or request."""
    global _RUNTIME_TELEGRAM_TOKEN, _RUNTIME_TELEGRAM_USERNAME
    try:
        if not _RUNTIME_TELEGRAM_TOKEN:
            tok = await db.get(AppSetting, "telegram_bot_token")
            if tok and tok.value.strip():
                _RUNTIME_TELEGRAM_TOKEN = tok.value.strip()
        if not _RUNTIME_TELEGRAM_USERNAME:
            uname = await db.get(AppSetting, "telegram_bot_username")
            if uname and uname.value.strip():
                _RUNTIME_TELEGRAM_USERNAME = uname.value.strip().lstrip("@")
    except Exception:
        pass


def get_effective_telegram_token(settings: Settings, override_token: str | None = None) -> str:
    """Return configured TELEGRAM_BOT_TOKEN, explicit override, or persisted/cached webhook token."""
    return (override_token or settings.telegram_bot_token or _RUNTIME_TELEGRAM_TOKEN).strip()


def get_effective_telegram_username(settings: Settings) -> str:
    """Return configured or auto-discovered Telegram bot username (without leading @)."""
    return (settings.telegram_bot_username or _RUNTIME_TELEGRAM_USERNAME).strip().lstrip("@")


async def ensure_telegram_bot_metadata(
    settings: Settings,
    override_token: str | None = None,
    db: AsyncSession | None = None,
) -> str:
    """Discover bot @username via getMe, persist to DB, and register slash commands once."""
    global _RUNTIME_TELEGRAM_USERNAME, _COMMANDS_CONFIGURED
    if db is not None:
        await load_persisted_telegram_config(db)

    token = get_effective_telegram_token(settings, override_token)
    if not token:
        return get_effective_telegram_username(settings)

    try:
        async with httpx.AsyncClient(timeout=6.0) as client:
            if not _RUNTIME_TELEGRAM_USERNAME and not settings.telegram_bot_username.strip():
                me_resp = await client.get(f"https://api.telegram.org/bot{token}/getMe")
                if me_resp.is_success:
                    uname = str((me_resp.json().get("result") or {}).get("username") or "").strip()
                    if uname:
                        _RUNTIME_TELEGRAM_USERNAME = uname.lstrip("@")
                        if db is not None:
                            await _upsert_setting(db, "telegram_bot_username", _RUNTIME_TELEGRAM_USERNAME)

            if not _COMMANDS_CONFIGURED:
                _COMMANDS_CONFIGURED = True
                await client.post(
                    f"https://api.telegram.org/bot{token}/setMyCommands",
                    json={
                        "commands": [
                            {"command": "start", "description": "Start CareRakho Bot"},
                            {"command": "login", "description": "Get 6-digit Web Login PIN"},
                            {"command": "meds", "description": "Check today's medicines"},
                            {"command": "name", "description": "Set your first name (/name Harsh)"},
                            {"command": "unlink", "description": "Unlink Telegram from current profile"},
                            {"command": "help", "description": "Bot guide & quick commands"},
                        ]
                    },
                )
    except Exception:
        pass
    return get_effective_telegram_username(settings)


def normalize_channel_handle_variants(channel: str, raw_handle: str) -> list[str]:
    """Build normalized candidate handle forms for matching Telegram chat IDs, usernames, or phones."""
    clean = raw_handle.strip()
    if not clean:
        return []

    variants: list[str] = [clean]
    if channel == "telegram":
        lower = clean.lower()
        stripped_at = lower.lstrip("@")
        stripped_tg = stripped_at[3:] if stripped_at.startswith("tg:") else stripped_at
        if stripped_tg.isdigit():
            variants.extend([stripped_tg, f"tg:{stripped_tg}"])
        else:
            variants.extend([stripped_at, f"@{stripped_at}"])
    else:
        digits = "".join(ch for ch in clean if ch.isdigit())
        compact = clean.replace(" ", "").replace("-", "")
        variants.append(compact)
        if digits:
            variants.append(digits)
            if not compact.startswith("+"):
                variants.append(f"+{digits}")

    seen: set[str] = set()
    unique: list[str] = []
    for v in variants:
        if v and v not in seen:
            seen.add(v)
            unique.append(v)
    return unique


async def send_telegram_message(
    chat_id: int | str,
    text: str,
    settings: Settings,
    override_token: str | None = None,
    reply_markup: dict[str, object] | None = None,
) -> bool:
    """Send a Telegram message using Bot API if a token is available."""
    token = get_effective_telegram_token(settings, override_token)
    if not token:
        return False
    payload: dict[str, object] = {"chat_id": chat_id, "text": text}
    if reply_markup is not None:
        payload["reply_markup"] = reply_markup
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(
                f"https://api.telegram.org/bot{token}/sendMessage",
                json=payload,
            )
            return resp.is_success
    except Exception:
        return False
