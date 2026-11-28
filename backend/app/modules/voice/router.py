"""Voice Gateway routes supporting Hindi, Hinglish, and English with safety readbacks."""

from datetime import UTC, date, datetime

from fastapi import APIRouter, Depends, File, Form, UploadFile
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import record_audit_log
from app.core.config import Settings, get_settings
from app.core.database import get_db
from app.db.models import (
    CareProfile,
    DoseEvent,
    MedicationRegimen,
    PatientAllergy,
    SafetyAlert,
    SymptomLog,
)
from app.modules.carecircle.permissions import assert_profile_access
from app.modules.carerecovery.rules import resolve_dose_transition
from app.modules.caresafe.rules import evaluate_symptom_red_flags
from app.modules.voice.adapters import (
    answer_patient_query,
    parse_voice_intent,
    transcribe_audio_bytes,
)

router = APIRouter(prefix="/api/v1/voice", tags=["voice"])


async def execute_voice_turn(
    *,
    db: AsyncSession,
    settings: Settings,
    care_profile_id: str,
    actor_user_id: str,
    transcript: str = "",
    audio_bytes: bytes | None = None,
    audio_filename: str = "voice.webm",
    auto_commit: bool = True,
) -> dict[str, object]:
    """Core omnichannel voice/text pipeline shared across Web, WhatsApp, Telegram, Call, and MCP."""
    profile: CareProfile = await assert_profile_access(
        db, actor_user_id, care_profile_id, required_permission="can_view_adherence"
    )

    stt_provider = "client_or_text"
    stt_notice: str | None = None
    final_transcript = transcript.strip()

    if not final_transcript and audio_bytes:
        stt_res = await transcribe_audio_bytes(audio_bytes, audio_filename, settings)
        final_transcript = stt_res.transcript
        stt_provider = stt_res.provider
        stt_notice = stt_res.notice

    if not final_transcript:
        return {
            "transcript": "",
            "stt_provider": stt_provider,
            "intent": "no_speech",
            "needs_confirmation": False,
            "is_urgent": False,
            "reply_en": stt_notice or "I didn't hear anything. Tap the mic or a quick voice button.",
            "reply_hi": stt_notice or "आवाज़ सुनाई नहीं दी। माइक दबाकर फिर बोलें या बटन चुनें।",
            "notice": stt_notice,
            "candidate_doses": [],
            "urgent_guidance": None,
        }

    parsed = await parse_voice_intent(final_transcript, settings)

    # 1. Urgent red-flag bypasses casual chat immediately
    if parsed.is_red_flag:
        _, reasons, finding = evaluate_symptom_red_flags(final_transcript)
        symptom = SymptomLog(
            care_profile_id=care_profile_id,
            raw_text=final_transcript,
            detected_symptoms_json=reasons,
            is_red_flag=True,
            provenance="patient_reported",
        )
        db.add(symptom)
        alert_payload = None
        if finding is not None:
            alert = SafetyAlert(
                care_profile_id=care_profile_id,
                alert_type=finding.alert_type,
                severity=finding.severity,
                title=finding.title,
                message_en=finding.message_en,
                message_hi=finding.message_hi,
                source_citation=finding.source_citation,
            )
            db.add(alert)
            await db.flush()
            alert_payload = {
                "id": alert.id,
                "title": alert.title,
                "message_en": alert.message_en,
                "message_hi": alert.message_hi,
                "emergency_contact": profile.emergency_contact,
            }

        await record_audit_log(
            db,
            actor_user_id=actor_user_id,
            care_profile_id=care_profile_id,
            action="voice_red_flag_escalated",
            resource_type="symptom_log",
            resource_id=symptom.id,
            details={"reasons": reasons, "transcript": final_transcript},
        )
        await db.commit()
        return {
            "transcript": final_transcript,
            "stt_provider": stt_provider,
            "nlu_provider": parsed.provider,
            "intent": "emergency",
            "needs_confirmation": False,
            "is_urgent": True,
            "reply_en": alert_payload["message_en"] if alert_payload else "Please seek urgent medical care.",
            "reply_hi": alert_payload["message_hi"] if alert_payload else "तुरंत डॉक्टर या 112 से संपर्क करें।",
            "notice": stt_notice,
            "candidate_doses": [],
            "urgent_guidance": alert_payload,
        }

    today = date.today()
    regimens = list(
        (
            await db.scalars(
                select(MedicationRegimen).where(
                    MedicationRegimen.care_profile_id == care_profile_id,
                    MedicationRegimen.is_active.is_(True),
                )
            )
        ).all()
    )
    reg_map = {r.id: r for r in regimens}
    today_doses = list(
        (
            await db.scalars(
                select(DoseEvent).where(
                    DoseEvent.care_profile_id == care_profile_id,
                    DoseEvent.scheduled_date == today,
                )
            )
        ).all()
    )

    # 2. Ambiguous response MUST stay unconfirmed (never auto-confirm!)
    if parsed.intent == "ambiguous_intake":
        return {
            "transcript": final_transcript,
            "stt_provider": stt_provider,
            "nlu_provider": parsed.provider,
            "intent": "ambiguous_intake",
            "needs_confirmation": True,
            "is_urgent": False,
            "reply_en": "No problem—I have kept your dose marked Unconfirmed. Tell me once you actually take it.",
            "reply_hi": "ठीक है — मैंने आपकी दवाई अभी अनकन्फ़र्म (बाक़ी) रखी है। जब आप ले लें तब 'हाँ, दवाई ले ली' दबाएँ।",
            "notice": stt_notice,
            "candidate_doses": [
                {
                    "id": d.id,
                    "brand_name": reg_map[d.regimen_id].brand_name if d.regimen_id in reg_map else "Medicine",
                    "slot_label": d.slot_label,
                    "status": d.status,
                }
                for d in today_doses
                if d.status in {"scheduled", "unconfirmed_intake"}
            ],
            "urgent_guidance": None,
        }

    # 3. Confirm or Miss Intake
    if parsed.intent in {"confirm_intake", "report_missed"}:
        pending = [
            d for d in today_doses if d.status in {"scheduled", "unconfirmed_intake"}
        ]
        if parsed.slot_hint:
            slot_matches = [d for d in pending if d.slot_label == parsed.slot_hint]
            if slot_matches:
                pending = slot_matches

        if not pending:
            return {
                "transcript": final_transcript,
                "stt_provider": stt_provider,
                "nlu_provider": parsed.provider,
                "intent": parsed.intent,
                "needs_confirmation": False,
                "is_urgent": False,
                "reply_en": "All scheduled doses for this slot are already logged.",
                "reply_hi": "इस समय की सभी दवाइयाँ पहले ही दर्ज हो चुकी हैं।",
                "notice": stt_notice,
                "candidate_doses": [],
                "urgent_guidance": None,
            }

        action = "confirm" if parsed.intent == "confirm_intake" else "miss"
        med_names = ", ".join(
            reg_map[d.regimen_id].brand_name for d in pending if d.regimen_id in reg_map
        )
        slot_display = parsed.slot_hint or pending[0].slot_label

        if auto_commit:
            now = datetime.now(UTC)
            for d in pending:
                prev = d.status
                d.status = resolve_dose_transition(d.status, action)
                d.confirmation_source = "voice"
                d.logged_at = now
                reg = reg_map.get(d.regimen_id)
                if (
                    d.status == "confirmed_intake"
                    and prev != "confirmed_intake"
                    and reg is not None
                    and reg.remaining_units is not None
                    and reg.remaining_units > 0
                ):
                    reg.remaining_units -= 1
            if action == "miss":
                db.add(
                    SafetyAlert(
                        care_profile_id=care_profile_id,
                        alert_type="missed_dose",
                        severity="info",
                        title=f"Voice Check-In: Missed {slot_display} dose",
                        message_en=f"{profile.display_name} reported missing {med_names}.",
                        message_hi=f"{profile.display_name} ne {med_names} miss hone ki jaankari di.",
                        source_citation="CareRecovery Voice Check-In",
                    )
                )
            await record_audit_log(
                db,
                actor_user_id=actor_user_id,
                care_profile_id=care_profile_id,
                action=f"voice_{action}_logged",
                resource_type="dose_event",
                resource_id=pending[0].id,
                details={"dose_ids": [d.id for d in pending], "transcript": final_transcript},
            )
            await db.commit()

            if action == "confirm":
                slot_hi = {"morning": "सुबह", "afternoon": "दोपहर", "night": "रात"}.get(slot_display, "आज")
                return {
                    "transcript": final_transcript,
                    "stt_provider": stt_provider,
                    "nlu_provider": parsed.provider,
                    "intent": parsed.intent,
                    "needs_confirmation": False,
                    "is_urgent": False,
                    "reply_en": f"Confirmed {slot_display} intake for {med_names}.",
                    "reply_hi": f"✅ बहुत बढ़िया! {slot_hi} की {med_names} दर्ज (कन्फ़र्म) हो गई है।",
                    "notice": stt_notice,
                    "candidate_doses": [],
                    "urgent_guidance": None,
                }
            return {
                "transcript": final_transcript,
                "stt_provider": stt_provider,
                "nlu_provider": parsed.provider,
                "intent": parsed.intent,
                "needs_confirmation": False,
                "is_urgent": False,
                "reply_en": f"Logged {med_names} as missed and notified CareCircle. Do not double your next dose.",
                "reply_hi": f"⚠️ {med_names} छूटी हुई (मिस) दर्ज की गई है और परिवार को सूचना भेज दी है। अगली बार दोगुनी गोली न लें।",
                "notice": stt_notice,
                "candidate_doses": [],
                "urgent_guidance": None,
            }

    # 4. Explain Prescription / Active Medicines
    if parsed.intent == "explain_rx":
        if not regimens:
            return {
                "transcript": final_transcript,
                "stt_provider": stt_provider,
                "nlu_provider": parsed.provider,
                "intent": "explain_rx",
                "needs_confirmation": False,
                "is_urgent": False,
                "reply_en": "No verified active medicines yet. Add or verify your prescription first.",
                "reply_hi": "अभी कोई सत्यापित दवाई चालू नहीं है। पहले अपनी पर्ची या दवाई जोड़ें।",
                "notice": stt_notice,
                "candidate_doses": [],
                "urgent_guidance": None,
            }

        en_lines = [f"{r.brand_name}: {r.purpose_en} ({r.timing_instruction})" for r in regimens[:3]]
        hi_lines = [f"{r.brand_name}: {r.purpose_hi} ({r.timing_instruction})" for r in regimens[:3]]
        return {
            "transcript": final_transcript,
            "stt_provider": stt_provider,
            "nlu_provider": parsed.provider,
            "intent": "explain_rx",
            "needs_confirmation": False,
            "is_urgent": False,
            "reply_en": "Your active medicines: " + " | ".join(en_lines),
            "reply_hi": "आपकी चालू दवाइयाँ: " + " | ".join(hi_lines),
            "notice": stt_notice,
            "candidate_doses": [],
            "urgent_guidance": None,
        }

    # 5. Patient-aware Q&A ("Aaj kaunsi dawai leni hai?", "Abhi khana khalu?", allergies) & General Health Q&A
    if parsed.intent in {"ask_schedule", "ask_meal_timing", "ask_profile_health", "general_health"}:
        allergies = list(
            (
                await db.scalars(
                    select(PatientAllergy).where(PatientAllergy.care_profile_id == care_profile_id)
                )
            ).all()
        )
        patient_context = {
            "display_name": profile.display_name,
            "age": profile.age,
            "conditions": profile.conditions_json,
            "allergies": [a.substance_name for a in allergies],
            "emergency_contact": profile.emergency_contact,
            "pending_doses": [
                {
                    "brand_name": reg_map[d.regimen_id].brand_name if d.regimen_id in reg_map else "Medicine",
                    "slot_label": d.slot_label,
                    "scheduled_time_label": d.scheduled_time_label,
                    "timing_instruction": reg_map[d.regimen_id].timing_instruction if d.regimen_id in reg_map else "After food",
                    "purpose_en": reg_map[d.regimen_id].purpose_en if d.regimen_id in reg_map else "",
                }
                for d in today_doses
                if d.status in {"scheduled", "unconfirmed_intake"}
            ],
            "confirmed_doses": [
                {
                    "brand_name": reg_map[d.regimen_id].brand_name if d.regimen_id in reg_map else "Medicine",
                    "slot_label": d.slot_label,
                }
                for d in today_doses
                if d.status == "confirmed_intake"
            ],
            "active_regimens": [
                {
                    "brand_name": r.brand_name,
                    "salts": r.normalized_salts_json,
                    "strength": r.strength,
                    "purpose_en": r.purpose_en,
                    "timing_instruction": r.timing_instruction,
                    "remaining_units": r.remaining_units,
                    "course_type": r.course_type,
                }
                for r in regimens
            ],
        }
        reply_en, reply_hi, qa_provider = await answer_patient_query(
            final_transcript, parsed.intent, patient_context, settings
        )
        return {
            "transcript": final_transcript,
            "stt_provider": stt_provider,
            "nlu_provider": qa_provider,
            "intent": parsed.intent,
            "needs_confirmation": False,
            "is_urgent": False,
            "reply_en": reply_en,
            "reply_hi": reply_hi,
            "notice": stt_notice,
            "candidate_doses": [],
            "urgent_guidance": None,
        }

    # 6. Non-urgent symptom or fallback prompt
    if parsed.intent == "report_symptom":
        symptom = SymptomLog(
            care_profile_id=care_profile_id,
            raw_text=final_transcript,
            detected_symptoms_json=["non_urgent_symptom_reported"],
            is_red_flag=False,
            provenance="patient_reported",
        )
        db.add(symptom)
        await db.commit()
        return {
            "transcript": final_transcript,
            "stt_provider": stt_provider,
            "nlu_provider": parsed.provider,
            "intent": "report_symptom",
            "needs_confirmation": False,
            "is_urgent": False,
            "reply_en": "I noted how you are feeling. If symptoms worsen or feel unusual, contact your doctor.",
            "reply_hi": "मैंने आपकी तबीयत नोट कर ली है। अगर तकलीफ़ बढ़े तो डॉक्टर से तुरंत बात करें।",
            "notice": stt_notice,
            "candidate_doses": [],
            "urgent_guidance": None,
        }

    return {
        "transcript": final_transcript,
        "stt_provider": stt_provider,
        "nlu_provider": parsed.provider,
        "intent": "unknown",
        "needs_confirmation": False,
        "is_urgent": False,
        "reply_en": "Try saying: 'Yes I took my morning medicine', 'I missed my dose', or 'Explain my prescription'.",
        "reply_hi": "आप बोल या लिख सकते हैं: 'हाँ सुबह की दवाई ले ली', 'गोली भूल गया', या 'मेरी दवाई समझाओ'।",
        "notice": stt_notice,
        "candidate_doses": [],
        "urgent_guidance": None,
    }


@router.post("/turn")
async def process_voice_turn(
    care_profile_id: str = Form(...),
    actor_user_id: str = Form(...),
    language: str = Form("hinglish"),
    transcript: str = Form(""),
    auto_commit: bool = Form(True),
    audio: UploadFile | None = File(default=None),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    """Process audio or transcript through STT -> Red-Flag Guard -> Intent -> Safe Readback."""
    del language
    audio_bytes = await audio.read() if (not transcript.strip() and audio is not None) else None
    return await execute_voice_turn(
        db=db,
        settings=settings,
        care_profile_id=care_profile_id,
        actor_user_id=actor_user_id,
        transcript=transcript,
        audio_bytes=audio_bytes,
        audio_filename=(audio.filename if audio else None) or "voice.webm",
        auto_commit=auto_commit,
    )
