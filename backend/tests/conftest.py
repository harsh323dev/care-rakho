"""Pytest fixtures for isolated async FastAPI and database integration tests."""

import sys
from collections.abc import AsyncGenerator
from pathlib import Path

import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

# Ensure backend/ is on sys.path when pytest runs from repository or backend root.
BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.core.config import Settings, get_settings  # noqa: E402
from app.core.database import Base, get_db  # noqa: E402
from app.core.security import rate_limiter  # noqa: E402
from app.db.seed import seed_demo_data  # noqa: E402
from app.main import create_app  # noqa: E402


@pytest_asyncio.fixture()
async def api_client(tmp_path: Path) -> AsyncGenerator[AsyncClient, None]:
    """Yield an AsyncClient backed by a fresh seeded temporary SQLite database."""
    rate_limiter.reset()
    db_file = tmp_path / "test_carerakho.db"
    upload_dir = tmp_path / "uploads"
    upload_dir.mkdir(parents=True, exist_ok=True)

    test_engine = create_async_engine(
        f"sqlite+aiosqlite:///{db_file.as_posix()}",
        connect_args={"check_same_thread": False},
    )
    TestSessionLocal = async_sessionmaker(
        bind=test_engine,
        class_=AsyncSession,
        expire_on_commit=False,
    )

    async with test_engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    async with TestSessionLocal() as session:
        await seed_demo_data(session)

    test_settings = Settings(
        database_url=f"sqlite+aiosqlite:///{db_file.as_posix()}",
        upload_dir=str(upload_dir),
        demo_auto_seed=False,
        groq_api_key="",
        gemini_api_key="",
        ollama_base_url="",
    )

    app = create_app()

    async def override_get_db() -> AsyncGenerator[AsyncSession, None]:
        async with TestSessionLocal() as session:
            yield session

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_settings] = lambda: test_settings

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        yield client

    await test_engine.dispose()
