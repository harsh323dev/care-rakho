"""Shared Family Connect content (Daily Brain Booster, Jokes, Shared News Tidbits) & Bot Middleman."""

import re
from datetime import date, timedelta, timezone
from urllib.parse import quote

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.telegram_client import send_telegram_message
from app.db.models import AppSetting, CareCircleMembership, CareProfile, ChannelLink

IST = timezone(timedelta(hours=5, minutes=30))

DAILY_TIDBITS: tuple[dict[str, str], ...] = (
    {
        "topic": "Space & Science",
        "title_hi": "ISRO और भारत की अंतरिक्ष छलांग",
        "title_en": "ISRO's New Space Milestone",
        "summary_hi": "भारत का अंतरिक्ष कार्यक्रम अब छोटे शहरों के छात्रों और बुज़ुर्गों तक प्रेरणा बन रहा है। आज परिवार से पूछें — चाँद या तारों को देखकर बचपन की कौन सी याद ताज़ा होती है?",
        "summary_en": "India's space program continues to inspire families nationwide. Ask your loved ones today: what childhood memory comes to mind when looking at the night sky?",
    },
    {
        "topic": "Culture & Tea",
        "title_hi": "भारतीय चाय और शाम की गपशप",
        "title_en": "India's Love for Evening Chai",
        "summary_hi": "भारत में रोज़ करोड़ों कप चाय परिवारों को एक साथ बिठाती है। आज सबके साथ शेयर करें — चाय के साथ आपका सबसे पसंदीदा नाश्ता कौन सा है?",
        "summary_en": "Millions of cups of chai bring Indian families together every evening. Ask your family today: what is everyone's favorite snack with evening tea?",
    },
    {
        "topic": "Digital India",
        "title_hi": "डिजिटल भारत और सरल तकनीक",
        "title_en": "Simple Tech Connecting Generations",
        "summary_hi": "आज आवाज़ और छोटे संदेशों से दादा-दादी व नाती-पोते सेकंडों में जुड़ सकते हैं। आज अपने परिवार को एक छोटा सा 'शुभ दिन' संदेश भेजें!",
        "summary_en": "Voice notes and 1-tap messages now let grandparents and kids stay connected in seconds. Send a quick 'good day' blessing to your circle today!",
    },
    {
        "topic": "Health & Nature",
        "title_hi": "सुबह की धूप और सैर का जादू",
        "title_en": "Morning Sunlight & Daily Walks",
        "summary_hi": "15 मिनट की हल्की सुबह की धूप विटामिन-D और खुशमिज़ाज मूड दोनों बढ़ाती है। आज किसने कितनी देर सैर की, परिवार से पूछें!",
        "summary_en": "Just 15 minutes of gentle morning sunlight boosts Vitamin D and mood. Compare today's short walk with your family members!",
    },
    {
        "topic": "Cricket & Nostalgia",
        "title_hi": "क्रिकेट और परिवार के साथ मैच देखने की यादें",
        "title_en": "Family Cricket Memories",
        "summary_hi": "भारत में क्रिकेट सिर्फ़ खेल नहीं, परिवार के साथ बैठकर जश्न मनाने का बहाना है। बताइए आपका सबसे यादगार मैच कौन सा था?",
        "summary_en": "In India, cricket is a family gathering tradition. Ask everyone today which classic match they still remember cheering together!",
    },
)

DAILY_JOKES: tuple[dict[str, str], ...] = (
    {
        "joke_hi": "डॉक्टर: 'दवाई समय पर क्यों नहीं ली?' मरीज़: 'सर, डिब्बी पर लिखा था — बच्चों की पहुँच से दूर रखें, और मुझे चश्मा नहीं मिल रहा था!' 😄",
        "joke_en": "Doctor: 'Why didn't you take your pill on time?' Patient: 'The bottle said Keep out of reach of children—so my grandkids hid my glasses too!' 😄",
    },
    {
        "joke_hi": "बेटा: 'पापा, आजकल आप इतना खुश कैसे रहते हैं?' पापा: 'बेटा, जो दवाई और चाय समय पर ले ले, उसका आधा तनाव तो वैसे ही गायब!' ☕😊",
        "joke_en": "Son: 'Dad, what is your secret to staying so cheerful?' Dad: 'Anyone who gets evening chai and on-time medicines stays young forever!' ☕😊",
    },
    {
        "joke_hi": "पत्नी: 'अरे सुनते हो, डॉक्टर ने रोज़ 5 किलोमीटर चलने को कहा है।' पति: 'तो क्या हुआ, मोबाइल हाथ में लेकर घर में ही 5 बार चक्कर लगा लेते हैं!' 🚶‍♂️😄",
        "joke_en": "Wife: 'The doctor told us to walk 5 km daily!' Husband: 'Easy—two rounds to the kitchen and three searching for the TV remote!' 🚶‍♂️😄",
    },
    {
        "joke_hi": "पोता: 'दादाजी, आपका Wi-Fi पासवर्ड क्या है?' दादाजी: 'पहले मेरा हाल-चाल पूछो और पानी पिलाओ, पासवर्ड अपने-आप मिल जाएगा!' 📶❤️",
        "joke_en": "Grandkid: 'Grandpa, what is the Wi-Fi password?' Grandpa: 'Ask how my day went and bring me tea first—then the password unlocks automatically!' 📶❤️",
    },
)

BRAIN_PUZZLES: tuple[dict[str, object], ...] = (
    {
        "id": "p1",
        "question_hi": "दिमागी खेल #1: ₹50 में से ₹18 की चाय और बिस्कुट लिए — कितने रुपये बचे?",
        "question_en": "Brain Game #1: You spent ₹18 out of ₹50 on tea & biscuits — how much is left?",
        "options": ["₹32", "₹28", "₹38"],
        "correct_index": 0,
    },
    {
        "id": "p2",
        "question_hi": "दिमागी खेल #2: कहावत पूरी करें — 'बूँद-बूँद से ___ भरता है।'",
        "question_en": "Brain Game #2: Complete the proverb — 'Drop by drop fills the ___.'",
        "options": ["घड़ा (Pot)", "आसमान (Sky)", "बगीचा (Garden)"],
        "correct_index": 0,
    },
    {
        "id": "p3",
        "question_hi": "दिमागी खेल #3: आज की सूची: आम, गुलाब, केला — इनमें से फूल कौन सा है?",
        "question_en": "Brain Game #3: Mango, Rose, Banana — which one is a flower?",
        "options": ["आम (Mango)", "गुलाब (Rose)", "केला (Banana)"],
        "correct_index": 1,
    },
    {
        "id": "p4",
        "question_hi": "दिमागी खेल #4: अगर सुबह की दवाई 08:00 बजे है, तो 15 मिनट पहले अलर्ट किस समय आएगा?",
        "question_en": "Brain Game #4: If morning medicine is at 08:00 AM, when does the 15-min pre-alert arrive?",
        "options": ["07:30 AM", "07:45 AM", "08:15 AM"],
        "correct_index": 1,
    },
    {
        "id": "p5",
        "question_hi": "दिमागी खेल #5: सोमवार, मंगलवार, ___ — अगला दिन कौन सा है?",
        "question_en": "Brain Game #5: Monday, Tuesday, ___ — what comes next?",
        "options": ["शुक्रवार (Friday)", "बुधवार (Wednesday)", "रविवार (Sunday)"],
        "correct_index": 1,
    },
    {
        "id": "p6",
        "question_hi": "दिमागी खेल #6: 12 + 15 + 3 का जोड़ कितना होगा?",
        "question_en": "Brain Game #6: What is 12 + 15 + 3?",
        "options": ["30", "27", "33"],
        "correct_index": 0,
    },
)


def get_daily_connect_bundle(target_date: date | None = None) -> dict[str, object]:
    """Return today's shared News Tidbit, Joke, and 3 Brain Booster puzzles (identical for Parent & Family)."""
    day = target_date or date.today()
    ordinal = day.toordinal()
    tidbit = DAILY_TIDBITS[ordinal % len(DAILY_TIDBITS)]
    joke = DAILY_JOKES[ordinal % len(DAILY_JOKES)]
    start_idx = (ordinal * 3) % len(BRAIN_PUZZLES)
    puzzles = [BRAIN_PUZZLES[(start_idx + offset) % len(BRAIN_PUZZLES)] for offset in range(3)]
    return {
        "date": day.isoformat(),
        "tidbit": tidbit,
        "joke": joke,
        "puzzles": puzzles,
    }


def digits_only(raw: str) -> str:
    """Extract digits from a phone number for matching and wa.me URL generation."""
    return "".join(ch for ch in (raw or "") if ch.isdigit())


def build_multichannel_share_links(
    *,
    message_text: str,
    phone_number: str = "",
    email: str = "",
    bot_username: str = "",
    join_slug: str = "",
    subject: str = "CareRakho Family Care Update",
) -> dict[str, str]:
    """Build 1-tap WhatsApp, Telegram Bot, SMS, Phone Call, and Mail links for a caretaker."""
    phone_digits = digits_only(phone_number)
    if len(phone_digits) == 10:
        wa_digits = f"91{phone_digits}"
    else:
        wa_digits = phone_digits

    join_url = (
        f"https://t.me/{bot_username.lstrip('@')}?start=join_{join_slug}"
        if bot_username and join_slug
        else ""
    )
    full_msg = f"{message_text}\n\n🤖 Connect Caretaker Bot: {join_url}".strip() if join_url else message_text

    links: dict[str, str] = {
        "whatsapp_url": (
            f"https://wa.me/{wa_digits}?text={quote(full_msg)}"
            if wa_digits
            else f"https://wa.me/?text={quote(full_msg)}"
        ),
        "telegram_share_url": f"https://t.me/share/url?url={quote(join_url or 'https://care-rakho.vercel.app')}&text={quote(message_text)}",
        "bot_join_link": join_url,
    }
    if phone_number.strip():
        clean_tel = re.sub(r"[^0-9+]", "", phone_number.strip())
        links["sms_url"] = f"sms:{clean_tel}?body={quote(full_msg)}"
        links["tel_url"] = f"tel:{clean_tel}"
    if email.strip():
        links["mailto_url"] = f"mailto:{quote(email.strip())}?subject={quote(subject)}&body={quote(full_msg)}"
    return links


async def load_saved_caretakers(db: AsyncSession, care_profile_id: str) -> list[dict[str, str]]:
    """Load saved caretaker contact entries (phone/WhatsApp/Telegram/email) for a CareProfile."""
    row = await db.get(AppSetting, f"caretakers:{care_profile_id}")
    if row is None or not row.value:
        return []
    import json

    try:
        data = json.loads(row.value)
        if isinstance(data, list):
            return [x for x in data if isinstance(x, dict)]
    except Exception:
        return []
    return []


async def save_caretaker_contact(
    db: AsyncSession,
    care_profile_id: str,
    *,
    name: str,
    relationship: str = "Family Caregiver",
    phone_number: str = "",
    telegram_username: str = "",
    email: str = "",
) -> list[dict[str, str]]:
    """Save or update a caretaker contact entry cleanly for bot & web middleman routing."""
    import json
    from datetime import UTC, datetime

    existing = await load_saved_caretakers(db, care_profile_id)
    clean_phone = phone_number.strip()
    clean_tg = telegram_username.strip().lstrip("@").lower()
    clean_email = email.strip().lower()
    clean_name = name.strip() or clean_email or clean_phone or clean_tg or "Caretaker"

    updated: list[dict[str, str]] = []
    for item in existing:
        same_phone = clean_phone and digits_only(item.get("phone_number", "")) == digits_only(clean_phone)
        same_tg = clean_tg and item.get("telegram_username", "").lower() == clean_tg
        same_email = clean_email and item.get("email", "").lower() == clean_email
        if not (same_phone or same_tg or same_email):
            updated.append(item)

    updated.append(
        {
            "name": clean_name[:80],
            "relationship": (relationship.strip() or "Family Caregiver")[:60],
            "phone_number": clean_phone[:32],
            "telegram_username": clean_tg[:64],
            "email": clean_email[:160],
        }
    )

    encoded = json.dumps(updated)
    row = await db.get(AppSetting, f"caretakers:{care_profile_id}")
    if row is None:
        db.add(AppSetting(key=f"caretakers:{care_profile_id}", value=encoded, updated_at=datetime.now(UTC)))
    else:
        row.value = encoded
        row.updated_at = datetime.now(UTC)
    await db.flush()
    return updated


async def deliver_message_via_bot_middleman(
    db: AsyncSession,
    *,
    profile: CareProfile,
    text_msg: str,
    settings: Settings,
    reply_markup: dict[str, object] | None = None,
) -> dict[str, object]:
    """Act as Bot Middleman: deliver via linked Telegram Caretaker Bot, @username, phone match & WhatsApp links."""
    memberships = list(
        (
            await db.scalars(
                select(CareCircleMembership).where(
                    CareCircleMembership.care_profile_id == profile.id,
                    CareCircleMembership.status == "active",
                )
            )
        ).all()
    )
    cg_user_ids = {m.caregiver_user_id for m in memberships}
    cg_user_ids.discard(profile.owner_user_id)

    saved_contacts = await load_saved_caretakers(db, profile.id)
    tg_usernames = {c["telegram_username"] for c in saved_contacts if c.get("telegram_username")}
    phone_nums = {digits_only(c.get("phone_number", ""))[-10:] for c in saved_contacts if digits_only(c.get("phone_number", ""))}

    all_tg_links = list(
        (await db.scalars(select(ChannelLink).where(ChannelLink.channel == "telegram"))).all()
    )
    matched_chat_ids: set[str] = set()
    for lk in all_tg_links:
        if lk.user_id in cg_user_ids:
            cid = lk.sender_handle.replace("tg:", "").strip()
            if cid.isdigit():
                matched_chat_ids.add(cid)
        elif lk.external_username and lk.external_username.lower() in tg_usernames:
            cid = lk.sender_handle.replace("tg:", "").strip()
            if cid.isdigit():
                matched_chat_ids.add(cid)

    # Also deliver via WhatsApp Cloud API if configured for caretaker phone numbers
    wa_sent = 0
    if settings.whatsapp_token.strip() and settings.whatsapp_phone_number_id.strip():
        import httpx

        async with httpx.AsyncClient(timeout=8.0) as client:
            for c in saved_contacts:
                p = re.sub(r"[^0-9+]", "", c.get("phone_number", ""))
                if not p:
                    continue
                try:
                    resp = await client.post(
                        f"https://graph.facebook.com/v19.0/{settings.whatsapp_phone_number_id}/messages",
                        headers={"Authorization": f"Bearer {settings.whatsapp_token}"},
                        json={
                            "messaging_product": "whatsapp",
                            "to": p.lstrip("+"),
                            "type": "text",
                            "text": {"body": text_msg[:1000]},
                        },
                    )
                    if resp.is_success:
                        wa_sent += 1
                except Exception:
                    pass

    tg_sent = 0
    for cid in matched_chat_ids:
        if await send_telegram_message(cid, text_msg, settings, reply_markup=reply_markup):
            tg_sent += 1

    # Always provide ready-to-tap WhatsApp / SMS / Call / Telegram fallback actions for first caretaker
    primary_contact = saved_contacts[0] if saved_contacts else {}
    return {
        "telegram_sent": tg_sent,
        "whatsapp_sent": wa_sent,
        "caretaker_count": max(len(saved_contacts), len(cg_user_ids)),
        "primary_phone": primary_contact.get("phone_number", ""),
        "phone_tails": list(phone_nums),
    }
