"""Shared Telegram Bot API client helpers with webhook token & bot username discovery."""

import httpx

from app.core.config import Settings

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
    """Cache the latest bot token passed via Telegram webhook URL as fallback when env var is unset."""
    global _RUNTIME_TELEGRAM_TOKEN
    clean = (token or "").strip()
    if clean and ":" in clean:
        _RUNTIME_TELEGRAM_TOKEN = clean


def get_effective_telegram_token(settings: Settings, override_token: str | None = None) -> str:
    """Return configured TELEGRAM_BOT_TOKEN, explicit override, or cached webhook token."""
    return (override_token or settings.telegram_bot_token or _RUNTIME_TELEGRAM_TOKEN).strip()


def get_effective_telegram_username(settings: Settings) -> str:
    """Return configured or auto-discovered Telegram bot username (without leading @)."""
    return (settings.telegram_bot_username or _RUNTIME_TELEGRAM_USERNAME).strip().lstrip("@")


async def ensure_telegram_bot_metadata(
    settings: Settings,
    override_token: str | None = None,
) -> str:
    """Discover bot @username via getMe and register slash commands via setMyCommands once."""
    global _RUNTIME_TELEGRAM_USERNAME, _COMMANDS_CONFIGURED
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
