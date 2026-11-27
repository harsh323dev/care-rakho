"""Shared Telegram Bot API client helpers with webhook token fallback."""

import httpx

from app.core.config import Settings

_RUNTIME_TELEGRAM_TOKEN: str = ""


def remember_telegram_token(token: str | None) -> None:
    """Cache the latest bot token passed via Telegram webhook URL as fallback when env var is unset."""
    global _RUNTIME_TELEGRAM_TOKEN
    clean = (token or "").strip()
    if clean and ":" in clean:
        _RUNTIME_TELEGRAM_TOKEN = clean


def get_effective_telegram_token(settings: Settings, override_token: str | None = None) -> str:
    """Return configured TELEGRAM_BOT_TOKEN, explicit override, or cached webhook token."""
    return (override_token or settings.telegram_bot_token or _RUNTIME_TELEGRAM_TOKEN).strip()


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

    # Preserve order while deduplicating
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
) -> bool:
    """Send a Telegram message using Bot API if a token is available."""
    token = get_effective_telegram_token(settings, override_token)
    if not token:
        return False
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(
                f"https://api.telegram.org/bot{token}/sendMessage",
                json={"chat_id": chat_id, "text": text},
            )
            return resp.is_success
    except Exception:
        return False
