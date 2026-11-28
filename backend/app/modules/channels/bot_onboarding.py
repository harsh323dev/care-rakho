"""Bot-first onboarding gate, in-bot Caretaker & Rx setup, and Daily Brain/News/Joke handlers."""

import json
import re
from datetime import UTC, date, datetime
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import record_audit_log
from app.core.config import Settings
from app.core.telegram_client import (
    CARERAKHO_FULL_KEYBOARD,
    CARERAKHO_ONBOARDING_KEYBOARD,
    ensure_telegram_bot_metadata,
    get_effective_telegram_username,
)
from app.data.knowledge_base import lookup_pmbi_jan_aushadhi_note
from app.db.models import (
    AppSetting,
    CareCircle,
    CareCircleMembership,
    CareProfile,
    DoseEvent,
    MedicationRegimen,
    PatientAllergy,
    Prescription,
    User,
    UserCredential,
)
from app.modules.carecircle.connect import (
    build_multichannel_share_links,
    deliver_message_via_bot_middleman,
    digits_only,
    get_daily_connect_bundle,
    load_saved_caretakers,
    save_caretaker_contact,
)
from app.modules.carerx.adapters import parse_indian_schedule_shorthand
from app.modules.carerx.rules import calculate_course_quantity
from app.modules.caresafe.rules import (
    RegimenSafetyInput,
    evaluate_prescription_safety,
    normalize_medicine,
)

SLOT_DISPLAY = {
    "morning": "08:00 AM",
    "afternoon": "01:30 PM",
    "night": "09:00 PM",
    "sos": "As Needed",
}


def format_bilingual(hi_text: str, en_text: str) -> str:
    """Format bot messages with clearly separated Devanagari Hindi and English blocks."""
    hi_clean = (hi_text or "").strip()
    en_clean = (en_text or "").strip()
    if hi_clean and en_clean:
        return f"🇮🇳 हिन्दी:\n{hi_clean}\n\n🇬🇧 English:\n{en_clean}"
    return hi_clean or en_clean


def is_placeholder_display_name(name: str | None) -> bool:
    clean = (name or "").strip()
    return (
        not clean
        or clean.startswith("Patient (")
        or clean.startswith("@")
        or clean in {"CareRakho Friend", "New Friend", "Friend"}
    )


async def get_bot_setup_state(db: AsyncSession, profile: CareProfile) -> dict[str, object]:
    """Evaluate 3-step onboarding readiness: Details -> Caretaker -> Prescription/Medicines."""
    has_cred = (
        await db.scalar(
            select(UserCredential.id).where(UserCredential.user_id == profile.owner_user_id)
        )
    ) is not None
    details_row = await db.get(AppSetting, f"bot_details_done:{profile.id}")
    details_done = not is_placeholder_display_name(profile.display_name) and (
        has_cred or details_row is not None or profile.age != 65 or bool(profile.phone_masked if hasattr(profile, "phone_masked") else False)
    )
    # Require explicit confirmation if still default age=65 without web cred & without details_row
    if not has_cred and details_row is None and is_placeholder_display_name(profile.display_name):
        details_done = False

    memberships = list(
        (
            await db.scalars(
                select(CareCircleMembership).where(
                    CareCircleMembership.care_profile_id == profile.id,
                    CareCircleMembership.caregiver_user_id != profile.owner_user_id,
                    CareCircleMembership.status == "active",
                )
            )
        ).all()
    )
    saved_caretakers = await load_saved_caretakers(db, profile.id)
    caretaker_done = len(memberships) > 0 or len(saved_caretakers) > 0

    active_regs = list(
        (
            await db.scalars(
                select(MedicationRegimen.id).where(
                    MedicationRegimen.care_profile_id == profile.id,
                    MedicationRegimen.is_active.is_(True),
                )
            )
        ).all()
    )
    rx_done = len(active_regs) > 0
    setup_complete = bool(details_done and caretaker_done and rx_done)
    return {
        "details_done": details_done,
        "caretaker_done": caretaker_done,
        "rx_done": rx_done,
        "setup_complete": setup_complete,
        "caretaker_count": max(len(memberships), len(saved_caretakers)),
        "active_med_count": len(active_regs),
    }


def setup_inline_keyboard(state: dict[str, object]) -> dict[str, object]:
    """Return clickable inline buttons only for setup steps not yet completed."""
    rows: list[list[dict[str, str]]] = []
    if not state.get("details_done"):
        rows.append([{"text": "📝 1. मेरा विवरण भरें (Add Details)", "callback_data": "setup:details"}])
    if not state.get("caretaker_done"):
        rows.append([{"text": "👨‍👩‍👧 2. केयरटेकर जोड़ें (Add Caretaker)", "callback_data": "setup:caretaker"}])
    if not state.get("rx_done"):
        rows.append([{"text": "💊 3. दवाई / पर्चा जोड़ें (Add Medicine/Rx)", "callback_data": "setup:rx"}])
    if not rows:
        rows.append([{"text": "💊 आज की दवाई देखें (Today's Meds)", "callback_data": "cmd:meds"}])
    return {"inline_keyboard": rows}


def keyboard_for_setup(state: dict[str, object]) -> dict[str, object]:
    return CARERAKHO_FULL_KEYBOARD if state.get("setup_complete") else CARERAKHO_ONBOARDING_KEYBOARD


def render_setup_status_message(profile: CareProfile, state: dict[str, object]) -> str:
    d_mark = "✅" if state["details_done"] else "⏳"
    c_mark = "✅" if state["caretaker_done"] else "⏳"
    r_mark = "✅" if state["rx_done"] else "⏳"
    hi = (
        f"नमस्ते {profile.display_name} जी! आपका 3-कदम सेटअप:\n"
        f"{d_mark} 1. आपका विवरण (नाम व उम्र: {profile.age})\n"
        f"{c_mark} 2. केयरटेकर / परिवार सदस्य ({state['caretaker_count']} जुड़े)\n"
        f"{r_mark} 3. दवाई / पर्चा ({state['active_med_count']} सक्रिय दवाइयाँ)\n\n"
        + (
            "🎉 बधाई हो! तीनों कदम पूरे हैं — अब नीचे सभी दैनिक बटन खुल गए हैं।"
            if state["setup_complete"]
            else "👇 कृपया पहले बचे हुए कदम पूरे करें, तभी दवाई पूछने, कहानी और गेम के विकल्प खुलेंगे।"
        )
    )
    en = (
        f"3-Step Setup for {profile.display_name}:\n"
        f"{d_mark} 1. Profile Details (Age: {profile.age})\n"
        f"{c_mark} 2. Caretaker / Family Contact ({state['caretaker_count']} saved)\n"
        f"{r_mark} 3. Prescription / Medicines ({state['active_med_count']} active)\n\n"
        + (
            "All steps complete! Your full daily CareRakho menu is now unlocked."
            if state["setup_complete"]
            else "Please finish the remaining setup steps first using the buttons below."
        )
    )
    return format_bilingual(hi, en)


async def set_bot_step(db: AsyncSession, sender: str, step: str | None) -> None:
    key = f"bot_step:{sender}"
    row = await db.get(AppSetting, key)
    if not step:
        if row is not None:
            await db.delete(row)
        return
    if row is None:
        db.add(AppSetting(key=key, value=step, updated_at=datetime.now(UTC)))
    else:
        row.value = step
        row.updated_at = datetime.now(UTC)


async def get_bot_step(db: AsyncSession, sender: str) -> str:
    row = await db.get(AppSetting, f"bot_step:{sender}")
    return row.value.strip() if row and row.value else ""


async def apply_bot_details_step(
    db: AsyncSession,
    *,
    profile: CareProfile,
    owner: User | None,
    raw_text: str,
) -> tuple[bool, str]:
    """Parse 'Ramesh Sharma, 68, +919876543210' in chat and mark Step 1 complete."""
    parts = [p.strip() for p in re.split(r"[,|\n]+", raw_text.strip()) if p.strip()]
    phone_digits = ""
    age_val: int | None = None
    name_parts: list[str] = []

    for token in parts:
        only_digits = digits_only(token)
        if len(only_digits) >= 8:
            phone_digits = token.strip()
        elif only_digits and 1 <= int(only_digits) <= 120 and len(only_digits) <= 3:
            age_val = int(only_digits)
        else:
            # Also extract trailing age inside single segment like "Ramesh 68"
            m = re.match(r"^(.+?)\s+(\d{1,3})$", token)
            if m and 1 <= int(m.group(2)) <= 120 and age_val is None:
                name_parts.append(m.group(1).strip())
                age_val = int(m.group(2))
            else:
                name_parts.append(token)

    clean_name = " ".join(name_parts).strip()[:120]
    if not clean_name or len(clean_name) < 2:
        return False, format_bilingual(
            "कृपया अपना नाम और उम्र इस तरह भेजें: रमेश शर्मा, 68, +919876543210",
            "Please send your Name, Age & optional Phone like: Ramesh Sharma, 68, +919876543210",
        )

    profile.display_name = clean_name
    if age_val is not None:
        profile.age = age_val
    if phone_digits:
        profile.emergency_contact = phone_digits[:64]
    if owner is not None:
        owner.display_name = clean_name
        if phone_digits:
            owner.phone_masked = phone_digits[:160]

    row = await db.get(AppSetting, f"bot_details_done:{profile.id}")
    if row is None:
        db.add(AppSetting(key=f"bot_details_done:{profile.id}", value=datetime.now(UTC).isoformat(), updated_at=datetime.now(UTC)))
    await db.commit()
    return True, ""


async def apply_bot_caretaker_step(
    db: AsyncSession,
    *,
    profile: CareProfile,
    owner_id: str,
    raw_text: str,
    settings: Settings,
) -> tuple[bool, str, dict[str, object] | None]:
    """Parse 'Priya, Daughter, +919876543210' (or @username / email) & notify via Bot Middleman."""
    tokens = [t.strip() for t in re.split(r"[,|\n]+", raw_text.strip()) if t.strip()]
    phone = ""
    tg_user = ""
    email = ""
    text_labels: list[str] = []

    for tok in tokens:
        if "@" in tok and "." in tok.split("@", 1)[-1]:
            email = tok.lower()
        elif tok.startswith("@"):
            tg_user = tok.lstrip("@").lower()
        elif len(digits_only(tok)) >= 8:
            phone = tok
        else:
            text_labels.append(tok)

    if not phone and not tg_user and not email:
        return (
            False,
            format_bilingual(
                "कृपया केयरटेकर का नाम और फ़ोन/WhatsApp नंबर (या @username / email) भेजें।\nउदाहरण: Priya, Daughter, +919876543210",
                "Please include a Caretaker phone/WhatsApp number, @username, or email.\nExample: Priya, Daughter, +919876543210",
            ),
            None,
        )

    cg_name = text_labels[0] if text_labels else (phone or f"@{tg_user}" or email)
    rel = text_labels[1] if len(text_labels) > 1 else "Family Caregiver"
    await save_caretaker_contact(
        db,
        profile.id,
        name=cg_name,
        relationship=rel,
        phone_number=phone,
        telegram_username=tg_user,
        email=email,
    )

    # Link immediately if registered or Telegram user exists
    linked_user: User | None = None
    if email:
        cred = await db.scalar(select(UserCredential).where(UserCredential.email == email))
        if cred is not None:
            linked_user = await db.get(User, cred.user_id)
    if linked_user is None and tg_user:
        from app.db.models import ChannelLink

        lk = await db.scalar(
            select(ChannelLink).where(ChannelLink.channel == "telegram", ChannelLink.external_username == tg_user)
        )
        if lk is not None:
            linked_user = await db.get(User, lk.user_id)

    if linked_user is not None and linked_user.id != owner_id:
        existing_mem = await db.scalar(
            select(CareCircleMembership).where(
                CareCircleMembership.care_profile_id == profile.id,
                CareCircleMembership.caregiver_user_id == linked_user.id,
            )
        )
        if existing_mem is None:
            circle = await db.scalar(select(CareCircle).order_by(CareCircle.created_at))
            if circle is None:
                circle = CareCircle(name="CareCircle")
                db.add(circle)
                await db.flush()
            db.add(
                CareCircleMembership(
                    circle_id=circle.id,
                    care_profile_id=profile.id,
                    caregiver_user_id=linked_user.id,
                    relationship_label=rel,
                    can_view_adherence=True,
                    can_receive_alerts=True,
                    can_verify_rx=True,
                    can_view_documents=False,
                    status="active",
                )
            )
    await db.commit()

    bot_username = await ensure_telegram_bot_metadata(settings, db=db) or get_effective_telegram_username(settings)
    nudge_msg = (
        f"💚 CareRakho Bot Invite: {profile.display_name} ने आपको अपना केयरटेकर ({rel}) जोड़ा है! "
        f"दवाई रिमाइंडर व परिवार अपडेट पाने के लिए CareRakho से जुड़ें।"
    )
    delivery = await deliver_message_via_bot_middleman(
        db, profile=profile, text_msg=nudge_msg, settings=settings
    )
    share_links = build_multichannel_share_links(
        message_text=nudge_msg,
        phone_number=phone,
        email=email,
        bot_username=bot_username,
        join_slug=profile.slug,
    )

    inline_buttons: list[list[dict[str, str]]] = [
        [{"text": "💬 WhatsApp से केयरटेकर को भेजें", "url": share_links["whatsapp_url"]}],
    ]
    if share_links.get("bot_join_link"):
        inline_buttons.append(
            [{"text": "✈️ Telegram बॉट से जोड़ें (Caretaker Join)", "url": share_links["telegram_share_url"]}]
        )

    hi_done = (
        f"✅ केयरटेकर '{cg_name}' ({rel}) सफलतापूर्वक जुड़ गए हैं!"
        + (" बॉट द्वारा तुरंत सूचना भेज दी गई है।" if int(delivery.get("telegram_sent") or 0) > 0 else " नीचे बटन से उन्हें WhatsApp या Telegram लिंक भेज दें।")
    )
    en_done = (
        f"Caretaker '{cg_name}' ({rel}) saved! "
        + ("Direct bot alert delivered." if int(delivery.get("telegram_sent") or 0) > 0 else "Use the buttons below to connect them via WhatsApp or Telegram Bot.")
    )
    return True, format_bilingual(hi_done, en_done), {"inline_keyboard": inline_buttons}


async def apply_bot_quick_medicine_step(
    db: AsyncSession,
    *,
    profile: CareProfile,
    actor_user_id: str,
    raw_text: str,
) -> tuple[bool, str]:
    """Parse typed medicine shorthand like 'Dolo 650 1-0-1 After food 5 days' directly in bot."""
    clean = raw_text.strip()
    if len(clean) < 2:
        return False, format_bilingual("कृपया दवाई का नाम लिखें या पर्ची की फ़ोटो भेजें।", "Enter medicine name or send Rx photo.")

    brand_head = re.split(
        r"\b\d+(?:\.\d+)?\s*(?:mg|mcg|g|ml)\b|1-[01]-[01]|\b(?:od|bd|tds|hs|sos|before|after|for|x)\b",
        re.sub(r"^(?:tab\.?|cap\.?|syp\.?)\s*", "", clean, flags=re.IGNORECASE),
        flags=re.IGNORECASE,
    )[0].strip() or clean
    hit = normalize_medicine(brand_head)
    brand_name = hit.canonical_brand if hit else brand_head[:100]
    salts = list(hit.salts) if hit else [brand_name.lower()]

    allergies = list(
        (await db.scalars(select(PatientAllergy).where(PatientAllergy.care_profile_id == profile.id))).all()
    )
    findings = evaluate_prescription_safety(
        [RegimenSafetyInput(brand_name=brand_name, salts=tuple(salts))],
        [],
        [a.normalized_salt for a in allergies],
    )
    urgent_allergy = [f for f in findings if f.alert_type == "allergy"]
    if urgent_allergy:
        return False, format_bilingual(
            f"🚨 सुरक्षा चेतावनी: {urgent_allergy[0].message_hi}",
            f"Safety Block: {urgent_allergy[0].message_en}",
        )

    slots, timing, course_type, duration_days = parse_indian_schedule_shorthand(clean)
    if not slots:
        slots = ["morning"] if course_type != "as_needed_sos" else ["sos"]
    if course_type == "fixed_duration" and duration_days is None:
        duration_days = 5

    rx = Prescription(
        care_profile_id=profile.id,
        reference_code=f"BOT-{str(uuid4())[:4].upper()}",
        doctor_name="Added via Telegram Bot",
        clinic_name="Bot Self-Entry",
        clinic_phone="",
        prescribed_date=date.today(),
        verification_status="verified",
        verified_by_user_id=actor_user_id,
        verified_at=datetime.now(UTC),
        extraction_source="telegram_bot_entry",
        notes=clean[:250],
    )
    db.add(rx)
    await db.flush()

    qty = calculate_course_quantity(course_type, slots, duration_days)
    strength_match = re.search(r"\b(\d+(?:\.\d+)?\s*(?:mg|mcg|g|ml))\b", clean, re.IGNORECASE)
    reg = MedicationRegimen(
        prescription_id=rx.id,
        care_profile_id=profile.id,
        brand_name=brand_name,
        normalized_salts_json=salts,
        strength=strength_match.group(1) if strength_match else "",
        purpose_en=hit.purpose_en if hit else "Added via CareRakho Bot.",
        purpose_hi=hit.purpose_hi if hit else "CareRakho बॉट द्वारा जोड़ी गई दवाई।",
        course_type=course_type,
        schedule_slots_json=slots,
        timing_instruction=timing,
        duration_days=duration_days,
        calculated_total_units=qty,
        remaining_units=qty,
        confidence_status="high",
        uncertain_fields_json=[],
        jan_aushadhi_note=hit.jan_aushadhi_note if hit else lookup_pmbi_jan_aushadhi_note(brand_name),
        is_active=True,
    )
    db.add(reg)
    await db.flush()

    today = date.today()
    for s in slots:
        if s == "sos":
            continue
        db.add(
            DoseEvent(
                regimen_id=reg.id,
                care_profile_id=profile.id,
                scheduled_date=today,
                slot_label=s,
                scheduled_time_label=SLOT_DISPLAY.get(s, "09:00 AM"),
                status="scheduled",
                confirmation_source="system_schedule",
            )
        )

    await record_audit_log(
        db,
        actor_user_id=actor_user_id,
        care_profile_id=profile.id,
        action="bot_medicine_added_and_activated",
        resource_type="medication_regimen",
        resource_id=reg.id,
        details={"brand_name": brand_name, "slots": slots},
    )
    await db.commit()
    return True, format_bilingual(
        f"✅ दवाई '{brand_name}' ({', '.join(slots)}, {timing}) चालू हो गई है!",
        f"Activated '{brand_name}' ({', '.join(slots)}, {timing}) on your daily schedule!",
    )


async def handle_caretaker_join_start(
    db: AsyncSession,
    *,
    profile_slug: str,
    joiner_user: User,
    joiner_profile_id: str,
    settings: Settings,
) -> tuple[bool, str]:
    """Connect a caretaker via `/start join_<profile_slug>` directly inside Telegram."""
    target = await db.scalar(select(CareProfile).where(CareProfile.slug == profile_slug))
    if target is None:
        return False, format_bilingual("यह परिवार आमंत्रण लिंक मान्य नहीं है।", "This CareCircle invite link was not found.")
    if target.owner_user_id == joiner_user.id:
        return True, format_bilingual(
            f"यह आपकी अपनी CareRakho प्रोफ़ाइल ({target.display_name}) है।",
            f"This is your own CareRakho profile ({target.display_name}).",
        )

    existing = await db.scalar(
        select(CareCircleMembership).where(
            CareCircleMembership.care_profile_id == target.id,
            CareCircleMembership.caregiver_user_id == joiner_user.id,
        )
    )
    if existing is None:
        circle = await db.scalar(select(CareCircle).order_by(CareCircle.created_at))
        if circle is None:
            circle = CareCircle(name="CareCircle")
            db.add(circle)
            await db.flush()
        db.add(
            CareCircleMembership(
                circle_id=circle.id,
                care_profile_id=target.id,
                caregiver_user_id=joiner_user.id,
                relationship_label="Family Caregiver",
                can_view_adherence=True,
                can_receive_alerts=True,
                can_verify_rx=True,
                can_view_documents=False,
                status="active",
            )
        )
    else:
        existing.status = "active"
    await db.commit()

    await deliver_message_via_bot_middleman(
        db,
        profile=target,
        text_msg=f"🎉 {joiner_user.display_name} ने CareRakho Caretaker Bot जॉइन कर लिया है और अब {target.display_name} से जुड़े हैं!",
        settings=settings,
    )
    return True, format_bilingual(
        f"🎉 बधाई हो {joiner_user.display_name} जी! आप अब '{target.display_name}' के केयरटेकर के रूप में जुड़ गए हैं।",
        f"Connected! {joiner_user.display_name}, you are now an active caretaker for {target.display_name}. Open CareCircle: {settings.frontend_public_url}/?tab=family",
    )


def build_daily_connect_telegram_payload(profile: CareProfile, frontend_url: str) -> tuple[str, dict[str, object]]:
    """Build Today's World Tidbit + Joke + Brain Puzzle #1 for Telegram interactive play."""
    bundle = get_daily_connect_bundle()
    tidbit = bundle["tidbit"]
    joke = bundle["joke"]
    puzzle = bundle["puzzles"][0]
    today_str = bundle["date"]

    hi = (
        f"📰 आज की ख़ास बात ({tidbit['title_hi']}):\n{tidbit['summary_hi']}\n\n"
        f"😄 आज का हल्का चुटकुला:\n{joke['joke_hi']}\n\n"
        f"🧠 {puzzle['question_hi']}"
    )
    en = (
        f"Today's Shared Topic ({tidbit['title_en']}): {tidbit['summary_en']}\n\n"
        f"Daily Smile: {joke['joke_en']}\n\n"
        f"{puzzle['question_en']}"
    )
    options = list(puzzle["options"])
    inline_rows = [
        [
            {"text": str(opt), "callback_data": f"quiz:{today_str}:{puzzle['id']}:{idx}"}
            for idx, opt in enumerate(options)
        ],
        [{"text": "💛 इस पर परिवार के साथ बात लिखें", "callback_data": "cmd:moment_prompt"}],
        [{"text": "🏆 लीडरबोर्ड व सभी खेल देखें (Website)", "url": f"{frontend_url.rstrip('/')}/?tab=family"}],
    ]
    return format_bilingual(hi, en), {"inline_keyboard": inline_rows}


async def score_telegram_quiz_answer(
    db: AsyncSession,
    *,
    profile: CareProfile,
    actor: User,
    puzzle_id: str,
    selected_idx: int,
) -> tuple[bool, int, int, str]:
    bundle = get_daily_connect_bundle()
    today_str = str(bundle["date"])
    puzzle = next((p for p in bundle["puzzles"] if p["id"] == puzzle_id), bundle["puzzles"][0])
    is_correct = selected_idx == int(puzzle["correct_index"])

    score_row = await db.get(AppSetting, f"brain_scores:{profile.id}")
    scores_map: dict[str, object] = {}
    if score_row and score_row.value:
        try:
            loaded = json.loads(score_row.value)
            if isinstance(loaded, dict):
                scores_map = loaded
        except Exception:
            scores_map = {}

    entry = dict(scores_map.get(actor.id) or {"name": actor.display_name, "points": 0, "answered_dates": {}})
    entry["name"] = actor.display_name
    answered_dates = dict(entry.get("answered_dates") or {})
    done_today = list(answered_dates.get(today_str) or [])
    awarded = 0
    if puzzle_id not in done_today:
        done_today.append(puzzle_id)
        answered_dates[today_str] = done_today
        entry["answered_dates"] = answered_dates
        if is_correct:
            awarded = 10
            entry["points"] = int(entry.get("points") or 0) + 10
    scores_map[actor.id] = entry

    encoded = json.dumps(scores_map)
    if score_row is None:
        db.add(AppSetting(key=f"brain_scores:{profile.id}", value=encoded, updated_at=datetime.now(UTC)))
    else:
        score_row.value = encoded
        score_row.updated_at = datetime.now(UTC)
    await db.commit()

    correct_opt = str(list(puzzle["options"])[int(puzzle["correct_index"])])
    return is_correct, awarded, int(entry["points"]), correct_opt
