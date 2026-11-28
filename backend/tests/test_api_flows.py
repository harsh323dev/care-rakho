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

    # Rapid Hinglish variation ("Aap kaun si dawai le rahe hain") must also resolve deterministically with zero LLM wait
    rapid_qa = await api_client.post(
        "/api/v1/voice/turn",
        data={
            "care_profile_id": ramesh_profile_id,
            "actor_user_id": ramesh_id,
            "transcript": "Aap kaun si dawai le rahe hain",
        },
    )
    assert rapid_qa.status_code == 200
    assert rapid_qa.json()["intent"] == "ask_schedule"
    assert rapid_qa.json()["nlu_provider"] == "local_patient_context"
    assert "Amlong 5" in rapid_qa.json()["reply_en"]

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
    assert reset.json().get("token")
    assert reset.json()["user"]["email"] == "harsh.real@example.com"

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


@pytest.mark.asyncio
async def test_telegram_pin_variants_link_unlink_and_no_unauth_demo_leak(
    api_client: AsyncClient,
) -> None:
    # 1. Unauthenticated overview with no actor_user_id must NOT expose demo profiles
    unauth = await api_client.get("/api/v1/family/overview")
    assert unauth.status_code == 200
    assert unauth.json()["active_actor"] is None
    assert unauth.json()["members"] == []

    # Unlinked Telegram @username must NOT receive a web-displayed PIN or create phantom account
    unlinked_req = await api_client.post(
        "/api/v1/auth/channel-pin/request",
        json={"channel": "telegram", "sender_handle": "@unknown_person"},
    )
    assert unlinked_req.status_code == 400
    assert "send 'LOGIN'" in unlinked_req.json()["detail"]

    # 2. Telegram /start + LOGIN from personal chat creates profile & sends PIN + 1-tap URL
    start_res = await api_client.post(
        "/api/v1/channels/telegram/webhook/925189595:fake-test-token",
        json={
            "message": {
                "chat": {"id": 99887766},
                "from": {"id": 99887766, "username": "harsh_tg", "first_name": "Harsh"},
                "text": "/start",
            }
        },
    )
    assert start_res.status_code == 200
    assert "Harsh" in start_res.json()["reply"]

    pin_res = await api_client.post(
        "/api/v1/channels/telegram/webhook",
        json={
            "message": {
                "chat": {"id": 99887766},
                "from": {"id": 99887766, "username": "harsh_tg", "first_name": "Harsh"},
                "text": "LOGIN",
            }
        },
    )
    assert pin_res.status_code == 200
    tg_pin_1 = pin_res.json()["generated_pin"]
    assert len(tg_pin_1) == 6
    assert "pin=" in pin_res.json()["reply"]

    # Login with bare numeric chat ID (without tg:) succeeds
    login_bare = await api_client.post(
        "/api/v1/auth/channel-pin/login",
        json={"channel": "telegram", "sender_handle": "99887766", "pin": tg_pin_1},
    )
    assert login_bare.status_code == 200
    tg_user_id = login_bare.json()["user"]["id"]

    # Request second PIN and log in with empty sender_handle (PIN-only)
    pin_res_2 = await api_client.post(
        "/api/v1/channels/telegram/webhook",
        json={
            "message": {
                "chat": {"id": 99887766},
                "from": {"id": 99887766, "username": "harsh_tg", "first_name": "Harsh"},
                "text": "LOGIN",
            }
        },
    )
    tg_pin_2 = pin_res_2.json()["generated_pin"]
    login_pin_only = await api_client.post(
        "/api/v1/auth/channel-pin/login",
        json={"channel": "telegram", "sender_handle": "", "pin": tg_pin_2},
    )
    assert login_pin_only.status_code == 200
    assert login_pin_only.json()["user"]["id"] == tg_user_id

    # Login with mismatched @username handle alongside genuine Telegram PIN still succeeds
    pin_res_3 = await api_client.post(
        "/api/v1/channels/telegram/webhook",
        json={
            "message": {
                "chat": {"id": 99887766},
                "from": {"id": 99887766, "username": "harsh_tg", "first_name": "Harsh"},
                "text": "LOGIN",
            }
        },
    )
    tg_pin_3 = pin_res_3.json()["generated_pin"]
    login_mismatched_handle = await api_client.post(
        "/api/v1/auth/channel-pin/login",
        json={"channel": "telegram", "sender_handle": "@different_alias", "pin": tg_pin_3},
    )
    assert login_mismatched_handle.status_code == 200
    assert login_mismatched_handle.json()["user"]["id"] == tg_user_id

    # 3. Register a web account, generate a 6-digit /link code, and bind Telegram to that profile
    reg = await api_client.post(
        "/api/v1/auth/register",
        json={
            "display_name": "Harsh Main",
            "email": "harsh.link@example.com",
            "password": "password123",
            "age": 30,
        },
    )
    assert reg.status_code == 201
    main_user_id = reg.json()["user"]["id"]
    main_profile_id = reg.json()["care_profile_id"]

    link_code_res = await api_client.post(
        "/api/v1/channels/links/code",
        json={
            "actor_user_id": main_user_id,
            "care_profile_id": main_profile_id,
            "channel": "telegram",
        },
    )
    assert link_code_res.status_code == 200
    link_code = link_code_res.json()["link_code"]

    link_cmd = await api_client.post(
        "/api/v1/channels/telegram/webhook",
        json={
            "message": {
                "chat": {"id": 99887766},
                "from": {"id": 99887766, "username": "harsh_tg", "first_name": "Harsh"},
                "text": f"/link {link_code}",
            }
        },
    )
    assert link_cmd.status_code == 200
    assert link_cmd.json()["status"] == "linked"
    assert link_cmd.json()["care_profile_id"] == main_profile_id

    links_list = await api_client.get(
        "/api/v1/channels/links", params={"actor_user_id": main_user_id}
    )
    assert links_list.status_code == 200
    assert len(links_list.json()["links"]) == 1
    link_id = links_list.json()["links"][0]["id"]

    # 4. Unlink via API deletes link cleanly
    unlink_api = await api_client.delete(
        f"/api/v1/channels/links/{link_id}", params={"actor_user_id": main_user_id}
    )
    assert unlink_api.status_code == 200
    assert unlink_api.json()["status"] == "unlinked"

    links_after = await api_client.get(
        "/api/v1/channels/links", params={"actor_user_id": main_user_id}
    )
    assert links_after.json()["links"] == []

    # 5. Re-link via "link <code>" (without slash) and unlink via Telegram "/unlink" command
    link_code_2 = (
        await api_client.post(
            "/api/v1/channels/links/code",
            json={
                "actor_user_id": main_user_id,
                "care_profile_id": main_profile_id,
                "channel": "telegram",
            },
        )
    ).json()["link_code"]
    relink = await api_client.post(
        "/api/v1/channels/telegram/webhook",
        json={
            "message": {
                "chat": {"id": 99887766},
                "from": {"id": 99887766, "username": "harsh_tg", "first_name": "Harsh"},
                "text": f"link {link_code_2}",
            }
        },
    )
    assert relink.status_code == 200
    assert relink.json()["status"] == "linked"

    tg_unlink = await api_client.post(
        "/api/v1/channels/telegram/webhook",
        json={
            "message": {
                "chat": {"id": 99887766},
                "from": {"id": 99887766, "username": "harsh_tg", "first_name": "Harsh"},
                "text": "/unlink",
            }
        },
    )
    assert tg_unlink.status_code == 200
    assert tg_unlink.json()["status"] == "unlinked"

    links_final = await api_client.get(
        "/api/v1/channels/links", params={"actor_user_id": main_user_id}
    )
    assert links_final.json()["links"] == []

    # 6. Fresh Telegram user without first_name is asked for name (never labeled "Patient (tg:...)"),
    # and /name + /start link_<code> deep links work smoothly
    no_name_start = await api_client.post(
        "/api/v1/channels/telegram/webhook",
        json={
            "message": {
                "chat": {"id": 55443322},
                "from": {"id": 55443322},
                "text": "/start",
            }
        },
    )
    assert no_name_start.status_code == 200
    assert "Patient (" not in no_name_start.json()["reply"]
    assert "/name" in no_name_start.json()["reply"]

    set_name = await api_client.post(
        "/api/v1/channels/telegram/webhook",
        json={
            "message": {
                "chat": {"id": 55443322},
                "from": {"id": 55443322},
                "text": "/name Sunita",
            }
        },
    )
    assert set_name.status_code == 200
    assert "Sunita ji" in set_name.json()["reply"]

    # Deep-link /start link_<code> binds Telegram in one tap
    link_code_3 = (
        await api_client.post(
            "/api/v1/channels/links/code",
            json={
                "actor_user_id": main_user_id,
                "care_profile_id": main_profile_id,
                "channel": "telegram",
            },
        )
    ).json()["link_code"]
    deep_link_res = await api_client.post(
        "/api/v1/channels/telegram/webhook",
        json={
            "message": {
                "chat": {"id": 55443322},
                "from": {"id": 55443322, "first_name": "Sunita"},
                "text": f"/start link_{link_code_3}",
            }
        },
    )
    assert deep_link_res.status_code == 200
    assert deep_link_res.json()["status"] == "linked"
    assert deep_link_res.json()["care_profile_id"] == main_profile_id

    # 7. Save Telegram bot @username persistently so UI deep links always appear
    save_bot = await api_client.post(
        "/api/v1/system/telegram-bot",
        json={"bot_username": "https://t.me/carerakho_test_bot"},
    )
    assert save_bot.status_code == 200
    assert save_bot.json()["telegram_bot_username"] == "carerakho_test_bot"

    status_after = await api_client.get("/api/v1/system/status")
    assert status_after.json()["ai"]["channels"]["telegram_bot_username"] == "carerakho_test_bot"

    # 8. Diagnostic endpoint reports token + bot status without exposing secret token
    health_res = await api_client.get("/api/v1/channels/telegram/health")
    assert health_res.status_code == 200
    assert health_res.json()["has_token"] is True
    assert health_res.json()["bot_username"] == "carerakho_test_bot"


@pytest.mark.asyncio
async def test_forgot_password_email_delivery_and_production_honesty(
    api_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.core.mailer import EmailDeliveryResult

    reg = await api_client.post(
        "/api/v1/auth/register",
        json={
            "display_name": "Email Test User",
            "email": "mailer@example.com",
            "password": "secret123",
            "age": 40,
        },
    )
    assert reg.status_code == 201

    async def fake_send_ok(to_email: str, reset_code: str, settings: object) -> EmailDeliveryResult:
        return EmailDeliveryResult(sent=True, provider="resend")

    monkeypatch.setattr("app.modules.auth.router.send_password_reset_email", fake_send_ok)
    sent_res = await api_client.post(
        "/api/v1/auth/forgot-password",
        json={"email": "mailer@example.com"},
    )
    assert sent_res.status_code == 200
    assert sent_res.json()["email_sent"] is True
    assert sent_res.json()["delivery_method"] == "resend"
    assert sent_res.json()["prototype_reset_code"] is None

    # In production without Resend/SMTP, endpoint must honestly report 503 instead of silent failure
    async def fake_not_configured(
        to_email: str, reset_code: str, settings: object
    ) -> EmailDeliveryResult:
        return EmailDeliveryResult(sent=False, provider="not_configured")

    monkeypatch.setattr("app.modules.auth.router.send_password_reset_email", fake_not_configured)
    from app.core.config import get_settings

    # Temporarily override dependency to simulate production mode
    app = api_client._transport.app  # type: ignore[attr-defined]
    orig_override = app.dependency_overrides[get_settings]
    prod_settings = orig_override().model_copy(update={"environment": "production"})
    app.dependency_overrides[get_settings] = lambda: prod_settings
    try:
        prod_res = await api_client.post(
            "/api/v1/auth/forgot-password",
            json={"email": "mailer@example.com"},
        )
        assert prod_res.status_code == 503
        assert "RESEND_API_KEY" in prod_res.json()["detail"]
    finally:
        app.dependency_overrides[get_settings] = orig_override


@pytest.mark.asyncio
async def test_carecircle_gmail_invite_sends_email_and_auto_links_on_signup(
    api_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.core.mailer import EmailDeliveryResult

    owner = await api_client.post(
        "/api/v1/auth/register",
        json={
            "display_name": "Harsh Owner",
            "email": "owner-invite@example.com",
            "password": "password123",
            "age": 30,
        },
    )
    assert owner.status_code == 201
    owner_id = owner.json()["user"]["id"]
    profile_id = owner.json()["care_profile_id"]

    sent_emails: list[dict[str, object]] = []

    async def fake_invite_email(**kwargs: object) -> EmailDeliveryResult:
        sent_emails.append(dict(kwargs))
        return EmailDeliveryResult(sent=True, provider="smtp")

    monkeypatch.setattr(
        "app.modules.carecircle.router.send_caregiver_invite_email",
        fake_invite_email,
    )

    invite_res = await api_client.post(
        "/api/v1/family/caregivers/invite",
        json={
            "actor_user_id": owner_id,
            "care_profile_id": profile_id,
            "caregiver_identifier": "caregiver-invite@gmail.com",
            "relationship_label": "Sister",
        },
    )
    assert invite_res.status_code == 201
    assert invite_res.json()["status"] == "pending_signup"
    assert invite_res.json()["email_sent"] is True
    assert len(sent_emails) == 1
    assert sent_emails[0]["to_email"] == "caregiver-invite@gmail.com"
    assert sent_emails[0]["already_registered"] is False

    # Later, recipient signs up with that Gmail -> CareCircle access unlocks automatically
    caregiver_signup = await api_client.post(
        "/api/v1/auth/register",
        json={
            "display_name": "Invited Sister",
            "email": "caregiver-invite@gmail.com",
            "password": "password123",
            "age": 28,
        },
    )
    assert caregiver_signup.status_code == 201
    cg_token = caregiver_signup.json()["token"]
    cg_id = caregiver_signup.json()["user"]["id"]

    overview = await api_client.get(
        "/api/v1/family/overview",
        params={"actor_user_id": cg_id},
        headers={"Authorization": f"Bearer {cg_token}"},
    )
    assert overview.status_code == 200
    assert any(m["care_profile_id"] == profile_id for m in overview.json()["members"])


@pytest.mark.asyncio
async def test_edit_and_delete_medicine_and_custom_reminder_time(api_client: AsyncClient) -> None:
    reg = await api_client.post(
        "/api/v1/auth/register",
        json={
            "display_name": "Med Editor",
            "email": "med-editor@example.com",
            "password": "password123",
            "age": 52,
        },
    )
    assert reg.status_code == 201
    uid = reg.json()["user"]["id"]
    pid = reg.json()["care_profile_id"]

    # Create manual medicine with custom 08:30 reminder time
    create_rx = await api_client.post(
        f"/api/v1/profiles/{pid}/prescriptions/manual",
        json={
            "actor_user_id": uid,
            "doctor_name": "Dr. Rao",
            "regimens": [
                {
                    "brand_name": "Crocin 500",
                    "strength": "500 mg",
                    "course_type": "fixed_duration",
                    "schedule_slots": ["morning"],
                    "timing_instruction": "After food",
                    "duration_days": 5,
                    "reminder_time": "08:30",
                }
            ],
        },
    )
    assert create_rx.status_code == 200
    rx_id = create_rx.json()["prescription_id"]

    rx_list = await api_client.get(
        f"/api/v1/profiles/{pid}/prescriptions", params={"actor_user_id": uid}
    )
    reg_id = rx_list.json()["prescriptions"][0]["regimens"][0]["id"]
    assert rx_list.json()["prescriptions"][0]["regimens"][0]["reminder_time"] == "08:30"

    # Activate Rx
    verify_res = await api_client.post(
        f"/api/v1/prescriptions/{rx_id}/verify",
        json={
            "actor_user_id": uid,
            "regimens": [
                {
                    "regimen_id": reg_id,
                    "brand_name": "Crocin 500",
                    "strength": "500 mg",
                    "course_type": "fixed_duration",
                    "schedule_slots": ["morning"],
                    "timing_instruction": "After food",
                    "duration_days": 5,
                    "include": True,
                    "confirmed_accurate": True,
                }
            ],
        },
    )
    assert verify_res.status_code == 200
    active_reg_id = verify_res.json()["activated_regimens"][0]["id"]

    today_1 = await api_client.get(f"/api/v1/profiles/{pid}/today", params={"actor_user_id": uid})
    assert today_1.json()["doses"][0]["scheduled_time_label"] == "08:30 AM"

    # Edit active medicine -> rename to Dolo 650, change slots to morning + night & 21:15 reminder
    patch_res = await api_client.patch(
        f"/api/v1/regimens/{active_reg_id}",
        json={
            "actor_user_id": uid,
            "brand_name": "Dolo 650",
            "strength": "650 mg",
            "course_type": "ongoing",
            "schedule_slots": ["morning", "night"],
            "timing_instruction": "After food",
            "duration_days": None,
            "reminder_time": "21:15",
        },
    )
    assert patch_res.status_code == 200
    today_2 = await api_client.get(f"/api/v1/profiles/{pid}/today", params={"actor_user_id": uid})
    assert len(today_2.json()["doses"]) == 2
    assert all(d["brand_name"] == "Dolo 650" for d in today_2.json()["doses"])
    assert any(d["scheduled_time_label"] == "09:15 PM" for d in today_2.json()["doses"])

    # Delete medicine -> cleans up Today's Doses and empty manual prescription
    del_res = await api_client.delete(
        f"/api/v1/regimens/{active_reg_id}", params={"actor_user_id": uid}
    )
    assert del_res.status_code == 200
    today_3 = await api_client.get(f"/api/v1/profiles/{pid}/today", params={"actor_user_id": uid})
    assert today_3.json()["doses"] == []
    rx_after = await api_client.get(
        f"/api/v1/profiles/{pid}/prescriptions", params={"actor_user_id": uid}
    )
    assert rx_after.json()["prescriptions"] == []


@pytest.mark.asyncio
async def test_official_pmbi_jan_aushadhi_catalog_lookup(api_client: AsyncClient) -> None:
    res = await api_client.get("/api/v1/carerx/jan-aushadhi/search", params={"q": "Paracetamol 650"})
    assert res.status_code == 200
    body = res.json()
    assert body["total_catalog_items"] >= 2400
    assert any(item["code"] == 511 and item["mrp"] == 15.47 for item in body["results"])


@pytest.mark.asyncio
async def test_register_with_long_email_and_resilient_webhook(api_client: AsyncClient) -> None:
    long_email = "qa.very.long.email.address.over.thirty.two.chars@example.com"
    reg_res = await api_client.post(
        "/api/v1/auth/register",
        json={
            "display_name": "Harsh Long Name Test User For CareCircle",
            "email": long_email,
            "password": "Password123!",
        },
    )
    assert reg_res.status_code == 201
    assert reg_res.json()["user"]["email"] == long_email

    login_res = await api_client.post(
        "/api/v1/auth/login",
        json={"email": long_email, "password": "Password123!"},
    )
    assert login_res.status_code == 200

    empty_wh = await api_client.post("/api/v1/channels/telegram/webhook", content=b"not-json")
    assert empty_wh.status_code == 200
    assert empty_wh.json()["ignored"] is True


@pytest.mark.asyncio
async def test_handwriting_ocr_shorthand_training_export_and_lexicon_learning(
    api_client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    import io
    import json
    from unittest.mock import AsyncMock

    import pymupdf
    from PIL import Image, ImageDraw

    from app.core.config import get_settings

    # 1. Register user
    reg = await api_client.post(
        "/api/v1/auth/register",
        json={"display_name": "OCR Parent", "email": "ocr.parent@example.com", "password": "Password123!"},
    )
    assert reg.status_code == 201
    uid = reg.json()["user"]["id"]
    pid = reg.json()["care_profile_id"]

    # 2. Digital PDF extraction with Indian doctor shorthand (zero cloud keys required!)
    pdf_doc = pymupdf.open()
    page = pdf_doc.new_page()
    page.insert_text(
        (50, 72),
        "Dr. Verma Clinic\n"
        "Tab. Dolo 650 mg 1-0-1 x 5 days after food\n"
        "Cap Pan-D 1-0-0 BBF x 1 week\n"
        "Tab Glycomet 500mg 1-0-1 ongoing\n",
    )
    pdf_bytes = pdf_doc.tobytes()

    pdf_up = await api_client.post(
        f"/api/v1/profiles/{pid}/prescriptions/upload",
        data={"actor_user_id": uid},
        files={"file": ("rx_digital.pdf", pdf_bytes, "application/pdf")},
    )
    assert pdf_up.status_code == 200
    pdf_body = pdf_up.json()
    assert pdf_body["extraction_source"] == "pymupdf_deterministic"
    assert pdf_body["regimen_count"] == 3
    assert set(pdf_body["extracted_medicines"]) == {"Dolo 650", "Pan-D", "Glycomet 500"}

    # 3. Simulated handwritten photo upload -> Vision returns misspelled 'ZyrtecTypoX' + shorthand -> learn correction
    img = Image.new("RGB", (600, 300), "white")
    draw = ImageDraw.Draw(img)
    draw.text((20, 40), "Rx: Tab Dolo 650 1-0-1 x5d\nCap Atorvastatin 10mg HS", fill="black")
    buf = io.BytesIO()
    img.save(buf, format="JPEG")
    jpg_bytes = buf.getvalue()

    app_ref = api_client._transport.app  # type: ignore[attr-defined]
    prev_settings_fn = app_ref.dependency_overrides[get_settings]
    orig_settings = prev_settings_fn()
    app_ref.dependency_overrides[get_settings] = lambda: orig_settings.model_copy(
        update={"groq_api_key": "gsk_test_mock_key"}
    )

    mock_response_json = {
        "doctor_name": "Dr. A. Mehta",
        "clinic_name": "City Heart Care",
        "clinic_phone": "+91-9811112222",
        "raw_ocr_text": "Tab HandwriteX 500mg BD PC x 5d\nTab Atorvastatin 10mg 0-0-1 HS ongoing",
        "regimens": [
            {
                "brand_name": "HandwriteX",
                "strength": "500 mg",
                "frequency_notation": "1-0-1 PC x 5d",
                "course_type": "fixed_duration",
                "schedule_slots": ["morning", "night"],
                "timing_instruction": "PC",
                "duration_days": 5,
                "uncertain_fields": [],
            },
            {
                "brand_name": "Atorvastatin 10mg",
                "strength": "10 mg",
                "frequency_notation": "0-0-1 HS ongoing",
                "course_type": "ongoing",
                "schedule_slots": ["night"],
                "timing_instruction": "HS",
                "duration_days": None,
                "uncertain_fields": [],
            },
        ],
    }

    mock_post = AsyncMock(
        return_value={"choices": [{"message": {"content": json.dumps(mock_response_json)}}]}
    )
    monkeypatch.setattr("app.modules.carerx.adapters._post_json_completion", mock_post)

    try:
        up1 = await api_client.post(
            f"/api/v1/profiles/{pid}/prescriptions/upload",
            data={"actor_user_id": uid},
            files={"file": ("handwritten.jpg", jpg_bytes, "image/jpeg")},
        )
        assert up1.status_code == 200
        up1_data = up1.json()
        assert str(up1_data["extraction_source"]).startswith("groq_vision:")
        assert up1_data["regimen_count"] == 2
        rx1_id = up1_data["prescription_id"]

        rx_list = (await api_client.get(f"/api/v1/profiles/{pid}/prescriptions", params={"actor_user_id": uid})).json()
        target_rx = next(r for r in rx_list["prescriptions"] if r["id"] == rx1_id)
        reg1, reg2 = target_rx["regimens"]
        assert reg1["timing_instruction"] == "After food"
        assert reg2["timing_instruction"] == "At bedtime"
        assert "PMBI Code" in reg2["jan_aushadhi_note"]

        # Human verifies & corrects 'HandwriteX' -> 'Dolo 650' -> trains learned OCR lexicon & marks training pair verified
        ver = await api_client.post(
            f"/api/v1/prescriptions/{rx1_id}/verify",
            json={
                "actor_user_id": uid,
                "regimens": [
                    {
                        "regimen_id": reg1["id"],
                        "brand_name": "Dolo 650",
                        "strength": "500 mg",
                        "course_type": "fixed_duration",
                        "schedule_slots": ["morning", "night"],
                        "timing_instruction": "After food",
                        "duration_days": 5,
                        "include": True,
                        "confirmed_accurate": True,
                    },
                    {
                        "regimen_id": reg2["id"],
                        "brand_name": reg2["brand_name"],
                        "strength": reg2["strength"],
                        "course_type": "ongoing",
                        "schedule_slots": ["night"],
                        "timing_instruction": "At bedtime",
                        "duration_days": None,
                        "include": True,
                        "confirmed_accurate": True,
                    },
                ],
            },
        )
        assert ver.status_code == 200

        # Upload a second Rx with the same handwriting typo -> learned lexicon auto-corrects to 'Dolo 650'!
        up2 = await api_client.post(
            f"/api/v1/profiles/{pid}/prescriptions/upload",
            data={"actor_user_id": uid},
            files={"file": ("handwritten2.jpg", jpg_bytes, "image/jpeg")},
        )
        assert up2.status_code == 200
        assert "Dolo 650" in up2.json()["extracted_medicines"]

        # Training dataset stats + JSONL export for VLM fine-tuning
        stats = await api_client.get(
            "/api/v1/carerx/training-dataset/stats",
            params={"care_profile_id": pid, "actor_user_id": uid},
        )
        assert stats.status_code == 200
        s_json = stats.json()
        assert s_json["total_samples"] >= 3
        assert s_json["verified_samples"] >= 1
        assert s_json["learned_lexicon_entries"] >= 1

        exported = await api_client.get(
            "/api/v1/carerx/training-dataset/export",
            params={"care_profile_id": pid, "actor_user_id": uid},
        )
        assert exported.status_code == 200
        lines = [json.loads(line) for line in exported.text.strip().splitlines() if line.strip()]
        assert len(lines) == 1
        assert "messages" in lines[0] and lines[0]["metadata"]["human_corrected_count"] >= 1
    finally:
        app_ref.dependency_overrides[get_settings] = prev_settings_fn


@pytest.mark.asyncio
async def test_family_moments_media_reactions_and_reunion_nudge(api_client: AsyncClient) -> None:
    # 1. Parent + Daughter/Friend sign up
    parent_reg = await api_client.post(
        "/api/v1/auth/register",
        json={"display_name": "Sunita Maa", "email": "sunita.moments@example.com", "password": "Password123!"},
    )
    child_reg = await api_client.post(
        "/api/v1/auth/register",
        json={"display_name": "Priya Kid", "email": "priya.moments@example.com", "password": "Password123!"},
    )
    assert parent_reg.status_code == 201 and child_reg.status_code == 201
    p_uid = parent_reg.json()["user"]["id"]
    p_pid = parent_reg.json()["care_profile_id"]
    c_uid = child_reg.json()["user"]["id"]

    # 2. Parent connects Daughter/Friend to CareCircle
    inv = await api_client.post(
        "/api/v1/family/caregivers/invite",
        json={
            "actor_user_id": p_uid,
            "care_profile_id": p_pid,
            "caregiver_identifier": "priya.moments@example.com",
            "relationship_label": "Daughter",
        },
    )
    assert inv.status_code == 201
    assert inv.json()["status"] == "active"

    # 3. Daughter sees Parent in CareCircle overview
    c_overview = await api_client.get("/api/v1/family/overview", params={"actor_user_id": c_uid})
    assert c_overview.status_code == 200
    assert any(m["care_profile_id"] == p_pid for m in c_overview.json()["members"])

    # 4. Parent shares a story + song title + audio clip
    mom_res = await api_client.post(
        f"/api/v1/family/profiles/{p_pid}/moments",
        data={
            "actor_user_id": p_uid,
            "mood": "happy",
            "prompt_text": "Share how your day went",
            "story_text": "Aaj dhoop bahut acchi thi, bachpan ki yaad aa gayi jab tum log school jaate the!",
            "song_or_memory_title": "Lakdi Ki Kaathi (1-min hum)",
            "reunion_schedule": "Sundays 07:00 PM — Family Video Call",
        },
        files={"media_file": ("song.webm", b"WEBM_FAKE_AUDIO_BYTES", "audio/webm")},
    )
    assert mom_res.status_code == 201
    moment_id = mom_res.json()["moment"]["id"]
    assert mom_res.json()["moment"]["media_kind"] == "audio"
    assert mom_res.json()["moment"]["has_media"] is True

    # 5. Daughter views moments, streams clip, and posts a warm reply
    feed = await api_client.get(
        f"/api/v1/family/profiles/{p_pid}/moments",
        params={"actor_user_id": c_uid},
    )
    assert feed.status_code == 200
    assert len(feed.json()["moments"]) == 1

    media = await api_client.get(
        f"/api/v1/family/moments/{moment_id}/media",
        params={"actor_user_id": c_uid},
    )
    assert media.status_code == 200
    assert media.content == b"WEBM_FAKE_AUDIO_BYTES"

    react = await api_client.post(
        f"/api/v1/family/moments/{moment_id}/react",
        json={"actor_user_id": c_uid, "message": "Love you Maa! Calling you at 7 PM!"},
    )
    assert react.status_code == 200
    assert len(react.json()["moment"]["reactions"]) == 1

    # 6. Reunion reminder nudge
    nudge = await api_client.post(
        f"/api/v1/family/profiles/{p_pid}/reunion-nudge",
        json={
            "actor_user_id": p_uid,
            "reunion_schedule": "Sundays 07:00 PM — Family Chai & Video Call",
            "custom_note": "Miss you all, let's talk this Sunday!",
        },
    )
    assert nudge.status_code == 200
    assert "Sundays 07:00 PM" in nudge.json()["share_text"]


@pytest.mark.asyncio
async def test_bot_first_4stage_escalation_callbacks_and_bot_moment_capture(
    api_client: AsyncClient,
) -> None:
    # 1. Parent + Caretaker sign up & connect via CareCircle + Telegram handles
    p_reg = await api_client.post(
        "/api/v1/auth/register",
        json={
            "display_name": "Dadaji Bot",
            "email": "dadaji.bot@example.com",
            "password": "Password123!",
            "emergency_contact": "+91-9810099887",
        },
    )
    c_reg = await api_client.post(
        "/api/v1/auth/register",
        json={"display_name": "Beta Caretaker", "email": "beta.caretaker@example.com", "password": "Password123!"},
    )
    assert p_reg.status_code == 201 and c_reg.status_code == 201
    p_uid, p_pid = p_reg.json()["user"]["id"], p_reg.json()["care_profile_id"]
    c_uid, c_pid = c_reg.json()["user"]["id"], c_reg.json()["care_profile_id"]

    await api_client.post(
        "/api/v1/family/caregivers/invite",
        json={
            "actor_user_id": p_uid,
            "care_profile_id": p_pid,
            "caregiver_identifier": "beta.caretaker@example.com",
            "relationship_label": "Son",
        },
    )
    await api_client.post(
        "/api/v1/channels/links/manual",
        json={"actor_user_id": p_uid, "care_profile_id": p_pid, "channel": "telegram", "sender_handle": "111222333"},
    )
    await api_client.post(
        "/api/v1/channels/links/manual",
        json={"actor_user_id": c_uid, "care_profile_id": c_pid, "channel": "telegram", "sender_handle": "444555666"},
    )

    # 2. Schedule an 08:00 AM medicine
    man = await api_client.post(
        f"/api/v1/profiles/{p_pid}/prescriptions/manual",
        json={
            "actor_user_id": p_uid,
            "doctor_name": "Dr. Nair",
            "regimens": [
                {
                    "brand_name": "Dolo 650",
                    "strength": "650 mg",
                    "course_type": "fixed_duration",
                    "schedule_slots": ["morning"],
                    "timing_instruction": "After food",
                    "duration_days": 5,
                    "reminder_time": "08:00",
                }
            ],
        },
    )
    rx_id = man.json()["prescription_id"]
    regs = (await api_client.get(f"/api/v1/profiles/{p_pid}/prescriptions", params={"actor_user_id": p_uid})).json()["prescriptions"][0]["regimens"]
    await api_client.post(
        f"/api/v1/prescriptions/{rx_id}/verify",
        json={
            "actor_user_id": p_uid,
            "regimens": [
                {
                    "regimen_id": regs[0]["id"],
                    "brand_name": "Dolo 650",
                    "strength": "650 mg",
                    "course_type": "fixed_duration",
                    "schedule_slots": ["morning"],
                    "timing_instruction": "After food",
                    "duration_days": 5,
                    "reminder_time": "08:00",
                    "include": True,
                    "confirmed_accurate": True,
                }
            ],
        },
    )

    # 3. Walk 4 concrete escalation stages: -15m -> 0m platform -> +30m auto-call -> +60m caretaker call
    r1 = await api_client.post(
        "/api/v1/channels/reminders/run-due",
        json={"care_profile_id": p_pid, "simulated_hour": 7, "simulated_minute": 45},
    )
    assert r1.status_code == 200 and r1.json()["actions"][0]["stage"] == "pre_15m"

    r2 = await api_client.post(
        "/api/v1/channels/reminders/run-due",
        json={"care_profile_id": p_pid, "simulated_hour": 8, "simulated_minute": 5},
    )
    assert r2.status_code == 200 and r2.json()["actions"][0]["stage"] == "platform_due"

    r3 = await api_client.post(
        "/api/v1/channels/reminders/run-due",
        json={"care_profile_id": p_pid, "simulated_hour": 8, "simulated_minute": 35},
    )
    assert r3.status_code == 200 and r3.json()["actions"][0]["stage"] == "auto_call_30m"

    r4 = await api_client.post(
        "/api/v1/channels/reminders/run-due",
        json={"care_profile_id": p_pid, "simulated_hour": 9, "simulated_minute": 5},
    )
    assert r4.status_code == 200 and r4.json()["actions"][0]["stage"] == "caretaker_call_60m"

    today_before = (await api_client.get(f"/api/v1/profiles/{p_pid}/today", params={"actor_user_id": p_uid})).json()
    assert any(a["alert_type"] == "missed_dose" and "Caretaker Call Needed" in a["title"] for a in today_before["alerts"])

    # 4. Caretaker presses inline Telegram button after calling parent -> confirms dose & clears escalation alert
    cb = await api_client.post(
        "/api/v1/channels/telegram/webhook",
        json={
            "callback_query": {
                "id": "cb_test_1",
                "from": {"id": 444555666, "first_name": "Beta"},
                "message": {"chat": {"id": 444555666}},
                "data": f"cg_confirm:{p_pid}",
            }
        },
    )
    assert cb.status_code == 200 and cb.json()["ok"] is True

    today_after = (await api_client.get(f"/api/v1/profiles/{p_pid}/today", params={"actor_user_id": p_uid})).json()
    assert today_after["doses"][0]["status"] == "confirmed_intake"
    assert not any("Caretaker Call Needed" in a["title"] for a in today_after["alerts"])

    # 5. Elderly user taps 'Aaj Ki Baat / Story' & sends mood + story on Telegram -> saved directly on CareCircle!
    mood_cb = await api_client.post(
        "/api/v1/channels/telegram/webhook",
        json={
            "callback_query": {
                "id": "cb_test_2",
                "from": {"id": 111222333, "first_name": "Dadaji"},
                "message": {"chat": {"id": 111222333}},
                "data": "mood:happy",
            }
        },
    )
    assert mood_cb.status_code == 200

    story_msg = await api_client.post(
        "/api/v1/channels/telegram/webhook",
        json={
            "message": {
                "chat": {"id": 111222333},
                "from": {"id": 111222333, "first_name": "Dadaji"},
                "text": "Aaj sham ko park mein ghoom kar bahut khush hoon, bachon ki yaad aayi!",
            }
        },
    )
    assert story_msg.status_code == 200 and story_msg.json()["status"] == "moment_saved"

    moments = (await api_client.get(f"/api/v1/family/profiles/{p_pid}/moments", params={"actor_user_id": c_uid})).json()
    assert len(moments["moments"]) >= 2
    assert any("park mein ghoom" in m["story_text"] for m in moments["moments"])


@pytest.mark.asyncio
async def test_bot_3step_setup_gate_devanagari_caretaker_phone_and_daily_brain_game(
    api_client: AsyncClient,
) -> None:
    chat_id = 777666555

    # 1. Cold start -> Setup incomplete; daily med query MUST be gated behind 3-step setup
    cold = await api_client.post(
        "/api/v1/channels/telegram/webhook",
        json={"message": {"chat": {"id": chat_id}, "from": {"id": chat_id}, "text": "/start"}},
    )
    assert cold.status_code == 200 and "🇮🇳 हिन्दी:" in cold.json()["reply"]

    blocked = await api_client.post(
        "/api/v1/channels/telegram/webhook",
        json={"message": {"chat": {"id": chat_id}, "from": {"id": chat_id}, "text": "💊 आज कौन सी दवाई?"}},
    )
    assert blocked.status_code == 200 and blocked.json()["status"] == "setup_required"

    # Step 1: Details inside Bot
    await api_client.post(
        "/api/v1/channels/telegram/webhook",
        json={"message": {"chat": {"id": chat_id}, "from": {"id": chat_id}, "text": "📝 1. मेरा विवरण (Details)"}},
    )
    d_save = await api_client.post(
        "/api/v1/channels/telegram/webhook",
        json={"message": {"chat": {"id": chat_id}, "from": {"id": chat_id}, "text": "Kamla Devi, 72, +919822223333"}},
    )
    assert d_save.status_code == 200 and d_save.json()["status"] == "details_saved"

    # Step 2: Caretaker via Phone Number inside Bot
    await api_client.post(
        "/api/v1/channels/telegram/webhook",
        json={"message": {"chat": {"id": chat_id}, "from": {"id": chat_id}, "text": "👨‍👩‍👧 2. केयरटेकर जोड़ें (Caretaker)"}},
    )
    c_save = await api_client.post(
        "/api/v1/channels/telegram/webhook",
        json={"message": {"chat": {"id": chat_id}, "from": {"id": chat_id}, "text": "Ravi, Son, +919811110000"}},
    )
    assert c_save.status_code == 200 and c_save.json()["status"] == "caretaker_saved"

    # Still gated until Step 3 (Medicine/Rx) is added!
    blocked2 = await api_client.post(
        "/api/v1/channels/telegram/webhook",
        json={"message": {"chat": {"id": chat_id}, "from": {"id": chat_id}, "text": "💊 आज कौन सी दवाई?"}},
    )
    assert blocked2.status_code == 200 and blocked2.json()["status"] == "setup_required"

    # Step 3: Medicine added directly inside Bot
    await api_client.post(
        "/api/v1/channels/telegram/webhook",
        json={"message": {"chat": {"id": chat_id}, "from": {"id": chat_id}, "text": "💊 3. दवाई / पर्चा जोड़ें (Add Rx)"}},
    )
    m_save = await api_client.post(
        "/api/v1/channels/telegram/webhook",
        json={"message": {"chat": {"id": chat_id}, "from": {"id": chat_id}, "text": "Dolo 650 1-0-1 After food 5 days"}},
    )
    assert m_save.status_code == 200 and m_save.json()["status"] == "rx_added"

    # Now ALL 3 steps done -> Full daily menu unlocked with separated Devanagari Hindi + English!
    unlocked = await api_client.post(
        "/api/v1/channels/telegram/webhook",
        json={"message": {"chat": {"id": chat_id}, "from": {"id": chat_id}, "text": "💊 आज कौन सी दवाई?"}},
    )
    assert unlocked.status_code == 200
    assert unlocked.json().get("status") != "setup_required"
    assert "🇮🇳 हिन्दी:" in unlocked.json()["reply"]
    assert "दवाइयाँ" in unlocked.json()["reply"]
    assert "🇬🇧 English:" in unlocked.json()["reply"]
    assert "Dolo 650" in unlocked.json()["reply"]

    # 2. Multi-channel Phone Caretaker Invite (WhatsApp/SMS/Call/Telegram, NOT email-only) + Daily Brain Game
    reg = await api_client.post(
        "/api/v1/auth/register",
        json={"display_name": "Web Parent", "email": "game.parent@example.com", "password": "Password123!"},
    )
    uid, pid = reg.json()["user"]["id"], reg.json()["care_profile_id"]

    phone_inv = await api_client.post(
        "/api/v1/family/caregivers/invite",
        json={
            "actor_user_id": uid,
            "care_profile_id": pid,
            "caregiver_identifier": "+919877766655",
            "caregiver_name": "Neha",
            "relationship_label": "Daughter",
        },
    )
    assert phone_inv.status_code == 201
    inv_data = phone_inv.json()
    assert "wa.me/919877766655" in inv_data["whatsapp_url"]
    assert "sms:+919877766655" in inv_data["sms_url"]
    assert "tel:+919877766655" in inv_data["tel_url"]
    assert "t.me/share/url" in inv_data["telegram_share_url"]

    dc = await api_client.get(f"/api/v1/family/profiles/{pid}/daily-connect", params={"actor_user_id": uid})
    assert dc.status_code == 200
    bundle = dc.json()
    assert len(bundle["puzzles"]) == 3
    p0 = bundle["puzzles"][0]

    ans = await api_client.post(
        f"/api/v1/family/profiles/{pid}/daily-connect/answer",
        json={"actor_user_id": uid, "puzzle_id": p0["id"], "selected_index": p0["correct_index"]},
    )
    assert ans.status_code == 200 and ans.json()["awarded_points"] == 10

    react = await api_client.post(
        f"/api/v1/family/profiles/{pid}/daily-connect/react",
        json={"actor_user_id": uid, "target": "joke", "note": "Haha loved it!"},
    )
    assert react.status_code == 200 and len(react.json()["reactions"]) == 1





