"""Regression tests for idle compute and timely escalation worker wakeups."""

import asyncio
from contextlib import suppress
from datetime import datetime, timedelta

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.config import Settings
from app.core.database import Base
from app.db.models import AppSetting, DoseEvent
from app.modules.channels import scheduler
from app.modules.channels.escalation import IST, next_escalation_check


@pytest.fixture
async def sessions(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{(tmp_path / 'scheduler.db').as_posix()}")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    try:
        yield async_sessionmaker(engine)
    finally:
        await engine.dispose()


async def test_check_waits_until_needed_and_skips_completed_stages(sessions):
    now = datetime(2026, 12, 22, 7, tzinfo=IST)
    async with sessions() as session:
        assert await next_escalation_check(session, now) == now + timedelta(hours=1)
        session.add(
            DoseEvent(
                id="test-dose",
                scheduled_date=now.date(),
                scheduled_time_label="07:30 AM",
                slot_label="morning",
                regimen_id="test-regimen",
                care_profile_id="test-profile",
            )
        )
        await session.commit()
        assert await next_escalation_check(session, now) == now.replace(minute=15)

        session.add(AppSetting(key=f"esc:{now.date()}:test-dose:pre_15m", value="sent"))
        await session.commit()
        assert await next_escalation_check(session, now.replace(minute=15)) == now.replace(
            minute=30
        )
        assert await next_escalation_check(session, now.replace(minute=33)) == now.replace(
            minute=34
        )
        assert await next_escalation_check(session, now.replace(hour=23, minute=50)) == (
            now.replace(hour=23, minute=51)
        )


async def test_committed_dose_changes_wake_idle_worker(sessions, monkeypatch):
    checks = asyncio.Queue()

    async def record_check(*args, now_ist, **kwargs):
        checks.put_nowait(now_ist)

    monkeypatch.setattr(scheduler, "AsyncSessionLocal", sessions)
    monkeypatch.setattr(scheduler, "evaluate_due_escalations", record_check)
    worker = asyncio.create_task(scheduler.run_escalation_scheduler(Settings(), twiml_callback=None))
    try:
        now = await asyncio.wait_for(checks.get(), timeout=3)

        async with sessions() as session:
            dose = DoseEvent(
                scheduled_date=now.date(),
                scheduled_time_label="07:30 AM",
                slot_label="morning",
                regimen_id="test-regimen",
                care_profile_id="test-profile",
            )
            session.add(dose)
            await session.flush()
            assert checks.empty()
            await session.rollback()
            await session.commit()
            assert checks.empty()

            async with session.begin():
                async with session.begin_nested():
                    session.add(dose)
                assert checks.empty()
            await asyncio.wait_for(checks.get(), timeout=3)

            await session.refresh(dose)
            dose.scheduled_time_label = "07:00 AM"
            await session.commit()
            await asyncio.wait_for(checks.get(), timeout=3)
    finally:
        worker.cancel()
        with suppress(asyncio.CancelledError):
            await worker
