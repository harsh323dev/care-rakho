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

        return {
            "mode": mode,
            "groq_stt_enabled": groq_ready,
            "gemini_vision_enabled": gemini_ready,
            "ollama_enabled": ollama_ready,
            "stt_label": (
                "Groq Whisper (Hindi/Hinglish)"
                if groq_ready
                else "Local Safe Mode (Browser Speech + Sample Voice Clips)"
            ),
            "rx_vision_label": (
                "Gemini Flash Vision (Synthetic Demo)"
                if gemini_ready
                else (
                    f"Local Ollama ({self.ollama_model})"
                    if ollama_ready
                    else "Key Not Set — Sample Rx & Manual Verification Active"
                )
            ),
        }


@lru_cache
def get_settings() -> Settings:
    """Return cached application settings instance."""
    return Settings()
