"""Isolated No-Login Sample Patient Continuity Demo (/api/v1/demo/*).

Strict Guarantees:
1. Completely isolated namespace ('demo_state:*' keys only): NEVER reads or writes
   real CareProfile, User, Prescription, DoseEvent, Clinic, or CareInboxItem records.
2. Separate from Flagsmith: no feature flag gates safety, access control, or rate limits.
3. Fictional data only (Kanta Devi, age 67, Fictional Sample Patient) with zero real
   phone numbers, zero outbound messages/calls, and zero login wall.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.database import get_db
from app.core.security import enforce_rate_limit
from app.db.models import AppSetting

router = APIRouter(prefix="/api/v1/demo", tags=["sample-demo"])

DEMO_BOUNDARY_NOTICE = (
    "Fictional Demo Mode Only — Sample Patient (Kanta Devi, 67). Isolated from real accounts "
    "and clinical records. No 24/7 emergency monitoring or real outbound calls."
)


class DemoSessionCreateRequest(BaseModel):
    reset: bool = False


class DemoCallStepRequest(BaseModel):
    session_id: str = Field(..., min_length=6, max_length=64)
    action: str = Field(
        ...,
        pattern="^(start|verify_identity|replay|speak|keypad|confirm_readback|silence|disconnect|reset)$",
    )
    utterance: str = Field(default="", max_length=400)
    keypad_digit: str = Field(default="", max_length=4)
    identity_digits: str = Field(default="", max_length=12)


class DemoClinicRouteRequest(BaseModel):
    session_id: str = Field(..., min_length=6, max_length=64)
    inbox_id: str = Field(..., min_length=2, max_length=64)
    owner_name: str = Field(default="Dr. Ananya Rao", min_length=2, max_length=120)
    status: str = Field(default="scheduled", pattern="^(open|scheduled|in_progress|closed)$")
    expected_response_window: str = Field(
        default="Today 05:00 PM OPD Slot (Not 24/7)", min_length=2, max_length=120
    )
    routing_note: str = Field(default="Callback slot confirmed", max_length=255)


class DemoDoctorReplyRequest(BaseModel):
    session_id: str = Field(..., min_length=6, max_length=64)
    inbox_id: str = Field(..., min_length=2, max_length=64)
    reply_text: str = Field(..., min_length=2, max_length=1500)
    create_instruction: bool = True
    instruction_title: str = Field(default="Updated BP Morning Guidance", max_length=160)
    diet_notes: str = Field(
        default="Keep morning tea light; low-salt home lunch; avoid pickle/papad.", max_length=800
    )
    change_summary: str = Field(default="Clinician clarified morning intake window", max_length=255)


def _initial_demo_state(session_id: str) -> dict[str, object]:
    now_iso = datetime.now(UTC).isoformat()
    return {
        "session_id": session_id,
        "namespace": "isolated_demo",
        "disclaimer": DEMO_BOUNDARY_NOTICE,
        "clinic": {
            "name": "Asha Continuity Polyclinic (Fictional Sample)",
            "doctor_name": "Dr. Ananya Rao (MD Medicine)",
        },
        "patient": {
            "display_name": "Kanta Devi (Sample)",
            "age": 67,
            "preferred_language": "hinglish",
            "recent_visit_reason": "Post-OPD Blood Pressure Review",
            "last_verified_prescription": {
                "reference_code": "SAMPLE-RX-401",
                "doctor_name": "Dr. Ananya Rao",
                "verified_at": now_iso,
                "verification_status": "verified",
                "medicines": [
                    {
                        "brand_name": "Amlong 5",
                        "salts": ["amlodipine"],
                        "strength": "5 mg",
                        "slot": "Morning 08:00 AM",
                        "timing_instruction": "After breakfast",
                    }
                ],
            },
        },
        "call_state": {
            "identity_verified": False,
            "step": "identity_check",
            "prompt_hi": (
                "Namaste! Main Asha Clinic se CareRakho bol rahi hoon. "
                "Kripya apni pehchan confirm karne ke liye '67' ya 'Verify' dabayein."
            ),
            "prompt_en": (
                "Namaste! Calling from Asha Clinic via CareRakho. "
                "On real calls we verify identity before disclosing medicine names. Tap Verify Identity to proceed."
            ),
            "outcome": "pending",
            "pending_readback": False,
            "confirmed_recorded_once": False,
            "dose_status": "scheduled",
            "transcript_history": [],
        },
        "instructions": [
            {
                "id": "sample-inst-v1",
                "version": 1,
                "supersedes_id": None,
                "title": "Morning Blood Pressure & Diet Guidance",
                "instruction_text": "Take Amlong 5 mg once every morning after light breakfast with water.",
                "diet_notes": "Low-salt home food; avoid extra pickle/papad; drink adequate water.",
                "change_summary": "Initial post-visit clinician instruction",
                "author": "Dr. Ananya Rao (Doctor)",
                "source": "clinician_approved",
                "verification_status": "verified",
                "created_at": now_iso,
            }
        ],
        "timeline": [
            {
                "id": "tl-rx-init",
                "category": "prescription",
                "title": "Verified Rx SAMPLE-RX-401 — Dr. Ananya Rao",
                "body": "Amlong 5 mg (Morning after breakfast)",
                "author": "Dr. Ananya Rao",
                "source": "clinician_approved",
                "verification_status": "verified",
                "timestamp": now_iso,
            },
            {
                "id": "tl-inst-v1",
                "category": "clinician_instruction",
                "title": "Morning Blood Pressure & Diet Guidance (v1)",
                "body": "Take Amlong 5 mg once every morning after light breakfast with water.",
                "diet_notes": "Low-salt home food; avoid extra pickle/papad; drink adequate water.",
                "author": "Dr. Ananya Rao (Doctor)",
                "source": "clinician_approved",
                "verification_status": "verified",
                "timestamp": now_iso,
            },
        ],
        "inbox": [],
    }


async def _load_demo_state(db: AsyncSession, session_id: str) -> dict[str, object]:
    key = f"demo_state:{session_id}"
    row = await db.get(AppSetting, key)
    if row is None or not row.value:
        state = _initial_demo_state(session_id)
        db.add(AppSetting(key=key, value=json.dumps(state), updated_at=datetime.now(UTC)))
        await db.commit()
        return state
    return json.loads(row.value)


async def _save_demo_state(db: AsyncSession, session_id: str, state: dict[str, object]) -> None:
    key = f"demo_state:{session_id}"
    row = await db.get(AppSetting, key)
    encoded = json.dumps(state)
    if row is None:
        db.add(AppSetting(key=key, value=encoded, updated_at=datetime.now(UTC)))
    else:
        row.value = encoded
        row.updated_at = datetime.now(UTC)
    await db.commit()


@router.post("/session")
async def create_or_reset_demo_session(
    request: Request,
    payload: DemoSessionCreateRequest | None = None,
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    """Create a fresh isolated fictional sample session with zero login or real DB access."""
    enforce_rate_limit(
        request,
        settings,
        bucket="demo_session",
        limit=settings.rate_limit_demo_max,
        window_seconds=settings.rate_limit_window_seconds,
    )
    sid = f"demo-{uuid4().hex[:12]}"
    state = _initial_demo_state(sid)
    await _save_demo_state(db, sid, state)
    return _format_demo_views(state)


def _format_demo_views(state: dict[str, object]) -> dict[str, object]:
    inbox = list(state.get("inbox") or [])
    patient_name = str((state.get("patient") or {}).get("display_name", "Kanta Devi (Sample)"))
    reception_view = [
        {
            "id": item["id"],
            "patient_display_name": patient_name,
            "category": item["category"],
            "status": item["status"],
            "priority": item["priority"],
            "owner_name": item["owner_name"],
            "expected_response_window": item["expected_response_window"],
            "routing_note": item.get("routing_note", ""),
            "clinical_redacted": True,
            "patient_message": None,
            "clinician_reply": None,
        }
        for item in inbox
    ]
    return {
        **state,
        "reception_inbox_view": reception_view,
        "flagsmith_independent": True,
    }


@router.get("/state")
async def get_demo_state(
    request: Request,
    session_id: str = Query(..., min_length=6, max_length=64),
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    """Read isolated fictional demo state + Sample Doctor & Reception views."""
    enforce_rate_limit(
        request,
        settings,
        bucket="demo_read",
        limit=settings.rate_limit_demo_max,
        window_seconds=settings.rate_limit_window_seconds,
        actor_id=session_id,
    )
    if not session_id.startswith("demo-"):
        raise HTTPException(status_code=400, detail="Invalid isolated demo session identifier.")
    state = await _load_demo_state(db, session_id)
    return _format_demo_views(state)


@router.post("/call/step")
async def demo_call_step(
    payload: DemoCallStepRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    """Run one Hindi/Hinglish phone check-in turn with strict read-back confirmation & pending rules."""
    enforce_rate_limit(
        request,
        settings,
        bucket="demo_call",
        limit=settings.rate_limit_demo_max,
        window_seconds=settings.rate_limit_window_seconds,
        actor_id=payload.session_id,
    )
    if not payload.session_id.startswith("demo-"):
        raise HTTPException(status_code=400, detail="Invalid isolated demo session identifier.")

    if payload.action == "reset":
        state = _initial_demo_state(payload.session_id)
        await _save_demo_state(db, payload.session_id, state)
        return _format_demo_views(state)

    state = await _load_demo_state(db, payload.session_id)
    cs = state["call_state"]
    timeline = state["timeline"]
    inbox = state["inbox"]
    now_iso = datetime.now(UTC).isoformat()

    if payload.action == "replay":
        cs["transcript_history"].append({"speaker": "system", "text": f"[Replay] {cs['prompt_hi']}"})
        await _save_demo_state(db, payload.session_id, state)
        return _format_demo_views(state)

    if payload.action in {"start", "verify_identity"}:
        if payload.action == "verify_identity":
            digits = payload.identity_digits.strip() or "67"
            if len(digits) < 2:
                raise HTTPException(status_code=400, detail="Enter 2+ digits to confirm fictional identity.")
            cs["identity_verified"] = True
            cs["step"] = "dose_question"
            cs["pending_readback"] = False
            cs["prompt_hi"] = (
                "Dhanyawad Kanta Devi ji. Kya aapne aaj subah ki Amlong 5mg (BP ki dawai) nashte ke baad le li hai? "
                "1: Haan le li, 2: Abhi leni hai, 3: Miss ho gayi, 9: Doctor se baat karni hai."
            )
            cs["prompt_en"] = (
                "Thank you. Have you taken today's morning Amlong 5mg after breakfast? "
                "Press 1 Taken, 2 Not yet, 3 Missed, 9 Request Clinic Callback."
            )
            cs["transcript_history"].append(
                {"speaker": "patient", "text": f"Identity verified ({digits})"}
            )
        await _save_demo_state(db, payload.session_id, state)
        return _format_demo_views(state)

    if not cs.get("identity_verified"):
        raise HTTPException(
            status_code=403,
            detail="Identity check must complete before medicine details are disclosed.",
        )

    if payload.action in {"silence", "disconnect"}:
        cs["outcome"] = "silence_no_answer"
        cs["pending_readback"] = False
        cs["dose_status"] = "unconfirmed_intake"
        cs["step"] = "unresolved"
        cs["prompt_hi"] = "Koi awaaz nahi aayi ya call kat gayi. Dawai ko TAKEN mark NAHI kiya gaya."
        cs["prompt_en"] = "Silence or disconnect — dose stays UNCONFIRMED (never marked taken)."
        cs["transcript_history"].append({"speaker": "system", "text": f"Call ended: {payload.action} -> unconfirmed"})
        await _save_demo_state(db, payload.session_id, state)
        return _format_demo_views(state)

    raw_utterance = payload.utterance.strip()
    lowered = raw_utterance.lower()
    digit = payload.keypad_digit.strip()

    if raw_utterance or digit:
        cs["transcript_history"].append(
            {"speaker": "patient", "text": raw_utterance or f"Keypad {digit}"}
        )

    # Explicit read-back confirmation path (idempotent: records taken ONCE!)
    if payload.action == "confirm_readback" or (
        cs.get("pending_readback") and (digit == "1" or any(k in lowered for k in ("confirm", "haan", "pakka", "yes")))
    ):
        if not cs.get("confirmed_recorded_once"):
            cs["confirmed_recorded_once"] = True
            cs["dose_status"] = "confirmed_intake"
            timeline.insert(
                0,
                {
                    "id": f"tl-taken-{len(timeline)+1}",
                    "category": "dose_report",
                    "title": "Amlong 5 mg (Morning) — confirmed_intake",
                    "body": "Confirmed by patient after explicit read-back on follow-up call.",
                    "author": "Kanta Devi (Sample)",
                    "source": "patient_reported",
                    "verification_status": "patient_reported",
                    "timestamp": now_iso,
                },
            )
        cs["outcome"] = "confirmed_taken"
        cs["pending_readback"] = False
        cs["step"] = "completed"
        cs["prompt_hi"] = "Shukriya! Subah ki Amlong 5mg patient-reported record mein save ho gayi hai."
        cs["prompt_en"] = "Confirmed! Morning Amlong 5mg recorded once with patient-reported provenance."
        await _save_demo_state(db, payload.session_id, state)
        return _format_demo_views(state)

    # Callback request (9 or callback/doctor phrase)
    if digit == "9" or any(k in lowered for k in ("callback", "doctor", "baat", "question", "sawal", "chakkar")):
        cs["outcome"] = "callback_requested"
        cs["pending_readback"] = False
        cs["step"] = "completed"
        item_id = f"demo-inbox-{len(inbox)+1}"
        inbox.insert(
            0,
            {
                "id": item_id,
                "category": "callback",
                "status": "open",
                "priority": "callback_due",
                "owner_name": "Dr. Ananya Rao",
                "expected_response_window": "Same clinic day / Next OPD session (Not 24/7)",
                "routing_note": "Auto-queued from sample phone call",
                "subject": "Sample Patient Requested Clinician Callback",
                "patient_message": raw_utterance or "Keypad 9: Doctor se subah ki goli ke baare mein baat karni hai.",
                "clinician_reply": "",
                "reply_verified_by_doctor": False,
                "created_at": now_iso,
            },
        )
        timeline.insert(
            0,
            {
                "id": f"tl-cb-{len(timeline)+1}",
                "category": "inbox_thread",
                "title": "Callback Requested — Routed to Clinic Inbox",
                "body": raw_utterance or "Patient pressed 9 for clinician callback.",
                "author": "Kanta Devi (Sample)",
                "source": "patient_reported",
                "verification_status": "open_question",
                "timestamp": now_iso,
            },
        )
        cs["prompt_hi"] = "Aapki callback request Clinic Inbox mein bhej di gayi hai (Not 24/7 emergency monitor)."
        cs["prompt_en"] = "Callback request logged in Clinic Inbox (Next OPD session — Not a 24/7 emergency monitor)."
        await _save_demo_state(db, payload.session_id, state)
        return _format_demo_views(state)

    # "Haan, abhi leni hai" / "baad mein" / "not yet" / keypad 2 -> MUST stay PENDING, NEVER taken!
    if digit == "2" or any(k in lowered for k in ("abhi leni", "baad mein", "not yet", "later", "shayad")):
        cs["outcome"] = "not_yet_taken"
        cs["pending_readback"] = False
        cs["dose_status"] = "scheduled"
        cs["step"] = "pending_follow_up"
        cs["prompt_hi"] = "Theek hai — abhi dose PENDING hi rakhi hai (TAKEN mark nahi hui). Nashte ke baad lijiye."
        cs["prompt_en"] = "Understood — dose remains PENDING (NOT marked taken). Take after breakfast."
        timeline.insert(
            0,
            {
                "id": f"tl-pending-{len(timeline)+1}",
                "category": "call_observation",
                "title": "Follow-up Call: Not Yet Taken (Remains Pending)",
                "body": raw_utterance or "Patient said 'abhi leni hai' (Keypad 2).",
                "author": "Kanta Devi (Sample)",
                "source": "patient_reported",
                "verification_status": "unconfirmed",
                "timestamp": now_iso,
            },
        )
        await _save_demo_state(db, payload.session_id, state)
        return _format_demo_views(state)

    # Explicit missed (keypad 3 / "miss" / "nahi li")
    if digit == "3" or any(k in lowered for k in ("miss", "nahi li", "bhool", "forgot")):
        cs["outcome"] = "explicitly_missed"
        cs["pending_readback"] = False
        cs["dose_status"] = "reported_missed"
        cs["step"] = "completed"
        cs["prompt_hi"] = "Chhooti hui dose note ho gayi hai. Double goli na lein."
        cs["prompt_en"] = "Reported missed logged. Do not double the next dose."
        timeline.insert(
            0,
            {
                "id": f"tl-missed-{len(timeline)+1}",
                "category": "dose_report",
                "title": "Amlong 5 mg (Morning) — reported_missed",
                "body": raw_utterance or "Keypad 3: Reported missed",
                "author": "Kanta Devi (Sample)",
                "source": "patient_reported",
                "verification_status": "patient_reported",
                "timestamp": now_iso,
            },
        )
        await _save_demo_state(db, payload.session_id, state)
        return _format_demo_views(state)

    # Clear taken report -> requires explicit READ-BACK confirmation before marking taken!
    if digit == "1" or any(k in lowered for k in ("le li", "li hai", "taken", "khaa li")):
        cs["outcome"] = "awaiting_readback"
        cs["pending_readback"] = True
        cs["step"] = "readback_confirm"
        cs["prompt_hi"] = (
            "Read-Back Confirm: Aapne kaha ki aapne aaj subah ki Amlong 5mg le li hai. "
            "Confirm karne ke liye 'Confirm' dabayein ya 1 dabayein."
        )
        cs["prompt_en"] = (
            "Read-Back Confirm: You reported taking today's Amlong 5mg. "
            "Tap Confirm Read-Back (or press 1) to record intake."
        )
        await _save_demo_state(db, payload.session_id, state)
        return _format_demo_views(state)

    cs["outcome"] = "unresolved_ambiguous"
    cs["pending_readback"] = False
    cs["prompt_hi"] = "Spasht jawaab nahi mila — dose abhi bhi PENDING/unresolved hai. Kripya 1, 2, 3 ya 9 chunein."
    cs["prompt_en"] = "Response unclear — dose stays unresolved. Choose 1 Taken, 2 Not yet, 3 Missed, or 9 Callback."
    await _save_demo_state(db, payload.session_id, state)
    return _format_demo_views(state)


@router.post("/clinic/route")
async def demo_route_inbox(
    payload: DemoClinicRouteRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    """Route/schedule callback inside isolated demo namespace (visible to Sample Doctor & Reception)."""
    enforce_rate_limit(
        request,
        settings,
        bucket="demo_clinic",
        limit=settings.rate_limit_demo_max,
        window_seconds=settings.rate_limit_window_seconds,
        actor_id=payload.session_id,
    )
    state = await _load_demo_state(db, payload.session_id)
    for item in state["inbox"]:
        if item["id"] == payload.inbox_id:
            item["owner_name"] = payload.owner_name.strip()
            item["status"] = payload.status
            item["expected_response_window"] = payload.expected_response_window.strip()
            item["routing_note"] = payload.routing_note.strip()
            break
    else:
        raise HTTPException(status_code=404, detail="Demo inbox item not found.")
    await _save_demo_state(db, payload.session_id, state)
    return _format_demo_views(state)


@router.post("/clinic/reply")
async def demo_doctor_reply(
    payload: DemoDoctorReplyRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    """Sample doctor replies and optionally issues a versioned instruction (keeping earlier versions)."""
    enforce_rate_limit(
        request,
        settings,
        bucket="demo_clinic",
        limit=settings.rate_limit_demo_max,
        window_seconds=settings.rate_limit_window_seconds,
        actor_id=payload.session_id,
    )
    state = await _load_demo_state(db, payload.session_id)
    now_iso = datetime.now(UTC).isoformat()
    matched = next((i for i in state["inbox"] if i["id"] == payload.inbox_id), None)
    if matched is None:
        raise HTTPException(status_code=404, detail="Demo inbox item not found.")

    matched["clinician_reply"] = payload.reply_text.strip()
    matched["reply_verified_by_doctor"] = True
    matched["status"] = "closed"

    state["timeline"].insert(
        0,
        {
            "id": f"tl-doc-reply-{len(state['timeline'])+1}",
            "category": "clinician_reply",
            "title": "Clinician Reply Approved — Dr. Ananya Rao",
            "body": payload.reply_text.strip(),
            "author": "Dr. Ananya Rao (Doctor)",
            "source": "clinician_approved",
            "verification_status": "verified",
            "timestamp": now_iso,
        },
    )

    if payload.create_instruction:
        prev = state["instructions"][0] if state["instructions"] else None
        if prev:
            prev["verification_status"] = "superseded"
        next_ver = (prev["version"] + 1) if prev else 1
        new_inst = {
            "id": f"sample-inst-v{next_ver}",
            "version": next_ver,
            "supersedes_id": prev["id"] if prev else None,
            "title": payload.instruction_title.strip(),
            "instruction_text": payload.reply_text.strip(),
            "diet_notes": payload.diet_notes.strip(),
            "change_summary": payload.change_summary.strip(),
            "author": "Dr. Ananya Rao (Doctor)",
            "source": "clinician_approved",
            "verification_status": "verified",
            "created_at": now_iso,
        }
        state["instructions"].insert(0, new_inst)
        state["timeline"].insert(
            0,
            {
                "id": f"tl-inst-v{next_ver}",
                "category": "clinician_instruction",
                "title": f"{new_inst['title']} (v{next_ver})",
                "body": new_inst["instruction_text"],
                "diet_notes": new_inst["diet_notes"],
                "what_changed": new_inst["change_summary"],
                "author": new_inst["author"],
                "source": "clinician_approved",
                "verification_status": "verified",
                "timestamp": now_iso,
            },
        )

    await _save_demo_state(db, payload.session_id, state)
    return _format_demo_views(state)
