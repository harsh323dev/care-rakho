"""CareRakho FastAPI application entrypoint with auto-init and synthetic demo seeding."""

import asyncio
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.database import AsyncSessionLocal, get_db, init_db
from app.core.telegram_client import (
    ensure_telegram_bot_metadata,
    get_effective_telegram_token,
    load_persisted_telegram_config,
    persist_telegram_username,
)
from app.db.seed import purge_demo_data, seed_demo_data
from app.modules.auth.router import router as auth_router
from app.modules.carecircle.router import router as carecircle_router
from app.modules.carememory.router import router as carememory_router
from app.modules.carerecovery.router import router as carerecovery_router
from app.modules.carerx.router import router as carerx_router
from app.modules.channels.escalation import evaluate_due_escalations
from app.modules.channels.router import _place_twilio_voice_call
from app.modules.channels.router import router as channels_router
from app.modules.clinic.router import router as clinic_router
from app.modules.demo.router import router as demo_router
from app.modules.flags.router import router as flags_router
from app.modules.voice.router import router as voice_router


@asynccontextmanager
async def lifespan(_: FastAPI):
    """Ensure DB tables, config, and 60s due-reminder escalation scheduler run cleanly."""
    settings = get_settings()
    settings.upload_path()
    await init_db()
    async with AsyncSessionLocal() as session:
        if settings.demo_auto_seed:
            await seed_demo_data(session)
        else:
            await purge_demo_data(session)
        await load_persisted_telegram_config(session)

    stop_event = asyncio.Event()

    async def _escalation_worker() -> None:
        while not stop_event.is_set():
            try:
                async with AsyncSessionLocal() as session:
                    await evaluate_due_escalations(
                        session,
                        settings,
                        twiml_callback=_place_twilio_voice_call,
                    )
            except Exception:
                pass
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=60.0)
            except TimeoutError:
                continue

    worker_task = asyncio.create_task(_escalation_worker())
    try:
        yield
    finally:
        stop_event.set()
        worker_task.cancel()
        try:
            await worker_task
        except asyncio.CancelledError:
            pass


def create_app() -> FastAPI:
    """Create and configure the CareRakho FastAPI modular monolith."""
    settings = get_settings()
    application = FastAPI(
        title="CareRakho API",
        version="0.1.0",
        description="Voice-first personal healthcare companion with deterministic CareSafe guardrails.",
        lifespan=lifespan,
    )

    application.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_allow_origins_list(),
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "X-CSRF-Token"],
    )

    @application.middleware("http")
    async def security_headers_middleware(request, call_next):
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault("Permissions-Policy", "camera=(), geolocation=()")
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data: blob:; media-src 'self' blob:; "
            "connect-src 'self' https://edge.api.flagsmith.com; "
            "object-src 'none'; base-uri 'self'; frame-ancestors 'none'",
        )
        return response

    application.include_router(auth_router)
    application.include_router(carecircle_router)
    application.include_router(carerecovery_router)
    application.include_router(carerx_router)
    application.include_router(voice_router)
    application.include_router(carememory_router)
    application.include_router(channels_router)
    application.include_router(clinic_router)
    application.include_router(demo_router)
    application.include_router(flags_router)

    @application.get("/healthz", tags=["system"])
    async def healthz() -> dict[str, str]:
        """Lightweight liveness check for Docker and cloud platforms."""
        return {"status": "ok", "service": "carerakho-backend"}

    @application.get("/api/v1/system/status", tags=["system"])
    async def system_status(db: AsyncSession = Depends(get_db)) -> dict[str, object]:
        """Expose non-secret Dual-Mode AI availability status."""
        bot_username = await ensure_telegram_bot_metadata(settings, db=db)
        ai = settings.ai_capabilities()
        channels = ai.get("channels")
        if isinstance(channels, dict):
            channels["telegram_live"] = bool(get_effective_telegram_token(settings))
            channels["telegram_bot_username"] = bot_username
        return {
            "app": settings.app_name,
            "environment": settings.environment,
            "ai": ai,
        }

    class BotUsernamePayload(BaseModel):
        bot_username: str

    @application.post("/api/v1/system/telegram-bot", tags=["system"])
    async def save_telegram_bot_username(
        payload: BotUsernamePayload,
        db: AsyncSession = Depends(get_db),
    ) -> dict[str, str]:
        """Save Telegram bot @username in PostgreSQL so direct t.me links always show in UI."""
        clean = payload.bot_username.strip().lstrip("@")
        if "t.me/" in clean:
            clean = clean.split("t.me/")[-1].split("?")[0].strip("/")
        if not clean or len(clean) < 3:
            raise HTTPException(status_code=400, detail="Enter a valid Telegram bot username (e.g. my_care_bot).")
        saved = await persist_telegram_username(db, clean)
        await db.commit()
        return {"telegram_bot_username": saved}

    return application


app = create_app()
