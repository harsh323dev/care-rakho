"""Async SQLAlchemy database engine, session factory, and initialization."""

from collections.abc import AsyncGenerator
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase

from app.core.config import get_settings


class Base(DeclarativeBase):
    """Base declarative class for all CareRakho ORM models."""


def normalize_async_db_url(raw_url: str) -> tuple[str, dict[str, object]]:
    """Normalize Neon/Render Postgres URLs for asyncpg (stripping unsupported sslmode params)."""
    if raw_url.startswith("sqlite"):
        return raw_url, {"check_same_thread": False}

    url = raw_url
    if url.startswith("postgres://"):
        url = "postgresql+asyncpg://" + url[len("postgres://") :]
    elif url.startswith("postgresql://"):
        url = "postgresql+asyncpg://" + url[len("postgresql://") :]

    parsed = urlparse(url)
    query_items = dict(parse_qsl(parsed.query))
    needs_ssl = (
        query_items.pop("sslmode", "").lower() in {"require", "verify-ca", "verify-full"}
        or "neon.tech" in (parsed.hostname or "")
    )
    query_items.pop("channel_binding", None)

    cleaned_url = urlunparse(parsed._replace(query=urlencode(query_items)))
    connect_args: dict[str, object] = {"ssl": True} if needs_ssl else {}
    return cleaned_url, connect_args


settings = get_settings()
db_url, connect_args = normalize_async_db_url(settings.database_url)

engine_kwargs: dict[str, object] = {
    "echo": False,
    "pool_pre_ping": True,
    "connect_args": connect_args,
}
if not db_url.startswith("sqlite"):
    engine_kwargs["pool_recycle"] = 240

engine = create_async_engine(db_url, **engine_kwargs)

AsyncSessionLocal = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
)


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    """Yield an async database session per request."""
    async with AsyncSessionLocal() as session:
        yield session


async def init_db() -> None:
    """Create database tables if they do not yet exist and apply lightweight column widens."""
    # Import models so SQLAlchemy registers all metadata tables before create_all.
    import app.db.models  # noqa: F401

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        if conn.dialect.name == "postgresql":
            # Existing Neon deployments created users.phone_masked as VARCHAR(32); widen idempotently.
            await conn.execute(
                text("ALTER TABLE users ALTER COLUMN phone_masked TYPE VARCHAR(160)")
            )
