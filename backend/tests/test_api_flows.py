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





