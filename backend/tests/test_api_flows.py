"""Async FastAPI integration tests covering zero-key boot, CareSafe gates, CareCircle consent, and voice."""

import pytest
from httpx import AsyncClient


@pytest.mark.asyncio
async def test_zero_key_system_status_and_multi_patient_family_overview(
    api_client: AsyncClient,
) -> None:
    health = await api_client.get("/healthz")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"

    status_resp = await api_client.get("/api/v1/system/status")
    assert status_resp.status_code == 200
    assert status_resp.json()["ai"]["mode"] == "local_safe_mode"

    # Priya is BOTH a caregiver (for Ramesh & Sunita) AND a patient (My Health: Thyronorm)
    priya_family = await api_client.get("/api/v1/family/overview", params={"actor_user_id": "priya"})
    assert priya_family.status_code == 200
    members = priya_family.json()["members"]
    slugs = {m["slug"] for m in members}
    assert slugs == {"ramesh", "sunita", "priya"}
    priya_card = next(m for m in members if m["slug"] == "priya")
    assert priya_card["is_owner"] is True
    assert priya_card["relationship_label"] == "My Health"


@pytest.mark.asyncio
async def test_consent_revocation_immediately_blocks_caregiver_access(
    api_client: AsyncClient,
) -> None:
    ramesh_family = await api_client.get(
        "/api/v1/family/overview", params={"actor_user_id": "ramesh"}
    )
    data = ramesh_family.json()
    ramesh_user_id = data["active_actor"]["id"]
    ramesh_card = next(m for m in data["members"] if m["slug"] == "ramesh")
    priya_grant_id = ramesh_card["caregiver_grants"][0]["membership_id"]

    priya_overview = await api_client.get(
        "/api/v1/family/overview", params={"actor_user_id": "priya"}
    )
    priya_user_id = priya_overview.json()["active_actor"]["id"]

    # Before revocation: Priya can view Ramesh's adherence
    before = await api_client.get(
        f"/api/v1/profiles/{ramesh_card['care_profile_id']}/today",
        params={"actor_user_id": priya_user_id},
    )
    assert before.status_code == 200

    # Ramesh revokes Priya's consent
    revoke = await api_client.patch(
        f"/api/v1/family/consents/{priya_grant_id}",
        json={"actor_user_id": ramesh_user_id, "status": "revoked"},
    )
    assert revoke.status_code == 200
    assert revoke.json()["status"] == "revoked"

    # Immediately blocked on next request
    after = await api_client.get(
        f"/api/v1/profiles/{ramesh_card['care_profile_id']}/today",
        params={"actor_user_id": priya_user_id},
    )
    assert after.status_code == 403


@pytest.mark.asyncio
async def test_allergy_sample_rx_blocked_and_zero_key_upload_graceful(
    api_client: AsyncClient,
) -> None:
    ramesh_family = await api_client.get(
        "/api/v1/family/overview", params={"actor_user_id": "ramesh"}
    )
    ramesh_id = ramesh_family.json()["active_actor"]["id"]
    ramesh_profile_id = next(
        m["care_profile_id"] for m in ramesh_family.json()["members"] if m["slug"] == "ramesh"
    )

    # Zero-key image upload saves file cleanly and returns notice without crashing
    upload = await api_client.post(
        f"/api/v1/profiles/{ramesh_profile_id}/prescriptions/upload",
        data={"actor_user_id": ramesh_id},
        files={"file": ("rx.png", b"fake-png-bytes", "image/png")},
    )
    assert upload.status_code == 200
    assert upload.json()["extraction_source"] == "key_not_set"
    assert "not set" in upload.json()["notice"].lower()

    # Load synthetic Augmentin sample for Penicillin-allergic Ramesh -> verify must block
    sample = await api_client.post(
        f"/api/v1/profiles/{ramesh_profile_id}/prescriptions/sample",
        json={"actor_user_id": ramesh_id, "scenario": "allergy_conflict"},
    )
    assert sample.status_code == 200
    rx_id = sample.json()["prescription_id"]

    verify_blocked = await api_client.post(
        f"/api/v1/prescriptions/{rx_id}/verify",
        json={
            "actor_user_id": ramesh_id,
            "regimens": [
                {
                    "brand_name": "Augmentin 625",
                    "strength": "625 mg",
                    "course_type": "fixed_duration",
                    "schedule_slots": ["morning", "night"],
                    "duration_days": 5,
                    "include": True,
                    "confirmed_accurate": True,
                }
            ],
        },
    )
    assert verify_blocked.status_code == 422
    assert "allergy" in verify_blocked.json()["detail"]["message"].lower()


@pytest.mark.asyncio
async def test_voice_turns_confirm_ambiguous_and_red_flag_escalation(
    api_client: AsyncClient,
) -> None:
    ramesh_family = await api_client.get(
        "/api/v1/family/overview", params={"actor_user_id": "ramesh"}
    )
    ramesh_id = ramesh_family.json()["active_actor"]["id"]
    ramesh_profile_id = next(
        m["care_profile_id"] for m in ramesh_family.json()["members"] if m["slug"] == "ramesh"
    )

    # 1. Ambiguous phrase keeps doses unconfirmed
    ambig = await api_client.post(
        "/api/v1/voice/turn",
        data={
            "care_profile_id": ramesh_profile_id,
            "actor_user_id": ramesh_id,
            "transcript": "Shayad baad mein lungi",
        },
    )
    assert ambig.status_code == 200
    assert ambig.json()["intent"] == "ambiguous_intake"
    assert len(ambig.json()["candidate_doses"]) >= 1

    # 2. Explicit Hinglish confirmation logs morning doses
    confirm = await api_client.post(
        "/api/v1/voice/turn",
        data={
            "care_profile_id": ramesh_profile_id,
            "actor_user_id": ramesh_id,
            "transcript": "Haan, subah ki dawai le li",
        },
    )
    assert confirm.status_code == 200
    assert confirm.json()["intent"] == "confirm_intake"

    today_after = await api_client.get(
        f"/api/v1/profiles/{ramesh_profile_id}/today",
        params={"actor_user_id": ramesh_id},
    )
    morning_doses = [d for d in today_after.json()["doses"] if d["slot_label"] == "morning"]
    assert all(d["status"] == "confirmed_intake" for d in morning_doses)

    # 3. Urgent symptom escalates immediately and alerts CareCircle
    urgent = await api_client.post(
        "/api/v1/voice/turn",
        data={
            "care_profile_id": ramesh_profile_id,
            "actor_user_id": ramesh_id,
            "transcript": "Dawai lene ke baad chakkar aa rahe hain",
        },
    )
    assert urgent.status_code == 200
    assert urgent.json()["is_urgent"] is True
    assert urgent.json()["urgent_guidance"] is not None


@pytest.mark.asyncio
async def test_patient_aware_voice_qa_and_general_health(
    api_client: AsyncClient,
) -> None:
    ramesh_family = await api_client.get(
        "/api/v1/family/overview", params={"actor_user_id": "ramesh"}
    )
    ramesh_id = ramesh_family.json()["active_actor"]["id"]
    ramesh_profile_id = next(
        m["care_profile_id"] for m in ramesh_family.json()["members"] if m["slug"] == "ramesh"
    )

    schedule_qa = await api_client.post(
        "/api/v1/voice/turn",
        data={
            "care_profile_id": ramesh_profile_id,
            "actor_user_id": ramesh_id,
            "transcript": "Aaj kaunsi dawai leni hai?",
        },
    )
    assert schedule_qa.status_code == 200
    assert schedule_qa.json()["intent"] == "ask_schedule"
    assert "Amlong 5" in schedule_qa.json()["reply_en"] and "Glycomet 500" in schedule_qa.json()["reply_en"]

    meal_qa = await api_client.post(
        "/api/v1/voice/turn",
        data={
            "care_profile_id": ramesh_profile_id,
            "actor_user_id": ramesh_id,
            "transcript": "Abhi khana khalu?",
        },
    )
    assert meal_qa.status_code == 200
    assert meal_qa.json()["intent"] == "ask_meal_timing"
    assert "food" in meal_qa.json()["reply_en"].lower()

    general_qa = await api_client.post(
        "/api/v1/voice/turn",
        data={
            "care_profile_id": ramesh_profile_id,
            "actor_user_id": ramesh_id,
            "transcript": "Acidity ho toh kya karu?",
        },
    )
    assert general_qa.status_code == 200
    assert general_qa.json()["intent"] == "general_health"
    assert "acidity" in general_qa.json()["reply_en"].lower()

    hindi_schedule = await api_client.post(
        "/api/v1/voice/turn",
        data={
            "care_profile_id": ramesh_profile_id,
            "actor_user_id": ramesh_id,
            "transcript": "आज कौनसी दवाई लेनी है?",
        },
    )
    assert hindi_schedule.status_code == 200
    assert hindi_schedule.json()["intent"] == "ask_schedule"

    hindi_urgent = await api_client.post(
        "/api/v1/voice/turn",
        data={
            "care_profile_id": ramesh_profile_id,
            "actor_user_id": ramesh_id,
            "transcript": "सीने में दर्द और चक्कर आ रहे हैं",
        },
    )
    assert hindi_urgent.status_code == 200
    assert hindi_urgent.json()["is_urgent"] is True


@pytest.mark.asyncio
async def test_open_source_auth_onboarding_and_manual_rx_flow(
    api_client: AsyncClient,
) -> None:
    reg = await api_client.post(
        "/api/v1/auth/register",
        json={
            "display_name": "Harsh Real User",
            "email": "harsh.real@example.com",
            "password": "my-secret-pin",
            "age": 28,
            "conditions": ["Mild Acidity"],
            "allergies": ["Penicillin"],
            "emergency_contact": "+91-9800000000",
        },
    )
    assert reg.status_code == 201
    reg_data = reg.json()
    token = reg_data["token"]
    user_id = reg_data["user"]["id"]
    profile_id = reg_data["care_profile_id"]

    me = await api_client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert me.status_code == 200
    assert me.json()["user"]["id"] == user_id

    login = await api_client.post(
        "/api/v1/auth/login",
        json={"email": "harsh.real@example.com", "password": "my-secret-pin"},
    )
    assert login.status_code == 200

    # Forgot password -> salted/hashed 6-digit reset code -> password reset -> old rejected, new works
    forgot = await api_client.post(
        "/api/v1/auth/forgot-password",
        json={"email": "harsh.real@example.com"},
    )
    assert forgot.status_code == 200
    reset_code = forgot.json()["prototype_reset_code"]
    assert reset_code and len(reset_code) == 6

    reset = await api_client.post(
        "/api/v1/auth/reset-password",
        json={
            "email": "harsh.real@example.com",
            "reset_code": reset_code,
            "new_password": "new-strong-password",
        },
    )
    assert reset.status_code == 200

    old_login = await api_client.post(
        "/api/v1/auth/login",
        json={"email": "harsh.real@example.com", "password": "my-secret-pin"},
    )
    assert old_login.status_code == 401

    new_login = await api_client.post(
        "/api/v1/auth/login",
        json={"email": "harsh.real@example.com", "password": "new-strong-password"},
    )
    assert new_login.status_code == 200

    reused_reset = await api_client.post(
        "/api/v1/auth/reset-password",
        json={
            "email": "harsh.real@example.com",
            "reset_code": reset_code,
            "new_password": "another-password",
        },
    )
    assert reused_reset.status_code == 400

    # Authenticated overview isolates real user from Sharma demo profiles
    overview = await api_client.get(
        "/api/v1/family/overview", headers={"Authorization": f"Bearer {token}"}
    )
    assert overview.status_code == 200
    assert [m["display_name"] for m in overview.json()["members"]] == ["Harsh Real User"]

    # Add a dependent family member and manual medicine
    dep = await api_client.post(
        "/api/v1/family/members",
        json={
            "actor_user_id": user_id,
            "display_name": "Maa",
            "age": 58,
            "relationship_label": "Mother",
            "conditions": ["Thyroid"],
        },
    )
    assert dep.status_code == 201

    manual = await api_client.post(
        f"/api/v1/profiles/{profile_id}/prescriptions/manual",
        json={
            "actor_user_id": user_id,
            "doctor_name": "Dr. Verma",
            "regimens": [
                {
                    "brand_name": "Pan-D",
                    "strength": "40 mg",
                    "course_type": "fixed_duration",
                    "schedule_slots": ["morning"],
                    "timing_instruction": "Before food",
                    "duration_days": 5,
                }
            ],
        },
    )
    assert manual.status_code == 200
    rx_id = manual.json()["prescription_id"]

    verify = await api_client.post(
        f"/api/v1/prescriptions/{rx_id}/verify",
        json={
            "actor_user_id": user_id,
            "regimens": [
                {
                    "brand_name": "Pan-D",
                    "strength": "40 mg",
                    "course_type": "fixed_duration",
                    "schedule_slots": ["morning"],
                    "timing_instruction": "Before food",
                    "duration_days": 5,
                    "include": True,
                    "confirmed_accurate": True,
                }
            ],
        },
    )
    assert verify.status_code == 200

    # Patient-aware meal timing voice check should tell Harsh to take Pan-D BEFORE food!
    meal_qa = await api_client.post(
        "/api/v1/voice/turn",
        data={
            "care_profile_id": profile_id,
            "actor_user_id": user_id,
            "transcript": "Abhi khana khalu?",
        },
    )
    assert meal_qa.status_code == 200
    assert meal_qa.json()["intent"] == "ask_meal_timing"
    assert "Pan-D" in meal_qa.json()["reply_en"]
    assert "before food" in meal_qa.json()["reply_en"].lower()


@pytest.mark.asyncio
async def test_omnichannel_whatsapp_telegram_call_escalation_and_mcp(
    api_client: AsyncClient,
) -> None:
    ramesh_family = await api_client.get(
        "/api/v1/family/overview", params={"actor_user_id": "ramesh"}
    )
    ramesh_id = ramesh_family.json()["active_actor"]["id"]
    ramesh_profile_id = next(
        m["care_profile_id"] for m in ramesh_family.json()["members"] if m["slug"] == "ramesh"
    )

    # 1. WhatsApp prescription photo upload creates pending Rx & logs channel event
    wa_rx = await api_client.post(
        "/api/v1/channels/simulate",
        data={
            "care_profile_id": ramesh_profile_id,
            "actor_user_id": ramesh_id,
            "channel": "whatsapp",
            "message_type": "rx_photo",
        },
        files={"file": ("rx_wa.jpg", b"fake-jpeg-bytes", "image/jpeg")},
    )
    assert wa_rx.status_code == 200
    assert wa_rx.json()["channel"] == "whatsapp"
    assert wa_rx.json()["reference_code"].startswith("RX-")

    # 2. Telegram voice-note / text query answers from patient context
    tg_qa = await api_client.post(
        "/api/v1/channels/simulate",
        data={
            "care_profile_id": ramesh_profile_id,
            "actor_user_id": ramesh_id,
            "channel": "telegram",
            "message_type": "voice_note",
            "text": "Aaj kaunsi dawai leni hai?",
        },
    )
    assert tg_qa.status_code == 200
    assert tg_qa.json()["intent"] == "ask_schedule"

    # 3. Reminder dispatch -> ignored -> automatic Voice Call escalation + Caretaker sync
    rem1 = await api_client.post(
        "/api/v1/channels/reminders/dispatch",
        json={
            "actor_user_id": ramesh_id,
            "care_profile_id": ramesh_profile_id,
            "channel": "whatsapp",
            "simulate_unanswered": False,
        },
    )
    assert rem1.status_code == 200
    assert rem1.json()["escalation_level"] == 1

    rem2 = await api_client.post(
        "/api/v1/channels/reminders/dispatch",
        json={
            "actor_user_id": ramesh_id,
            "care_profile_id": ramesh_profile_id,
            "channel": "whatsapp",
            "simulate_unanswered": True,
        },
    )
    assert rem2.status_code == 200
    assert rem2.json()["status"] == "escalated_to_voice_call"
    assert rem2.json()["escalation_level"] == 2
    assert rem2.json()["voice_call"] is not None

    # 4. MCP Tool discovery & call + Caretaker Channel & CareMemory sync
    mcp_tools = await api_client.get("/api/v1/mcp/tools")
    assert mcp_tools.status_code == 200
    assert any(t["name"] == "ask_care_assistant" for t in mcp_tools.json()["tools"])

    mcp_res = await api_client.post(
        "/api/v1/mcp/call",
        json={
            "tool_name": "ask_care_assistant",
            "arguments": {"care_profile_id": ramesh_profile_id, "query": "Abhi khana khalu?"},
        },
    )
    assert mcp_res.status_code == 200
    assert mcp_res.json()["result"]["intent"] == "ask_meal_timing"

    ch_log = await api_client.get(
        f"/api/v1/profiles/{ramesh_profile_id}/channels",
        params={"actor_user_id": ramesh_id},
    )
    assert ch_log.status_code == 200
    channels_seen = {ev["channel"] for ev in ch_log.json()["events"]}
    assert {"whatsapp", "telegram", "voice_call", "mcp_agent"}.issubset(channels_seen)

    timeline = await api_client.get(
        f"/api/v1/profiles/{ramesh_profile_id}/timeline",
        params={"actor_user_id": ramesh_id},
    )
    assert timeline.status_code == 200
    assert any(ev["category"].startswith("channel_") for ev in timeline.json()["events"])


@pytest.mark.asyncio
async def test_channel_pin_request_and_login_and_auto_onboard(
    api_client: AsyncClient,
) -> None:
    # 1. New user requests login PIN over WhatsApp -> auto-onboards account + profile
    req_res = await api_client.post(
        "/api/v1/auth/channel-pin/request",
        json={"channel": "whatsapp", "sender_handle": "+91-9988776655"},
    )
    assert req_res.status_code == 200
    req_data = req_res.json()
    assert req_data["is_new_user"] is True
    pin = req_data["pin"]
    assert len(pin) == 6

    # 2. Login with that PIN -> authenticated session token returned
    login_res = await api_client.post(
        "/api/v1/auth/channel-pin/login",
        json={"channel": "whatsapp", "sender_handle": "+91-9988776655", "pin": pin},
    )
    assert login_res.status_code == 200
    login_data = login_res.json()
    assert "token" in login_data
    assert login_data["user"]["phone_masked"] == "+91-9988776655"
    assert login_data["care_profile_id"] != ""

    # Invalid PIN is rejected
    bad_pin = await api_client.post(
        "/api/v1/auth/channel-pin/login",
        json={"channel": "whatsapp", "sender_handle": "+91-9988776655", "pin": "000000"},
    )
    assert bad_pin.status_code == 401

    # 3. Simulate WhatsApp text asking for "login code" -> returns generated PIN in reply
    sim_login = await api_client.post(
        "/api/v1/channels/simulate",
        data={
            "care_profile_id": login_data["care_profile_id"],
            "actor_user_id": login_data["user"]["id"],
            "channel": "whatsapp",
            "message_type": "text",
            "text": "Mujhe website login PIN chahiye",
            "sender_handle": "+91-9988776655",
        },
    )
    assert sim_login.status_code == 200
    sim_data = sim_login.json()
    assert sim_data["generated_pin"] is not None
    assert len(sim_data["generated_pin"]) == 6
    assert "Web Login PIN" in sim_data["reply_hi"]

