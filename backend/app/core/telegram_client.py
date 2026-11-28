"""Shared Telegram Bot API helpers with PostgreSQL-persisted token & username fallback."""

import logging

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.db.models import AppSetting, utc_now

logger = logging.getLogger(__name__)

_RUNTIME_TELEGRAM_TOKEN: str = ""
_RUNTIME_TELEGRAM_USERNAME: str = ""
_COMMANDS_CONFIGURED: bool = False

CARERAKHO_ONBOARDING_KEYBOARD: dict[str, object] = {
    "keyboard": [
        [{"text": "📝 1. मेरा विवरण (Details)"}, {"text": "👨‍👩‍👧 2. केयरटेकर जोड़ें (Caretaker)"}],
        [{"text": "💊 3. दवाई / पर्चा जोड़ें (Add Rx)"}, {"text": "📊 सेटअप स्थिति (Status)"}],
        [{"text": "🔑 वेबसाइट लॉगिन (Website)"}],
    ],
    "resize_keyboard": True,
}

CARERAKHO_FULL_KEYBOARD: dict[str, object] = {
    "keyboard": [
        [{"text": "✅ दवाई ले ली (Taken)"}, {"text": "💊 आज कौन सी दवाई?"}],
        [{"text": "🍲 खाना खा लूँ?"}, {"text": "💛 आज की बात / Story"}],
        [{"text": "🧠 ब्रेन गेम • जोक्स • समाचार"}, {"text": "👨‍👩‍👧 केयरटेकर & रीयूनियन"}],
        [{"text": "📞 केयर कॉल / SOS"}, {"text": "➕ और दवाई / केयरटेकर"}],
    ],
    "resize_keyboard": True,
}

CARERAKHO_REPLY_KEYBOARD = CARERAKHO_FULL_KEYBOARD


def remember_telegram_token(token: str | None) -> None:
    """Cache the bot token in process memory."""
    global _RUNTIME_TELEGRAM_TOKEN
    clean = (token or "").strip()
    if clean and ":" in clean:
        _RUNTIME_TELEGRAM_TOKEN = clean


async def _upsert_setting(db: AsyncSession, key: str, value: str) -> None:
    """Safely upsert an AppSetting using a savepoint so concurrency never poisons caller tx."""
    try:
        async with db.begin_nested():
            row = await db.get(AppSetting, key)
            if row is None:
                db.add(AppSetting(key=key, value=value, updated_at=utc_now()))
            else:
                row.value = value
                row.updated_at = utc_now()
            await db.flush()
    except Exception as exc:
        logger.debug("AppSetting savepoint retry for %s: %s", key, exc)
        row = await db.get(AppSetting, key)
        if row is not None:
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
    except Exception as exc:
        logger.warning("Could not persist Telegram token to AppSetting: %s", exc)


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
    except Exception as exc:
        logger.debug("Could not load persisted Telegram config: %s", exc)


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

    if (_RUNTIME_TELEGRAM_USERNAME or settings.telegram_bot_username.strip()) and _COMMANDS_CONFIGURED:
        return get_effective_telegram_username(settings)

    try:
        async with httpx.AsyncClient(timeout=4.0) as client:
            if not _RUNTIME_TELEGRAM_USERNAME and not settings.telegram_bot_username.strip():
                me_resp = await client.get(f"https://api.telegram.org/bot{token}/getMe")
                if me_resp.is_success:
                    uname = str((me_resp.json().get("result") or {}).get("username") or "").strip()
                    if uname:
                        _RUNTIME_TELEGRAM_USERNAME = uname.lstrip("@")
                        if db is not None:
                            await _upsert_setting(db, "telegram_bot_username", _RUNTIME_TELEGRAM_USERNAME)

            if not _COMMANDS_CONFIGURED:
                cmd_resp = await client.post(
                    f"https://api.telegram.org/bot{token}/setMyCommands",
                    json={
                        "commands": [
                            {"command": "start", "description": "शुरू करें / Start CareRakho Bot"},
                            {"command": "setup", "description": "सेटअप पूरा करें / Check 3-Step Setup"},
                            {"command": "meds", "description": "आज की दवाई देखें / Check Medicines"},
                            {"command": "caretaker", "description": "केयरटेकर जोड़ें / Add Caretaker"},
                            {"command": "story", "description": "परिवार कहानी व वीडियो / Family Story"},
                            {"command": "game", "description": "दिमागी खेल, जोक और समाचार / Brain Game"},
                            {"command": "login", "description": "वेबसाइट पिन / Get 6-digit Web PIN"},
                            {"command": "unlink", "description": "प्रोफ़ाइल अलग करें / Unlink Telegram"},
                        ]
                    },
                )
                if cmd_resp.is_success:
                    _COMMANDS_CONFIGURED = True
    except Exception as exc:
        logger.debug("Telegram getMe/setMyCommands warning: %s", exc)
    return get_effective_telegram_username(settings)


async def inspect_telegram_health(
    settings: Settings,
    db: AsyncSession | None = None,
) -> dict[str, object]:
    """Return non-secret Telegram Bot & Webhook diagnostics for troubleshooting."""
    if db is not None:
        await load_persisted_telegram_config(db)
    token = get_effective_telegram_token(settings)
    bot_username = get_effective_telegram_username(settings)
    if not token:
        return {
            "has_token": False,
            "bot_username": bot_username or None,
            "webhook_ok": False,
            "hint": "No TELEGRAM_BOT_TOKEN found yet. Set TELEGRAM_BOT_TOKEN in Render OR set Telegram webhook to .../webhook/<BOT_TOKEN> and send /start.",
        }

    try:
        async with httpx.AsyncClient(timeout=8.0) as client:
            me_resp = await client.get(f"https://api.telegram.org/bot{token}/getMe")
            wh_resp = await client.get(f"https://api.telegram.org/bot{token}/getWebhookInfo")
            me_ok = me_resp.is_success and bool(me_resp.json().get("ok"))
            wh_result = wh_resp.json().get("result") or {} if wh_resp.is_success else {}
            wh_url = str(wh_result.get("url") or "")
            return {
                "has_token": True,
                "bot_ok": me_ok,
                "bot_username": (me_resp.json().get("result") or {}).get("username") if me_ok else bot_username,
                "webhook_configured": bool(wh_url),
                "webhook_passes_token": "/webhook/" in wh_url and len(wh_url.split("/webhook/")[-1]) > 5,
                "pending_update_count": wh_result.get("pending_update_count", 0),
                "last_error_message": wh_result.get("last_error_message"),
            }
    except Exception as exc:
        return {"has_token": True, "bot_username": bot_username or None, "error": str(exc)}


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


async def answer_telegram_callback(
    callback_query_id: str,
    text: str,
    settings: Settings,
    override_token: str | None = None,
) -> None:
    """Acknowledge a Telegram inline button press immediately so spinner stops."""
    token = get_effective_telegram_token(settings, override_token)
    if not token or not callback_query_id:
        return
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            await client.post(
                f"https://api.telegram.org/bot{token}/answerCallbackQuery",
                json={"callback_query_id": callback_query_id, "text": text[:200]},
            )
    except Exception:
        pass


async def send_telegram_message(
    chat_id: int | str,
    text: str,
    settings: Settings,
    override_token: str | None = None,
    reply_markup: dict[str, object] | None = None,
) -> bool:
    """Send a Telegram message using Bot API, falling back to plain text if reply_markup is rejected."""
    token = get_effective_telegram_token(settings, override_token)
    if not token:
        logger.warning("Cannot send Telegram reply to %s: bot token is empty", chat_id)
        return False

    payload: dict[str, object] = {"chat_id": chat_id, "text": text[:4096]}
    if reply_markup is not None:
        payload["reply_markup"] = reply_markup

    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(
                f"https://api.telegram.org/bot{token}/sendMessage",
                json=payload,
            )
            if resp.is_success:
                return True

            logger.warning(
                "Telegram sendMessage (%s) failed: %s", resp.status_code, resp.text[:300]
            )
            # Retry once without reply_markup in case Telegram rejected keyboard payload
            if reply_markup is not None:
                plain_resp = await client.post(
                    f"https://api.telegram.org/bot{token}/sendMessage",
                    json={"chat_id": chat_id, "text": text[:4096]},
                )
                return plain_resp.is_success
            return False
    except Exception as exc:
        logger.warning("Telegram sendMessage exception: %s", exc)
        return False
