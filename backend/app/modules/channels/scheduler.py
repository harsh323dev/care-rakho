"""Wake the reminder worker for due stages and committed schedule changes."""

import asyncio
import logging
from datetime import datetime
from itertools import chain

from sqlalchemy import event, text
from sqlalchemy.orm import Session, SessionTransaction

from app.core.config import Settings
from app.core.database import AsyncSessionLocal
from app.db.models import DoseEvent
from app.modules.channels.escalation import IST, evaluate_due_escalations, next_escalation_check

logger = logging.getLogger(__name__)


async def run_escalation_scheduler(settings: Settings, *, twiml_callback) -> None:
    schedule_changed = asyncio.Event()
    change_key = "escalation_schedule_changed"

    def track_dose_changes(session: Session, *_: object) -> None:
        if any(isinstance(row, DoseEvent) for row in chain(session.new, session.dirty)):
            session.info[change_key] = True

    def wake_after_commit(session: Session) -> None:
        if not session.in_nested_transaction() and session.info.get(change_key):
            schedule_changed.set()

    def clear_changes(session: Session, transaction: SessionTransaction) -> None:
        if transaction.parent is None:
            session.info.pop(change_key, None)

    event.listen(Session, "before_flush", track_dose_changes)
    event.listen(Session, "after_commit", wake_after_commit)
    event.listen(Session, "after_transaction_end", clear_changes)
    retry_delay = 60
    try:
        while True:
            # Clear before reading so a commit during a scan triggers another pass.
            schedule_changed.clear()
            try:
                now = datetime.now(IST)
                async with AsyncSessionLocal() as session:
                    if session.get_bind().dialect.name == "postgresql":
                        # A rolling deploy can briefly run two workers. Hold the lock
                        # until the evaluator commits its stage markers or rolls back.
                        await session.execute(
                            text("SELECT pg_advisory_xact_lock(902194175, 1)")
                        )
                    await evaluate_due_escalations(
                        session, settings, now_ist=now, twiml_callback=twiml_callback
                    )
                    check_at = await next_escalation_check(session, now)
                delay = max(0, (check_at - datetime.now(IST)).total_seconds())
                retry_delay = 60
            except Exception as exc:
                delay = retry_delay
                retry_delay = min(retry_delay * 2, 900)
                logger.warning("Escalation check failed (%s); retry delay %ss", type(exc).__name__, delay)

            try:
                await asyncio.wait_for(schedule_changed.wait(), timeout=delay)
            except TimeoutError:
                continue
    finally:
        event.remove(Session, "before_flush", track_dose_changes)
        event.remove(Session, "after_commit", wake_after_commit)
        event.remove(Session, "after_transaction_end", clear_changes)
