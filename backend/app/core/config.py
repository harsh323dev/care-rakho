"""Application configuration with zero-key safe defaults."""

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime settings loaded from environment variables with safe local defaults."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_name: str = "CareRakho"
    environment: str = "development"
    database_url: str = "sqlite+aiosqlite:///./carerakho_dev.db"
    upload_dir: str = "./data/uploads"
    demo_auto_seed: bool = False
    app_secret_key: str = "carerakho-open-source-local-dev-signing-key"
    frontend_public_url: str = "https://care-rakho.vercel.app"
    cors_origins: str = "http://localhost:3000,http://127.0.0.1:3000"
    trust_proxy_headers: bool = False
    redis_url: str = ""

    # Server-enforced initial rate limits (independent of feature flags)
    rate_limit_window_seconds: int = 60
    rate_limit_auth_max: int = 10
    rate_limit_demo_max: int = 30
    rate_limit_message_max: int = 20

    # Optional messaging & webhook verification secrets
    telegram_bot_token: str = ""
    telegram_bot_username: str = ""
    telegram_webhook_secret: str = ""
    whatsapp_token: str = ""
    whatsapp_phone_number_id: str = ""
    whatsapp_app_secret: str = ""
    whatsapp_verify_token: str = "carerakho-verify"
    twilio_account_sid: str = ""
    twilio_auth_token: str = ""
    twilio_from_number: str = ""

    def cors_allow_origins_list(self) -> list[str]:
        """Return explicit CORS origin allowlist (never wildcard '*' with credentials)."""
        origins = [o.strip() for o in self.cors_origins.split(",") if o.strip()]
        pub = self.frontend_public_url.strip().rstrip("/")
        if pub and pub not in origins:
            origins.append(pub)
        return origins or ["http://localhost:3000"]

    # Email delivery (Resend HTTPS API or standard SMTP for password reset codes)
    resend_api_key: str = ""
    mail_from: str = "CareRakho <onboarding@resend.dev>"
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_use_tls: bool = True

    # Optional AI provider keys (never required for boot or core safety features)
    groq_api_key: str = ""
    gemini_api_key: str = ""
    ollama_base_url: str = ""
    ollama_model: str = "gemma3:1b"

    # Flagsmith feature flags (optional — zero-key safe defaults apply without this)
    flagsmith_server_key: str = "AzqdETgWUj9MFmw77XHJg8"
    flagsmith_api_url: str = "https://edge.api.flagsmith.com/api/v1/"

    # Optional email delivery above; skip duplicate channel fields below

    def upload_path(self) -> Path:
        """Ensure and return the local upload storage directory."""
        path = Path(self.upload_dir)
        path.mkdir(parents=True, exist_ok=True)
        return path

    def email_provider_name(self) -> str:
        """Return active configured email delivery method without exposing secrets."""
        if self.resend_api_key.strip():
            return "resend"
        if self.smtp_host.strip() and self.smtp_user.strip() and self.smtp_password.strip():
            return "smtp"
        return "not_configured"

    def ai_capabilities(self) -> dict[str, object]:
        """Describe active Dual-Mode AI capabilities without exposing secret values."""
        groq_ready = bool(self.groq_api_key.strip())
        gemini_ready = bool(self.gemini_api_key.strip())
        ollama_ready = bool(self.ollama_base_url.strip())
        email_provider = self.email_provider_name()

        if groq_ready or gemini_ready:
            mode = "cloud_enhanced"
        elif ollama_ready:
            mode = "local_ollama"
        else:
            mode = "local_safe_mode"

        if groq_ready and gemini_ready:
            rx_vision_label = "Groq Vision (Llama 4) + Gemini 2.5 Flash"
        elif groq_ready:
            rx_vision_label = "Groq Vision (Llama 4 Maverick/Scout)"
        elif gemini_ready:
            rx_vision_label = "Gemini 2.5 Flash Vision"
        elif ollama_ready:
            rx_vision_label = f"Local Ollama ({self.ollama_model})"
        else:
            rx_vision_label = "Key Not Set — Sample Rx & Manual Verification Active"

        return {
            "mode": mode,
            "groq_stt_enabled": groq_ready,
            "gemini_vision_enabled": gemini_ready,
            "ollama_enabled": ollama_ready,
            "stt_label": (
                "Groq Whisper (Hindi/Hinglish)"
                if groq_ready
                else (
                    f"Local Ollama ({self.ollama_model}) + Browser Speech"
                    if ollama_ready
                    else "Local Safe Mode (Browser Speech + Sample Voice Clips)"
                )
            ),
            "rx_vision_label": rx_vision_label,
            "channels": {
                "telegram_live": bool(self.telegram_bot_token.strip()),
                "telegram_bot_username": self.telegram_bot_username.strip().lstrip("@"),
                "whatsapp_live": bool(self.whatsapp_token.strip() and self.whatsapp_phone_number_id.strip()),
                "voice_call_live": bool(
                    self.twilio_account_sid.strip()
                    and self.twilio_auth_token.strip()
                    and self.twilio_from_number.strip()
                ),
                "email_live": email_provider != "not_configured",
                "email_provider": email_provider,
                "mcp_enabled": True,
            },
        }


@lru_cache
def get_settings() -> Settings:
    """Return cached application settings instance."""
    return Settings()
