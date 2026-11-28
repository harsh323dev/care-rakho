"""Dual-Mode STT and Hinglish/Hindi/English intent adapters (Zero-Key fallback + Groq/Ollama)."""

import json
import re
from dataclasses import dataclass

import httpx

from app.core.config import Settings
from app.modules.caresafe.rules import evaluate_symptom_red_flags


@dataclass(frozen=True)
class TranscriptionResult:
    """Result returned by STT adapter."""

    transcript: str
    provider: str
    key_configured: bool
    notice: str | None = None


@dataclass(frozen=True)
class ParsedVoiceIntent:
    """Structured voice intent with slot hints and readback guidance."""

    intent: str  # confirm_intake | report_missed | ambiguous_intake | report_symptom | explain_rx | emergency | unknown
    confidence: float
    slot_hint: str | None  # morning | afternoon | night | None
    medicine_hint: str | None
    is_red_flag: bool
    red_flag_reasons: list[str]
    provider: str


def _detect_slot_hint(lowered: str) -> str | None:
    if any(k in lowered for k in ("subah", "morning", "nashte", "breakfast", "सुबह", "नाश्ते")):
        return "morning"
    if any(k in lowered for k in ("dopahar", "afternoon", "lunch", "दोपहर")):
        return "afternoon"
    if any(k in lowered for k in ("raat", "night", "dinner", "sone", "evening", "रात", "शाम", "सोने")):
        return "night"
    return None


def parse_intent_deterministically(transcript: str) -> ParsedVoiceIntent:
    """Parse Hindi (Devanagari), Hinglish, and English voice phrases cleanly with zero LLM dependency."""
    lowered = transcript.strip().lower()
    is_red_flag, reasons, _ = evaluate_symptom_red_flags(lowered)
    slot_hint = _detect_slot_hint(lowered)

    if is_red_flag:
        return ParsedVoiceIntent(
            intent="emergency",
            confidence=1.0,
            slot_hint=slot_hint,
            medicine_hint=None,
            is_red_flag=True,
            red_flag_reasons=reasons,
            provider="caresafe_deterministic",
        )

    # Ambiguity or deferral MUST stay unconfirmed (never confirm intake).
    if any(
        k in lowered
        for k in (
            "shayad",
            "baad mein",
            "later",
            "maybe",
            "pata nahi",
            "not sure",
            "शायद",
            "बाद में",
            "पता नहीं",
        )
    ):
        return ParsedVoiceIntent(
            intent="ambiguous_intake",
            confidence=0.85,
            slot_hint=slot_hint,
            medicine_hint=None,
            is_red_flag=False,
            red_flag_reasons=[],
            provider="local_deterministic",
        )

    if any(
        k in lowered
        for k in (
            "bhool",
            "miss",
            "nahi li",
            "not taken",
            "forgot",
            "skip",
            "भूल",
            "नहीं ली",
            "छूट",
        )
    ):
        return ParsedVoiceIntent(
            intent="report_missed",
            confidence=0.92,
            slot_hint=slot_hint,
            medicine_hint=None,
            is_red_flag=False,
            red_flag_reasons=[],
            provider="local_deterministic",
        )

    # Patient-aware & general health questions MUST be matched before intake confirmation
    if any(
        k in lowered
        for k in (
            "khana",
            "khalu",
            "kha lu",
            "kha sakta",
            "kha sakti",
            "khali pet",
            "empty stomach",
            "before food",
            "after food",
            "before meal",
            "after meal",
            "can i eat",
            "should i eat",
            "khana kab",
            "nashta",
            "nashte",
            "breakfast",
            "lunch",
            "dinner",
            "bhojan",
            "खाना",
            "खा लूं",
            "खा लूँ",
            "खा सकता",
            "खा सकती",
            "खाली पेट",
        )
    ):
        return ParsedVoiceIntent(
            intent="ask_meal_timing",
            confidence=0.92,
            slot_hint=slot_hint,
            medicine_hint=None,
            is_red_flag=False,
            red_flag_reasons=[],
            provider="local_deterministic",
        )

    if any(
        k in lowered
        for k in (
            "kaunsi dawai",
            "kaun si dawai",
            "kaunsi goli",
            "kaun si goli",
            "le rahe",
            "le rahi",
            "le raha",
            "chal rahi",
            "chal raha",
            "dawai batao",
            "goli batao",
            "meri dawai",
            "leni hai",
            "lenaa hai",
            "aaj ki dawai",
            "which medicine",
            "what medicine",
            "which meds",
            "my medicines",
            "what am i taking",
            "medicines today",
            "today's dose",
            "next dose",
            "bachi hai",
            "refill",
            "khatam",
            "कौनसी दवाई",
            "कौन सी दवाई",
            "दवाई ले रहे",
            "ले रही",
            "चल रही",
            "मेरी दवाई",
            "कौनसी गोली",
            "लेनी है",
            "आज की दवाई",
            "बची है",
        )
    ):
        return ParsedVoiceIntent(
            intent="ask_schedule",
            confidence=0.92,
            slot_hint=slot_hint,
            medicine_hint=None,
            is_red_flag=False,
            red_flag_reasons=[],
            provider="local_deterministic",
        )

    if any(
        k in lowered
        for k in (
            "allergy",
            "allergies",
            "bimari",
            "condition",
            "avoid",
            "nahi leni",
            "एलर्जी",
            "बीमारी",
            "बचना",
        )
    ):
        return ParsedVoiceIntent(
            intent="ask_profile_health",
            confidence=0.90,
            slot_hint=slot_hint,
            medicine_hint=None,
            is_red_flag=False,
            red_flag_reasons=[],
            provider="local_deterministic",
        )

    if any(
        k in lowered
        for k in (
            "samjha",
            "explain",
            "prescription",
            "parchi",
            "kis liye",
            "sasti",
            "generic",
            "समझा",
            "पर्ची",
            "किस लिए",
            "सस्ती",
        )
    ):
        return ParsedVoiceIntent(
            intent="explain_rx",
            confidence=0.90,
            slot_hint=slot_hint,
            medicine_hint=None,
            is_red_flag=False,
            red_flag_reasons=[],
            provider="local_deterministic",
        )

    if any(
        k in lowered
        for k in (
            "haan",
            "le li",
            "kha li",
            "taken",
            "took",
            "done with",
            "mark morning",
            "mark night",
            "हाँ",
            "हां",
            "ले ली",
            "खा ली",
        )
    ):
        return ParsedVoiceIntent(
            intent="confirm_intake",
            confidence=0.92,
            slot_hint=slot_hint,
            medicine_hint=None,
            is_red_flag=False,
            red_flag_reasons=[],
            provider="local_deterministic",
        )

    if any(
        k in lowered
        for k in (
            "kya karu",
            "kya karein",
            "kya khau",
            "chai",
            "coffee",
            "paani",
            "sugar",
            "bp",
            "gas",
            "neend",
            "sleep",
            "kaise",
            "can i",
            "should i",
            "what should",
            "how to",
            "क्या करूं",
            "क्या करें",
            "चाय",
            "नींद",
            "?",
        )
    ):
        return ParsedVoiceIntent(
            intent="general_health",
            confidence=0.78,
            slot_hint=slot_hint,
            medicine_hint=None,
            is_red_flag=False,
            red_flag_reasons=[],
            provider="local_deterministic",
        )

    if any(
        k in lowered
        for k in ("dard", "bukhar", "fever", "headache", "pain", "acidity", "tabiyat", "दर्द", "बुखार", "तबीयत")
    ):
        return ParsedVoiceIntent(
            intent="report_symptom",
            confidence=0.80,
            slot_hint=slot_hint,
            medicine_hint=None,
            is_red_flag=False,
            red_flag_reasons=[],
            provider="local_deterministic",
        )

    return ParsedVoiceIntent(
        intent="general_health" if len(lowered.split()) >= 3 else "unknown",
        confidence=0.45,
        slot_hint=slot_hint,
        medicine_hint=None,
        is_red_flag=False,
        red_flag_reasons=[],
        provider="local_deterministic",
    )


async def transcribe_audio_bytes(
    audio_bytes: bytes,
    filename: str,
    settings: Settings,
) -> TranscriptionResult:
    """Transcribe audio via Groq Whisper when configured; return clean zero-key notice otherwise."""
    api_key = settings.groq_api_key.strip()
    if not api_key:
        return TranscriptionResult(
            transcript="",
            provider="key_not_set",
            key_configured=False,
            notice=(
                "Voice microphone transcription is unavailable here right now — please tap a quick "
                "question or type below."
            ),
        )

    try:
        async with httpx.AsyncClient(timeout=25.0) as client:
            resp = await client.post(
                "https://api.groq.com/openai/v1/audio/transcriptions",
                headers={"Authorization": f"Bearer {api_key}"},
                files={"file": (filename or "voice.webm", audio_bytes, "audio/webm")},
                data={
                    "model": "whisper-large-v3-turbo",
                    "prompt": "Hindi Hinglish healthcare: dawai, goli, subah, raat, chakkar, prescription, bhool gaya",
                },
            )
            resp.raise_for_status()
            payload = resp.json()
            return TranscriptionResult(
                transcript=str(payload.get("text", "")).strip(),
                provider="groq_whisper_large_v3_turbo",
                key_configured=True,
            )
    except Exception:
        return TranscriptionResult(
            transcript="",
            provider="groq_error_fallback",
            key_configured=True,
            notice="Could not hear audio clearly just now — please try again, tap a quick question, or type below.",
        )


async def parse_voice_intent(transcript: str, settings: Settings) -> ParsedVoiceIntent:
    """Run CareSafe deterministic emergency guard first, then optional Groq/Ollama or local NLU."""
    deterministic = parse_intent_deterministically(transcript)
    if deterministic.is_red_flag:
        return deterministic

    # If deterministic matcher already found a high-confidence intent, avoid unnecessary LLM latency.
    if deterministic.confidence >= 0.70:
        return deterministic

    api_key = settings.groq_api_key.strip()
    ollama_url = settings.ollama_base_url.strip().rstrip("/")
    if not api_key and not ollama_url:
        return deterministic

    prompt = (
        "Classify this Indian patient voice utterance into strict JSON with keys: "
        'intent ("confirm_intake"|"report_missed"|"ambiguous_intake"|"report_symptom"|"explain_rx"|"ask_schedule"|"ask_meal_timing"|"ask_profile_health"|"general_health"|"unknown"), '
        'slot_hint ("morning"|"afternoon"|"night"|null), confidence (0..1). '
        f"Utterance: {json.dumps(transcript)}"
    )
    try:
        async with httpx.AsyncClient(timeout=4.5) as client:
            if api_key:
                resp = await client.post(
                    "https://api.groq.com/openai/v1/chat/completions",
                    headers={"Authorization": f"Bearer {api_key}"},
                    json={
                        "model": "llama-3.1-8b-instant",
                        "temperature": 0,
                        "response_format": {"type": "json_object"},
                        "messages": [{"role": "user", "content": prompt}],
                    },
                )
                resp.raise_for_status()
                raw = resp.json()["choices"][0]["message"]["content"]
                provider_label = "groq_llama_3_1_8b"
            else:
                resp = await client.post(
                    f"{ollama_url}/api/chat",
                    json={
                        "model": settings.ollama_model,
                        "stream": False,
                        "format": "json",
                        "messages": [{"role": "user", "content": prompt}],
                    },
                )
                resp.raise_for_status()
                raw = resp.json()["message"]["content"]
                provider_label = "ollama_local_nlu"

            match = re.search(r"\{.*\}", raw, re.DOTALL)
            parsed = json.loads(match.group(0) if match else raw)
            intent = str(parsed.get("intent", deterministic.intent))
            if intent not in {
                "confirm_intake",
                "report_missed",
                "ambiguous_intake",
                "report_symptom",
                "explain_rx",
                "ask_schedule",
                "ask_meal_timing",
                "ask_profile_health",
                "general_health",
                "unknown",
            }:
                intent = deterministic.intent
            return ParsedVoiceIntent(
                intent=intent,
                confidence=float(parsed.get("confidence", 0.75)),
                slot_hint=parsed.get("slot_hint") or deterministic.slot_hint,
                medicine_hint=None,
                is_red_flag=False,
                red_flag_reasons=[],
                provider=provider_label,
            )
    except Exception:
        return deterministic


def _slot_to_hi(slot: str) -> str:
    return {"morning": "सुबह", "afternoon": "दोपहर", "night": "रात", "sos": "ज़रूरत पर"}.get(
        slot.lower(), slot
    )


def _timing_to_hi(timing: str) -> str:
    lower = timing.lower()
    if "before" in lower or "empty" in lower:
        return "खाने से पहले (खाली पेट)"
    if "bedtime" in lower:
        return "रात को सोने से पहले"
    if "after" in lower:
        return "खाने के बाद"
    return timing


def build_deterministic_qa_reply(
    transcript: str,
    intent: str,
    patient_context: dict[str, object],
) -> tuple[str, str]:
    """Build grounded bilingual answer (English + pure Devanagari Hindi) from patient context."""
    name = str(patient_context.get("display_name") or "Patient")
    pending = list(patient_context.get("pending_doses") or [])
    confirmed = list(patient_context.get("confirmed_doses") or [])
    allergies = list(patient_context.get("allergies") or [])
    conditions = list(patient_context.get("conditions") or [])
    regimens = list(patient_context.get("active_regimens") or [])
    lowered = transcript.lower()

    if intent == "ask_meal_timing":
        before_food = [
            d
            for d in pending
            if any(k in str(d.get("timing_instruction", "")).lower() for k in ("before", "empty", "khali"))
        ]
        after_food = [d for d in pending if d not in before_food]
        if before_food:
            names_en = ", ".join(f"{d['brand_name']} ({d['slot_label']})" for d in before_food)
            names_hi = ", ".join(f"{d['brand_name']} ({_slot_to_hi(str(d['slot_label']))})" for d in before_food)
            after_note_en = (
                f" Then take {', '.join(str(d['brand_name']) for d in after_food)} after eating."
                if after_food
                else ""
            )
            after_note_hi = (
                f" खाने के बाद {', '.join(str(d['brand_name']) for d in after_food)} लेनी है।"
                if after_food
                else ""
            )
            return (
                f"{name}, wait before eating: take {names_en} on an empty stomach / before food first, then eat after 20–30 minutes.{after_note_en}",
                f"{name} जी, खाना खाने से पहले {names_hi} (खाली पेट) ले लें, फिर 20–30 मिनट बाद खाना खाएँ।{after_note_hi}",
            )
        if after_food:
            names_en = ", ".join(f"{d['brand_name']} ({d['timing_instruction']})" for d in after_food)
            names_hi = ", ".join(f"{d['brand_name']} ({_timing_to_hi(str(d['timing_instruction']))})" for d in after_food)
            return (
                f"Yes {name}, you can eat now! Your pending medicines ({names_en}) are scheduled after food.",
                f"हाँ {name} जी, अभी खाना खा सकते हैं! आपकी बाक़ी दवाइयाँ ({names_hi}) हैं।",
            )
        return (
            f"Yes {name}, you have no pending pre-meal doses right now—go ahead and have your meal.",
            f"हाँ {name} जी, अभी खाने से पहले वाली कोई दवाई बाक़ी नहीं है — आप आराम से खाना खा सकते हैं।",
        )

    if intent == "ask_schedule":
        if not pending and not confirmed and not regimens:
            return (
                f"{name}, you have no active medicines scheduled today. Add or verify a prescription in the Rx Upload tab.",
                f"{name} जी, आज के लिए कोई सक्रिय दवाई शेड्यूल नहीं है। कृपया पहले अपनी पर्ची या दवाई जोड़ें।",
            )
        pending_text_en = (
            "; ".join(
                f"{d['brand_name']} ({d['slot_label']} {d['scheduled_time_label']}, {d['timing_instruction']})"
                for d in pending
            )
            if pending
            else "None left today"
        )
        pending_text_hi = (
            "; ".join(
                f"{d['brand_name']} ({_slot_to_hi(str(d['slot_label']))} {d['scheduled_time_label']}, {_timing_to_hi(str(d['timing_instruction']))})"
                for d in pending
            )
            if pending
            else "आज की सभी दवाइयाँ हो चुकी हैं"
        )
        done_en = f" Already taken: {', '.join(str(d['brand_name']) for d in confirmed)}." if confirmed else ""
        done_hi = f" पहले ली जा चुकी: {', '.join(str(d['brand_name']) for d in confirmed)}।" if confirmed else ""
        low_stock = [
            f"{r['brand_name']} ({r['remaining_units']} left)"
            for r in regimens
            if isinstance(r.get("remaining_units"), int) and int(r["remaining_units"]) <= 3
        ]
        refill_en = f" Low stock refill needed: {', '.join(low_stock)}." if low_stock else ""
        refill_hi = f" रिफ़िल का ध्यान रखें: {', '.join(low_stock)}।" if low_stock else ""
        return (
            f"{name}'s medicines due today: {pending_text_en}.{done_en}{refill_en}",
            f"{name} जी, आज लेने वाली दवाइयाँ: {pending_text_hi}।{done_hi}{refill_hi}",
        )

    if intent == "ask_profile_health":
        cond_en = ", ".join(str(c) for c in conditions) if conditions else "None recorded"
        cond_hi = ", ".join(str(c) for c in conditions) if conditions else "कोई दर्ज नहीं"
        allergy_en = ", ".join(str(a) for a in allergies) if allergies else "None recorded"
        allergy_hi = ", ".join(str(a) for a in allergies) if allergies else "कोई दर्ज नहीं"
        ec = str(patient_context.get("emergency_contact") or "112")
        return (
            f"{name}'s profile — Conditions: {cond_en}. Allergies (avoid strictly): {allergy_en}. Emergency contact: {ec}.",
            f"{name} जी की जानकारी — समस्याएँ: {cond_hi}। एलर्जी (बिल्कुल न लें): {allergy_hi}। आपातकालीन नंबर: {ec}।",
        )

    if any(k in lowered for k in ("chai", "coffee", "tea", "milk", "doodh")):
        has_thyroid = any("thyro" in str(r.get("brand_name", "")).lower() for r in regimens)
        if has_thyroid:
            return (
                "Keep at least 45–60 minutes between Thyronorm and tea/coffee/milk so absorption stays effective.",
                "थायरोनॉर्म लेने के कम से कम 45–60 मिनट बाद ही चाय, कॉफ़ी या दूध पिएँ ताकि दवाई पूरा असर करे।",
            )
        return (
            "Take tablets with plain water rather than tea or coffee, and wait 20–30 minutes before chai if advised after/before food.",
            "गोली हमेशा सादे पानी के साथ लें, चाय या कॉफ़ी के साथ नहीं।",
        )

    if any(k in lowered for k in ("acidity", "gas", "heartburn", "jalan", "एसिडिटी", "गैस")):
        return (
            "For mild acidity, drink lukewarm water, avoid lying down for 30 minutes after meals, and check if your doctor prescribed an antacid/PPI before food.",
            "हल्की एसिडिटी के लिए गुनगुना पानी पिएँ और खाने के तुरंत बाद न लेटें। जलन ज़्यादा हो तो डॉक्टर से पूछें।",
        )

    if any(k in lowered for k in ("neend", "sleep", "insomnia", "sone", "नींद")):
        return (
            "Keep a consistent bedtime, avoid tea/coffee or screens 1 hour before sleep, and never take sleeping pills without consulting your doctor.",
            "सोने से 1 घंटे पहले चाय और मोबाइल बंद करें और समय पर लेटें। डॉक्टर की सलाह के बिना नींद की गोली बिल्कुल न लें।",
        )

    if any(k in lowered for k in ("sugar", "diabetes", "bp", "blood pressure")):
        cond_str = ", ".join(str(c) for c in conditions) or "chronic care"
        return (
            f"Based on your profile ({cond_str}), take scheduled doses on time with regular meals and hydration. Never adjust doses without consulting your doctor.",
            f"आपकी स्वास्थ्य जानकारी ({cond_str}) के अनुसार समय पर दवाई और नियमित भोजन लें। डॉक्टर के बिना खुराक न बदलें।",
        )

    med_list = ", ".join(str(r["brand_name"]) for r in regimens[:4]) if regimens else "कोई सक्रिय दवाई नहीं"
    med_list_en = ", ".join(str(r["brand_name"]) for r in regimens[:4]) if regimens else "none verified yet"
    return (
        f"I can help with your schedule ({med_list_en}), meal timing, allergies, or general wellness questions. For diagnosis or dose changes, always consult your doctor.",
        f"मैं आपकी आज की दवाई ({med_list}), खाने के समय, एलर्जी और सेहत के सवालों में मदद कर सकता हूँ। खुराक बदलने के लिए डॉक्टर से ज़रूर पूछें।",
    )


async def answer_patient_query(
    transcript: str,
    intent: str,
    patient_context: dict[str, object],
    settings: Settings,
) -> tuple[str, str, str]:
    """Answer personal schedule/meal/allergy queries deterministically; use LLM for open-ended general health."""
    fallback_en, fallback_hi = build_deterministic_qa_reply(transcript, intent, patient_context)
    # Never risk LLM latency or hallucination on schedule, meal timing, allergy, or covered common wellness topics.
    lowered = transcript.lower()
    if intent in {"ask_schedule", "ask_meal_timing", "ask_profile_health"} or any(
        k in lowered
        for k in (
            "chai",
            "coffee",
            "tea",
            "milk",
            "doodh",
            "acidity",
            "gas",
            "heartburn",
            "jalan",
            "एसिडिटी",
            "गैस",
            "neend",
            "sleep",
            "insomnia",
            "नींद",
            "sugar",
            "diabetes",
            "bp",
            "blood pressure",
        )
    ):
        return fallback_en, fallback_hi, "local_patient_context"

    api_key = settings.groq_api_key.strip()
    ollama_url = settings.ollama_base_url.strip().rstrip("/")
    if not api_key and not ollama_url:
        return fallback_en, fallback_hi, "local_patient_context"

    compact_context = {
        "patient": patient_context.get("display_name"),
        "age": patient_context.get("age"),
        "conditions": patient_context.get("conditions"),
        "allergies": patient_context.get("allergies"),
        "medicines": [
            f"{r.get('brand_name')} ({r.get('timing_instruction')})"
            for r in list(patient_context.get("active_regimens") or [])[:5]
        ],
    }
    system_prompt = (
        "You are CareRakho, a helpful Indian health assistant. "
        "Give brief, safe, practical wellness advice tailored to the patient's conditions and medicines. "
        "Never tell a patient to change or stop prescribed doses, and remind them to consult a doctor if symptoms persist. "
        'Reply strictly as JSON with two keys: "reply_en" (1-2 clear English sentences) and "reply_hi" (1-2 clear Hindi sentences written strictly in Devanagari script हिन्दी, NOT Roman/English letters).'
    )
    user_prompt = f"Patient: {json.dumps(compact_context)}\nQuestion: {json.dumps(transcript)}"

    try:
        async with httpx.AsyncClient(timeout=4.5) as client:
            if api_key:
                resp = await client.post(
                    "https://api.groq.com/openai/v1/chat/completions",
                    headers={"Authorization": f"Bearer {api_key}"},
                    json={
                        "model": "llama-3.1-8b-instant",
                        "temperature": 0.2,
                        "response_format": {"type": "json_object"},
                        "messages": [
                            {"role": "system", "content": system_prompt},
                            {"role": "user", "content": user_prompt},
                        ],
                    },
                )
                resp.raise_for_status()
                raw = resp.json()["choices"][0]["message"]["content"]
                provider = "groq_patient_qa"
            else:
                ollama_messages = (
                    [{"role": "user", "content": user_prompt}]
                    if settings.ollama_model.startswith("carerakho")
                    else [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_prompt},
                    ]
                )
                resp = await client.post(
                    f"{ollama_url}/api/chat",
                    json={
                        "model": settings.ollama_model,
                        "stream": False,
                        "format": "json",
                        "keep_alive": "10m",
                        "options": {"num_ctx": 1536, "num_predict": 220, "temperature": 0.2},
                        "messages": ollama_messages,
                    },
                )
                resp.raise_for_status()
                raw = resp.json()["message"]["content"]
                provider = "ollama_patient_qa"

            match = re.search(r"\{.*\}", raw, re.DOTALL)
            parsed = json.loads(match.group(0) if match else raw)
            reply_en = str(parsed.get("reply_en") or "").strip() or fallback_en
            reply_hi = str(parsed.get("reply_hi") or "").strip() or fallback_hi
            return reply_en, reply_hi, provider
    except Exception:
        return fallback_en, fallback_hi, "local_patient_context"
