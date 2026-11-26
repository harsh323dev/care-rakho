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
    demo_auto_seed: bool = True
    app_secret_key: str = "carerakho-open-source-local-dev-signing-key"

    # Optional AI provider keys (never required for boot or core safety features)
    groq_api_key: str = ""
    gemini_api_key: str = ""
    ollama_base_url: str = ""
    ollama_model: str = "qwen2.5:7b"

    def upload_path(self) -> Path:
        """Ensure and return the local upload storage directory."""
        path = Path(self.upload_dir)
        path.mkdir(parents=True, exist_ok=True)
        return path

    def ai_capabilities(self) -> dict[str, object]:
        """Describe active Dual-Mode AI capabilities without exposing secret values."""
        groq_ready = bool(self.groq_api_key.strip())
        gemini_ready = bool(self.gemini_api_key.strip())
        ollama_ready = bool(self.ollama_base_url.strip())

        if groq_ready or gemini_ready:
            mode = "cloud_enhanced"
        elif ollama_ready:
            mode = "local_ollama"
        else:
            mode = "local_safe_mode"

        if groq_ready and gemini_ready:
            rx_vision_label = "Groq Vision (Qwen3.8) + Gemini 3.8 Flash"
        elif groq_ready:
            rx_vision_label = "Groq Vision (Qwen3.8)"
        elif gemini_ready:
            rx_vision_label = "Gemini 3.8 Flash Vision"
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
        }


@lru_cache
def get_settings() -> Settings:
    """Return cached application settings instance."""
    return Settings()
