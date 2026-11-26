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
    if any(k in lowered for k in ("subah", "morning", "nashte", "breakfast")):
        return "morning"
    if any(k in lowered for k in ("dopahar", "afternoon", "lunch")):
        return "afternoon"
    if any(k in lowered for k in ("raat", "night", "dinner", "sone")):
        return "night"
    return None


def parse_intent_deterministically(transcript: str) -> ParsedVoiceIntent:
    """Parse Hindi, Hinglish, and English voice phrases cleanly with zero LLM dependency."""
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
    if any(k in lowered for k in ("shayad", "baad mein", "later", "maybe", "pata nahi", "not sure")):
        return ParsedVoiceIntent(
            intent="ambiguous_intake",
            confidence=0.85,
            slot_hint=slot_hint,
            medicine_hint=None,
            is_red_flag=False,
            red_flag_reasons=[],
            provider="local_deterministic",
        )

    if any(k in lowered for k in ("bhool", "miss", "nahi li", "not taken", "forgot", "skip")):
        return ParsedVoiceIntent(
            intent="report_missed",
            confidence=0.92,
            slot_hint=slot_hint,
            medicine_hint=None,
            is_red_flag=False,
            red_flag_reasons=[],
            provider="local_deterministic",
        )

    if any(k in lowered for k in ("samjha", "explain", "prescription", "parchi", "kis liye", "kya hai", "sasti", "generic")):
        return ParsedVoiceIntent(
            intent="explain_rx",
            confidence=0.90,
            slot_hint=slot_hint,
            medicine_hint=None,
            is_red_flag=False,
            red_flag_reasons=[],
            provider="local_deterministic",
        )

    if any(k in lowered for k in ("haan", "le li", "kha li", "taken", "took", "done", "done with")):
        return ParsedVoiceIntent(
            intent="confirm_intake",
            confidence=0.92,
            slot_hint=slot_hint,
            medicine_hint=None,
            is_red_flag=False,
            red_flag_reasons=[],
            provider="local_deterministic",
        )

    if any(k in lowered for k in ("dard", "bukhar", "fever", "headache", "pain", "acidity", "tabiyat")):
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
        intent="unknown",
        confidence=0.40,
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
                "GROQ_API_KEY not set — browser Speech Recognition or quick Hinglish voice "
                "scenarios work without any key. Add GROQ_API_KEY to enable server Whisper STT."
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
    except Exception as exc:
        return TranscriptionResult(
            transcript="",
            provider="groq_error_fallback",
            key_configured=True,
            notice=f"Cloud Whisper unavailable ({type(exc).__name__}); please use browser mic or text input.",
        )


async def parse_voice_intent(transcript: str, settings: Settings) -> ParsedVoiceIntent:
    """Run CareSafe deterministic emergency guard first, then optional Groq/Ollama or local NLU."""
    deterministic = parse_intent_deterministically(transcript)
    if deterministic.is_red_flag:
        return deterministic

    # If deterministic matcher already found a high-confidence intent, avoid unnecessary LLM latency.
    if deterministic.confidence >= 0.85:
        return deterministic

    api_key = settings.groq_api_key.strip()
    if not api_key:
        return deterministic

    prompt = (
        "Classify this Indian patient voice utterance into strict JSON with keys: "
        'intent ("confirm_intake"|"report_missed"|"ambiguous_intake"|"report_symptom"|"explain_rx"|"unknown"), '
        'slot_hint ("morning"|"afternoon"|"night"|null), confidence (0..1). '
        f"Utterance: {json.dumps(transcript)}"
    )
    try:
        async with httpx.AsyncClient(timeout=12.0) as client:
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
            match = re.search(r"\{.*\}", raw, re.DOTALL)
            parsed = json.loads(match.group(0) if match else raw)
            intent = str(parsed.get("intent", deterministic.intent))
            if intent not in {
                "confirm_intake",
                "report_missed",
                "ambiguous_intake",
                "report_symptom",
                "explain_rx",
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
                provider="groq_llama_3_1_8b",
            )
    except Exception:
        return deterministic
