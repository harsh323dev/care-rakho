"""Concrete 4-Stage Elderly Circle-of-Care Reminder & Escalation Engine.

Timeline per due DoseEvent:
- Stage 1 (T - 15 min): Early Telegram/WhatsApp pre-reminder asking if dose is taken/ready.
- Stage 2 (T = 0 min): Main website platform alert + 2nd bot reminder.
- Stage 3 (T + 30 min OR 2+ unanswered reminders): Automated patient voice call + urgent bot nudge.
- Stage 4 (T + 45-60 min OR 3+ unanswered reminders): Urgent CareCircle alert + direct Telegram message
  telling connected caretakers to call the elderly patient and clarify.
"""

import re
from datetime import UTC, date, datetime, time, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import record_audit_log
from app.core.config import Settings
from app.core.telegram_client import send_telegram_message
from app.db.models import (
    AppSetting,
    CareProfile,
    ChannelEvent,
    ChannelLink,
    DoseEvent,
    MedicationRegimen,
    SafetyAlert,
)

IST = timezone(timedelta(hours=5, minutes=30))

STAGE_OFFSETS = (
    ("caretaker_call_60m", 60),
    ("auto_call_30m", 30),
    ("platform_due", 0),
    ("pre_15m", -15),
)


def parse_dose_due_minutes(time_label: str, slot_label: str) -> int:
    """Convert '08:30 AM' or slot label into minutes since midnight (0-1439)."""
    m = re.match(r"^\s*(\d{1,2}):(\d{2})\s*(AM|PM)\s*$", time_label or "", re.IGNORECASE)
    if m:
        hh = int(m.group(1))
        mm = int(m.group(2))
        ampm = m.group(3).upper()
        if ampm == "PM" and hh != 12:
            hh += 12
        if ampm == "AM" and hh == 12:
            hh = 0
        return hh * 60 + mm
    slot = (slot_label or "").lower()
    if "morning" in slot:
        return 8 * 60
    if "afternoon" in slot:
        return 13 * 60 + 30
    return 21 * 60


def dose_inline_keyboard(frontend_url: str) -> dict[str, object]:
    """Elderly-friendly 1-tap inline buttons attached to bot dose reminders."""
    base = frontend_url.rstrip("/")
    return {
        "inline_keyboard": [
            [
                {"text": "✅ Haan, Dawai Le Li", "callback_data": "dose:confirm"},
                {"text": "✕ Abhi Nahi / Skip", "callback_data": "dose:miss"},
            ],
            [
                {"text": "💊 Aaj Ki Dawai?", "callback_data": "cmd:meds"},
                {"text": "💛 Family Story", "callback_data": "cmd:moment_prompt"},
            ],
            [{"text": "🌐 CareRakho Website Kholein", "url": base}],
        ]
    }


def caretaker_inline_keyboard(care_profile_id: str, frontend_url: str) -> dict[str, object]:
    """1-tap buttons for caretakers to confirm after calling their parent."""
    base = frontend_url.rstrip("/")
    return {
        "inline_keyboard": [
            [
                {"text": "✅ Spoke — Confirmed Taken", "callback_data": f"cg_confirm:{care_profile_id}"},
                {"text": "⚠️ Spoke — Missed", "callback_data": f"cg_miss:{care_profile_id}"},
            ],
            [{"text": "🌐 Open CareCircle Dashboard", "url": f"{base}/?tab=family"}],
        ]
    }


async def _stage_already_ran(db: AsyncSession, today_str: str, dose_id: str, stage: str) -> bool:
    row = await db.get(AppSetting, f"esc:{today_str}:{dose_id}:{stage}")
    return row is not None


async def _mark_stage_ran(db: AsyncSession, today_str: str, dose_id: str, stage: str) -> None:
    key = f"esc:{today_str}:{dose_id}:{stage}"
    if await db.get(AppSetting, key) is None:
        db.add(AppSetting(key=key, value=datetime.now(UTC).isoformat(), updated_at=datetime.now(UTC)))


async def _send_to_profile_telegram(
    db: AsyncSession,
    care_profile_id: str,
    text: str,
    settings: Settings,
    reply_markup: dict[str, object] | None = None,
) -> bool:
    links = list(
        (
            await db.scalars(
                select(ChannelLink).where(
                    ChannelLink.care_profile_id == care_profile_id,
                    ChannelLink.channel == "telegram",
                )
            )
        ).all()
    )
    sent_any = False
    for lk in links:
        chat_id = lk.sender_handle.replace("tg:", "").strip()
        if chat_id.isdigit() and await send_telegram_message(
            chat_id, text, settings, reply_markup=reply_markup
        ):
            sent_any = True
    return sent_any


async def execute_escalation_stage(
    db: AsyncSession,
    *,
    profile: CareProfile,
    pending_doses: list[DoseEvent],
    med_summary: str,
    stage: str,
    settings: Settings,
    actor_user_id: str,
    preferred_channel: str = "telegram",
    twiml_callback=None,
) -> dict[str, object]:
    """Execute one concrete reminder/escalation stage and persist events & alerts."""
    app_url = settings.frontend_public_url.rstrip("/")
    for dose in pending_doses:
        await _mark_stage_ran(db, dose.scheduled_date.isoformat(), dose.id, stage)

    if stage == "pre_15m":
        msg = (
            f"🇮🇳 हिन्दी:\n"
            f"⏰ 15 मिनट पहले अलर्ट — नमस्ते {profile.display_name} जी! 15 मिनट में आपकी दवाई ({med_summary}) का समय हो रहा है। कृपया दवाई लेकर 'हाँ, दवाई ले ली' दबाएँ।\n\n"
            f"🇬🇧 English:\n"
            f"15-Min Pre-Reminder for {profile.display_name}: {med_summary} is due in 15 minutes. Tap a button below once ready or taken:"
        )
        await _send_to_profile_telegram(
            db, profile.id, msg, settings, reply_markup=dose_inline_keyboard(app_url)
        )
        ev = ChannelEvent(
            care_profile_id=profile.id,
            channel=preferred_channel,
            direction="outbound",
            message_type="reminder",
            sender_handle="CareRakho Bot (-15m Pre-Alert)",
            inbound_text="",
            intent="pre_reminder_15m",
            response_text=msg,
            escalation_level=1,
            status="awaiting_reply",
        )
        db.add(ev)
        await db.flush()
        await record_audit_log(
            db,
            actor_user_id=actor_user_id,
            care_profile_id=profile.id,
            action="reminder_stage_1_pre_15m",
            resource_type="channel_event",
            resource_id=ev.id,
            details={"meds": med_summary},
        )
        return {"stage": stage, "escalation_level": 1, "message": msg}

    if stage == "platform_due":
        msg = (
            f"🇮🇳 हिन्दी:\n"
            f"🔔 दवाई का समय — नमस्ते {profile.display_name} जी, आपकी दवाई ({med_summary}) का समय हो गया है और अभी कन्फ़र्म नहीं हुई है।\n\n"
            f"🇬🇧 English:\n"
            f"Dose Time Alert: {med_summary} is due now on the CareRakho website & bot. Please confirm intake:"
        )
        await _send_to_profile_telegram(
            db, profile.id, msg, settings, reply_markup=dose_inline_keyboard(app_url)
        )
        db.add(
            ChannelEvent(
                care_profile_id=profile.id,
                channel=preferred_channel,
                direction="outbound",
                message_type="reminder",
                sender_handle="CareRakho Platform & Bot",
                inbound_text="",
                intent="platform_due_reminder",
                response_text=msg,
                escalation_level=1,
                status="awaiting_reply",
            )
        )
        db.add(
            SafetyAlert(
                care_profile_id=profile.id,
                alert_type="missed_dose",
                severity="warning",
                title=f"Reminder Active: {med_summary}",
                message_en=f"Scheduled dose due now ({med_summary}). Tap 'Taken' to confirm.",
                message_hi=f"Abhi ki dawai ({med_summary}) confirm karna baaki hai — kripya 'Haan, Le Li' dabayein.",
                source_citation="CareRakho Stage-2 Platform Reminder",
            )
        )
        return {"stage": stage, "escalation_level": 1, "message": msg}

    if stage == "auto_call_30m":
        call_script = (
            f"Namaste {profile.display_name} ji! CareRakho se aapki 30-minute follow-up call hai. "
            f"Pehle reminders par jawab nahi aaya. Kripya {med_summary} lekar Telegram ya CareRakho website par turant confirm karein."
        )
        live_called = False
        if twiml_callback is not None:
            live_called = await twiml_callback(profile.emergency_contact, call_script, settings)
        await _send_to_profile_telegram(
            db,
            profile.id,
            f"📞 Urgent Call Triggered (30m Unanswered):\n{call_script}",
            settings,
            reply_markup=dose_inline_keyboard(app_url),
        )
        call_ev = ChannelEvent(
            care_profile_id=profile.id,
            channel="voice_call",
            direction="outbound",
            message_type="call_escalation",
            sender_handle="CareRakho 30m Auto-Caller",
            inbound_text="No reply after 30 minutes / repeated reminders",
            intent="auto_call_30m",
            response_text=call_script,
            escalation_level=2,
            status="delivered" if live_called else "escalated_call",
        )
        db.add(call_ev)
        await db.flush()
        await record_audit_log(
            db,
            actor_user_id=actor_user_id,
            care_profile_id=profile.id,
            action="reminder_stage_3_auto_call_30m",
            resource_type="channel_event",
            resource_id=call_ev.id,
            details={"meds": med_summary, "live_twilio": live_called},
        )
        return {
            "stage": stage,
            "escalation_level": 2,
            "message": call_script,
            "call_script": call_script,
            "live_twilio_placed": live_called,
        }

    # Stage 4: caretaker_call_60m -> Notify ALL active CareCircle caregivers & saved phones via Bot Middleman!
    from app.modules.carecircle.connect import deliver_message_via_bot_middleman

    caretaker_msg_en = (
        f"Caretaker Attention Needed ({profile.display_name}): 30–60 minutes passed across repeated reminders "
        f"and {profile.display_name} has not updated {med_summary}. Please call {profile.emergency_contact} to clarify."
    )
    caretaker_msg_hi = (
        f"🚨 केयरटेकर ध्यान दें ({profile.display_name}): 30–60 मिनट और कई रिमाइंडर के बाद भी "
        f"{profile.display_name} ने {med_summary} कन्फ़र्म नहीं किया है। कृपया {profile.emergency_contact} पर कॉल करके पुष्टि करें।"
    )
    caretaker_msg = f"🇮🇳 हिन्दी:\n{caretaker_msg_hi}\n\n🇬🇧 English:\n{caretaker_msg_en}"

    delivery = await deliver_message_via_bot_middleman(
        db,
        profile=profile,
        text_msg=caretaker_msg,
        settings=settings,
        reply_markup=caretaker_inline_keyboard(profile.id, app_url),
    )
    caretakers_pinged = int(delivery.get("telegram_sent") or 0)

    db.add(
        ChannelEvent(
            care_profile_id=profile.id,
            channel="telegram",
            direction="outbound",
            message_type="call_escalation",
            sender_handle="CareCircle Escalation",
            inbound_text="30-60 min unanswered across repeated reminders",
            intent="caretaker_call_60m",
            response_text=caretaker_msg,
            escalation_level=3,
            status="escalated_call",
        )
    )
    alert = SafetyAlert(
        care_profile_id=profile.id,
        alert_type="missed_dose",
        severity="urgent",
        title=f"Caretaker Call Needed: {profile.display_name} No Response (30-60m)",
        message_en=caretaker_msg_en,
        message_hi=caretaker_msg_hi,
        source_citation="CareRakho Stage-4 Caretaker Escalation",
    )
    db.add(alert)
    await db.flush()
    await record_audit_log(
        db,
        actor_user_id=actor_user_id,
        care_profile_id=profile.id,
        action="reminder_stage_4_caretaker_escalation",
        resource_type="safety_alert",
        resource_id=alert.id,
        details={"caretakers_pinged_telegram": caretakers_pinged, "meds": med_summary},
    )
    return {
        "stage": stage,
        "escalation_level": 3,
        "message": caretaker_msg,
        "caretakers_pinged_telegram": caretakers_pinged,
    }


def pending_doses_on(day: date):
    return select(DoseEvent).where(
        DoseEvent.scheduled_date == day,
        DoseEvent.status.in_(["scheduled", "unconfirmed_intake"]),
    )


async def next_escalation_check(db: AsyncSession, now: datetime) -> datetime:
    """Find the next outstanding stage, with an hourly refresh for external writes."""
    day = now.date()
    midnight = datetime.combine(day, time.min, tzinfo=IST)
    next_check = min(now + timedelta(hours=1), midnight + timedelta(days=1))
    doses = (await db.scalars(pending_doses_on(day))).all()
    if not doses:
        return next_check

    prefix = f"esc:{day.isoformat()}:"
    completed = set(
        (await db.scalars(select(AppSetting.key).where(AppSetting.key.startswith(prefix)))).all()
    )
    next_minute = now.replace(second=0, microsecond=0) + timedelta(minutes=1)
    for dose in doses:
        due = midnight + timedelta(
            minutes=parse_dose_due_minutes(dose.scheduled_time_label, dose.slot_label)
        )
        for stage, offset in STAGE_OFFSETS:
            if f"{prefix}{dose.id}:{stage}" in completed or (offset < 0 and now >= due):
                continue
            # An overdue stage may remain after catch-up advanced a more urgent stage.
            eligible_at = due + timedelta(minutes=offset)
            next_check = min(next_check, max(next_minute, eligible_at))
    return next_check


async def evaluate_due_escalations(
    db: AsyncSession,
    settings: Settings,
    *,
    care_profile_id: str | None = None,
    now_ist: datetime | None = None,
    twiml_callback=None,
) -> list[dict[str, object]]:
    """Advance any pending doses through 15m-before -> due -> +30m call -> +60m caretaker stages."""
    current = now_ist or datetime.now(IST)
    now_minutes = current.hour * 60 + current.minute
    today = current.date()
    today_str = today.isoformat()

    dose_stmt = pending_doses_on(today)
    if care_profile_id:
        dose_stmt = dose_stmt.where(DoseEvent.care_profile_id == care_profile_id)
    doses = list((await db.scalars(dose_stmt)).all())
    if not doses:
        return []

    by_profile: dict[str, list[DoseEvent]] = {}
    for d in doses:
        by_profile.setdefault(d.care_profile_id, []).append(d)

    actions_taken: list[dict[str, object]] = []
    for pid, pdoses in by_profile.items():
        profile = await db.get(CareProfile, pid)
        if profile is None:
            continue
        reg_ids = [d.regimen_id for d in pdoses]
        regs = list(
            (await db.scalars(select(MedicationRegimen).where(MedicationRegimen.id.in_(reg_ids)))).all()
        )
        reg_map = {r.id: r for r in regs}

        for dose in pdoses:
            due_min = parse_dose_due_minutes(dose.scheduled_time_label, dose.slot_label)
            delta = now_minutes - due_min  # negative = before due time
            med_label = (
                f"{reg_map[dose.regimen_id].brand_name} ({dose.scheduled_time_label})"
                if dose.regimen_id in reg_map
                else dose.slot_label
            )
            stage_to_run: str | None = None
            for stage, offset in STAGE_OFFSETS:
                if delta < offset or (offset < 0 and delta >= 0):
                    continue
                if not await _stage_already_ran(db, today_str, dose.id, stage):
                    stage_to_run = stage
                    break

            if stage_to_run:
                res = await execute_escalation_stage(
                    db,
                    profile=profile,
                    pending_doses=[dose],
                    med_summary=med_label,
                    stage=stage_to_run,
                    settings=settings,
                    actor_user_id=profile.owner_user_id,
                    twiml_callback=twiml_callback,
                )
                actions_taken.append({"care_profile_id": pid, "dose_id": dose.id, **res})

    if actions_taken:
        await db.commit()
    return actions_taken
