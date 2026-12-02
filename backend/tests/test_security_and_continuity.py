"""Comprehensive security, isolation, continuity, and refill-planning tests."""

import hashlib
import hmac
import json
from datetime import date, timedelta

import httpx
import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.core.config import get_settings
from app.core.database import get_db
from app.core.security import rate_limiter, validate_safe_url
from app.db.models import (
    CareInboxItem,
    CareProfile,
    Clinic,
    ClinicMembership,
    ClinicPatientAssignment,
    User,
)
from app.modules.carerx.refill_plan import estimate_refill_run_out


async def _register_user(
    api_client: httpx.AsyncClient,
    email: str,
    display_name: str,
    phone: str = "9876543210",
    password: str = "StrongPass123!",
) -> dict[str, str]:
    res = await api_client.post(
        "/api/v1/auth/register",
        json={
            "display_name": display_name,
            "email": email,
            "phone": phone,
            "password": password,
            "preferred_language": "hinglish",
        },
    )
    assert res.status_code == 201, res.text
    data = res.json()
    return {
        "user_id": data["user"]["id"],
        "token": data["token"],
        "profile_id": data["care_profile_id"],
    }


def _app_from_client(api_client: httpx.AsyncClient):
    return api_client._transport.app  # type: ignore[attr-defined]


@pytest.mark.asyncio
async def test_cross_tenant_isolation_roles_revoked_consent_and_spoofing(api_client: httpx.AsyncClient):
    """Verify two clinics, two patients, reception least privilege, doctor-only gates, revoked consent, and spoofing denial."""
    doc_a = await _register_user(api_client, "doca@clinic.in", "Dr. A Rao", "9810000001")
    staff_a = await _register_user(api_client, "staffa@clinic.in", "Nurse Asha", "9810000002")
    rec_a = await _register_user(api_client, "reca@clinic.in", "Desk Meena", "9810000003")
    doc_b = await _register_user(api_client, "docb@clinic.in", "Dr. B Verma", "9810000004")
    patient_a = await _register_user(api_client, "pata@home.in", "Kanta Patient A", "9810000005")
    caregiver = await _register_user(api_client, "caregiver@home.in", "Son Caregiver", "9810000006")
    patient_b = await _register_user(api_client, "patb@home.in", "Mohan Patient B", "9810000007")

    app = _app_from_client(api_client)
    db_gen = app.dependency_overrides[get_db]()
    db = await anext(db_gen)
    try:
        clinic_a = Clinic(slug="clinic-a", name="Clinic A", phone="011-1111")
        clinic_b = Clinic(slug="clinic-b", name="Clinic B", phone="011-2222")
        db.add_all([clinic_a, clinic_b])
        await db.flush()

        db.add_all(
            [
                ClinicMembership(clinic_id=clinic_a.id, user_id=doc_a["user_id"], role="doctor"),
                ClinicMembership(clinic_id=clinic_a.id, user_id=staff_a["user_id"], role="staff"),
                ClinicMembership(clinic_id=clinic_a.id, user_id=rec_a["user_id"], role="reception"),
                ClinicMembership(clinic_id=clinic_b.id, user_id=doc_b["user_id"], role="doctor"),
                ClinicPatientAssignment(
                    clinic_id=clinic_a.id,
                    care_profile_id=patient_a["profile_id"],
                    assigned_doctor_id=doc_a["user_id"],
                    visit_reason="BP follow-up",
                ),
                ClinicPatientAssignment(
                    clinic_id=clinic_b.id,
                    care_profile_id=patient_b["profile_id"],
                    assigned_doctor_id=doc_b["user_id"],
                    visit_reason="Sugar check",
                ),
            ]
        )
        await db.commit()
        clinic_a_id = clinic_a.id
    finally:
        await db_gen.aclose()

    # 1. Unauthenticated clinic request -> 401
    unauth = await api_client.get("/api/v1/clinic/dashboard")
    assert unauth.status_code == 401

    # 2. Session identity spoofing attempt on /today -> 403
    spoof = await api_client.get(
        f"/api/v1/profiles/{patient_a['profile_id']}/today?actor_user_id={patient_a['user_id']}",
        headers={"Authorization": f"Bearer {patient_b['token']}"},
    )
    assert spoof.status_code == 403

    # 3. Grant active CareCircle caregiver consent -> caregiver submits question -> revoke -> denied
    inv = await api_client.post(
        "/api/v1/family/caregivers/invite",
        headers={"Authorization": f"Bearer {patient_a['token']}"},
        json={
            "actor_user_id": patient_a["user_id"],
            "care_profile_id": patient_a["profile_id"],
            "caregiver_identifier": "caregiver@home.in",
            "caregiver_name": "Son Caregiver",
            "relationship_label": "Son",
            "can_view_adherence": True,
            "can_edit_regimen": False,
        },
    )
    assert inv.status_code == 201, inv.text
    grant_id = inv.json()["membership_id"]

    cg_q = await api_client.post(
        "/api/v1/clinic/patient-questions",
        headers={"Authorization": f"Bearer {caregiver['token']}"},
        json={
            "clinic_id": clinic_a_id,
            "care_profile_id": patient_a["profile_id"],
            "category": "question",
            "subject": "Morning dizziness <script>alert(1)</script>",
            "message": "Should morning pill wait until tea? <img src=x onerror=alert(1)>",
        },
    )
    assert cg_q.status_code == 201, cg_q.text
    inbox_id = cg_q.json()["id"]

    # Revoke caregiver consent between requests
    revoke = await api_client.patch(
        f"/api/v1/family/consents/{grant_id}",
        headers={"Authorization": f"Bearer {patient_a['token']}"},
        json={
            "actor_user_id": patient_a["user_id"],
            "can_view_adherence": False,
            "status": "revoked",
        },
    )
    assert revoke.status_code == 200, revoke.text

    cg_after_revoke = await api_client.post(
        "/api/v1/clinic/patient-questions",
        headers={"Authorization": f"Bearer {caregiver['token']}"},
        json={
            "clinic_id": clinic_a_id,
            "care_profile_id": patient_a["profile_id"],
            "category": "question",
            "subject": "After revoke",
            "message": "Should fail now",
        },
    )
    assert cg_after_revoke.status_code == 403

    # 4. Cross-tenant checks: Dr. B cannot read Clinic A patient or Clinic A inbox
    cross_detail = await api_client.get(
        f"/api/v1/clinic/patients/{patient_a['profile_id']}",
        headers={"Authorization": f"Bearer {doc_b['token']}"},
    )
    assert cross_detail.status_code == 403

    cross_reply = await api_client.post(
        f"/api/v1/clinic/inbox/{inbox_id}/reply",
        headers={"Authorization": f"Bearer {doc_b['token']}"},
        json={"reply_text": "Cross clinic attempt"},
    )
    assert cross_reply.status_code == 403

    # 5. Reception least-privilege check: sees redacted inbox, blocked from patient detail & doctor reply
    rec_inbox = await api_client.get(
        "/api/v1/clinic/inbox",
        headers={"Authorization": f"Bearer {rec_a['token']}"},
    )
    assert rec_inbox.status_code == 200
    assert rec_inbox.json()["items"][0]["clinical_redacted"] is True
    assert rec_inbox.json()["items"][0]["patient_message"] is None
    assert rec_inbox.json()["items"][0]["subject"] == "Routing & Callback Request"
    assert "dizziness" not in rec_inbox.text.lower()

    rec_detail = await api_client.get(
        f"/api/v1/clinic/patients/{patient_a['profile_id']}",
        headers={"Authorization": f"Bearer {rec_a['token']}"},
    )
    assert rec_detail.status_code == 403

    rec_reply = await api_client.post(
        f"/api/v1/clinic/inbox/{inbox_id}/reply",
        headers={"Authorization": f"Bearer {rec_a['token']}"},
        json={"reply_text": "Reception cannot reply clinically"},
    )
    assert rec_reply.status_code == 403

    # 6. Staff cannot approve doctor-only instructions or replies
    staff_inst = await api_client.post(
        f"/api/v1/clinic/patients/{patient_a['profile_id']}/instructions",
        headers={"Authorization": f"Bearer {staff_a['token']}"},
        json={"title": "Unauthorized", "instruction_text": "Staff cannot approve"},
    )
    assert staff_inst.status_code == 403

    # 7. Doctor creates versioned instructions v1 & v2 (v1 preserved) + approved reply + inert XSS check
    v1 = await api_client.post(
        f"/api/v1/clinic/patients/{patient_a['profile_id']}/instructions",
        headers={"Authorization": f"Bearer {doc_a['token']}"},
        json={
            "title": "BP Routine",
            "instruction_text": "Take Amlong 5mg after light breakfast.",
            "diet_notes": "Low salt lunch.",
        },
    )
    assert v1.status_code == 201
    v2 = await api_client.post(
        f"/api/v1/clinic/patients/{patient_a['profile_id']}/instructions",
        headers={"Authorization": f"Bearer {doc_a['token']}"},
        json={
            "title": "BP Routine",
            "instruction_text": "Take Amlong 5mg 20 mins after breakfast.",
            "diet_notes": "Avoid pickle and papad.",
            "change_summary": "Clarified 20-min gap",
        },
    )
    assert v2.status_code == 201
    assert v2.json()["version"] == 2
    assert v2.json()["supersedes_id"] == v1.json()["id"]

    reply = await api_client.post(
        f"/api/v1/clinic/inbox/{inbox_id}/reply",
        headers={"Authorization": f"Bearer {doc_a['token']}"},
        json={"reply_text": "Yes, eat breakfast first then take the tablet.", "close_item": True},
    )
    assert reply.status_code == 200

    detail = await api_client.get(
        f"/api/v1/clinic/patients/{patient_a['profile_id']}",
        headers={"Authorization": f"Bearer {doc_a['token']}"},
    )
    assert detail.status_code == 200
    versions = [i["version"] for i in detail.json()["instructions"]]
    assert sorted(versions) == [1, 2]
    assert "<script>alert(1)</script>" in detail.json()["inbox_items"][0]["subject"]

    # 8. Authenticated clinic call simulation: identity gate, event replay dedup, & "Haan, abhi leni hai"
    call_start = await api_client.post(
        f"/api/v1/clinic/patients/{patient_a['profile_id']}/calls/simulate",
        headers={"Authorization": f"Bearer {doc_a['token']}"},
        json={"action": "start"},
    )
    assert call_start.status_code == 200
    cs_id = call_start.json()["call_session_id"]

    call_verify = await api_client.post(
        f"/api/v1/clinic/patients/{patient_a['profile_id']}/calls/simulate",
        headers={"Authorization": f"Bearer {doc_a['token']}"},
        json={"call_session_id": cs_id, "action": "verify_identity", "identity_digits": "55"},
    )
    assert call_verify.status_code == 200
    assert call_verify.json()["identity_verified"] is True

    call_not_yet = await api_client.post(
        f"/api/v1/clinic/patients/{patient_a['profile_id']}/calls/simulate",
        headers={"Authorization": f"Bearer {doc_a['token']}"},
        json={
            "call_session_id": cs_id,
            "action": "answer",
            "utterance": "Haan, abhi leni hai",
            "event_id": "evt-sync-1",
        },
    )
    assert call_not_yet.status_code == 200
    assert call_not_yet.json()["outcome"] == "not_yet_taken"

    call_dup = await api_client.post(
        f"/api/v1/clinic/patients/{patient_a['profile_id']}/calls/simulate",
        headers={"Authorization": f"Bearer {doc_a['token']}"},
        json={
            "call_session_id": cs_id,
            "action": "confirm_readback",
            "event_id": "evt-sync-1",
        },
    )
    assert call_dup.status_code == 200
    assert call_dup.json().get("duplicate_ignored") is True


@pytest.mark.asyncio
async def test_no_login_demo_isolation_and_call_truth_rules(api_client: httpx.AsyncClient):
    """Verify isolated sample demo needs no auth, cannot touch real tables, and obeys Hindi call truth rules."""
    app = _app_from_client(api_client)
    db_gen = app.dependency_overrides[get_db]()
    db = await anext(db_gen)
    try:
        real_profiles_before = len((await db.scalars(select(CareProfile))).all())
        real_inbox_before = len((await db.scalars(select(CareInboxItem))).all())
    finally:
        await db_gen.aclose()

    ses = await api_client.post("/api/v1/demo/session", json={"reset": True})
    assert ses.status_code == 200
    sid = ses.json()["session_id"]
    assert sid.startswith("demo-")
    assert ses.json()["flagsmith_independent"] is True

    # Identity verification required before any medicine disclosure or response processing
    before_id = await api_client.post(
        "/api/v1/demo/call/step",
        json={"session_id": sid, "action": "speak", "utterance": "Haan le li"},
    )
    assert before_id.status_code == 403

    verify = await api_client.post(
        "/api/v1/demo/call/step",
        json={"session_id": sid, "action": "verify_identity", "identity_digits": "67"},
    )
    assert verify.status_code == 200
    assert verify.json()["call_state"]["identity_verified"] is True

    # Ambiguous future intent must NEVER become taken
    not_yet = await api_client.post(
        "/api/v1/demo/call/step",
        json={"session_id": sid, "action": "speak", "utterance": "Haan, abhi leni hai"},
    )
    assert not_yet.status_code == 200
    assert not_yet.json()["call_state"]["outcome"] == "not_yet_taken"
    assert not_yet.json()["call_state"]["dose_status"] != "confirmed_intake"

    # Silence / disconnect never confirms intake
    silence = await api_client.post(
        "/api/v1/demo/call/step",
        json={"session_id": sid, "action": "silence"},
    )
    assert silence.status_code == 200
    assert silence.json()["call_state"]["dose_status"] == "unconfirmed_intake"

    # Clear taken requires explicit read-back before updating timeline once
    report_taken = await api_client.post(
        "/api/v1/demo/call/step",
        json={"session_id": sid, "action": "speak", "utterance": "Haan Amlong 5mg le li"},
    )
    assert report_taken.status_code == 200
    assert report_taken.json()["call_state"]["outcome"] == "awaiting_readback"
    assert report_taken.json()["call_state"]["confirmed_recorded_once"] is False

    confirm1 = await api_client.post(
        "/api/v1/demo/call/step",
        json={"session_id": sid, "action": "confirm_readback"},
    )
    assert confirm1.status_code == 200
    assert confirm1.json()["call_state"]["dose_status"] == "confirmed_intake"
    assert confirm1.json()["call_state"]["confirmed_recorded_once"] is True
    tl_count_after_first = len(confirm1.json()["timeline"])

    # Repeated confirm does NOT duplicate timeline intake entry
    confirm2 = await api_client.post(
        "/api/v1/demo/call/step",
        json={"session_id": sid, "action": "confirm_readback"},
    )
    assert confirm2.status_code == 200
    assert len(confirm2.json()["timeline"]) == tl_count_after_first

    # Callback + doctor reply creates versioned v2 while keeping v1 and redacted reception view
    cb = await api_client.post(
        "/api/v1/demo/call/step",
        json={"session_id": sid, "action": "keypad", "keypad_digit": "9"},
    )
    assert cb.status_code == 200
    demo_inbox_id = cb.json()["inbox"][0]["id"]
    assert cb.json()["reception_inbox_view"][0]["clinical_redacted"] is True

    rep = await api_client.post(
        "/api/v1/demo/clinic/reply",
        json={
            "session_id": sid,
            "inbox_id": demo_inbox_id,
            "reply_text": "Take after breakfast today.",
            "create_instruction": True,
        },
    )
    assert rep.status_code == 200
    assert len(rep.json()["instructions"]) == 2

    # Ensure zero pollution of real clinical tables
    db_gen2 = app.dependency_overrides[get_db]()
    db2 = await anext(db_gen2)
    try:
        assert len((await db2.scalars(select(CareProfile))).all()) == real_profiles_before
        assert len((await db2.scalars(select(CareInboxItem))).all()) == real_inbox_before
    finally:
        await db_gen2.aclose()


@pytest.mark.asyncio
async def test_csrf_uploads_rate_limit_webhooks_url_and_refill_plan(api_client: httpx.AsyncClient):
    """Test upload limits, safe URL validation, cookie CSRF/Origin enforcement, 429 rate limit, webhooks, and refill plan."""
    # 1. URL scheme validation
    assert validate_safe_url("https://care-rakho.vercel.app/path") == "https://care-rakho.vercel.app/path"
    with pytest.raises(HTTPException) as url_exc:
        validate_safe_url("javascript:alert(1)")
    assert url_exc.value.status_code == 400

    # 2. Cookie session + CSRF/Origin checks
    user = await _register_user(api_client, "csrf@home.in", "CSRF Tester", "9820000001")
    cookie_res = await api_client.post(
        "/api/v1/auth/cookie-session",
        headers={"Authorization": f"Bearer {user['token']}"},
    )
    assert cookie_res.status_code == 200
    csrf_tok = cookie_res.json()["csrf_token"]

    # Bad Origin on cookie-authenticated mutation -> 403
    bad_origin = await api_client.patch(
        "/api/v1/auth/me",
        headers={"Origin": "https://evil.example.com", "X-CSRF-Token": csrf_tok},
        json={"display_name": "Hacked"},
    )
    assert bad_origin.status_code == 403

    # Missing X-CSRF-Token on cookie-authenticated mutation -> 403
    no_csrf = await api_client.patch(
        "/api/v1/auth/me",
        headers={"Origin": "http://localhost:3000"},
        json={"display_name": "Missing CSRF"},
    )
    assert no_csrf.status_code == 403

    # Valid Origin + CSRF + HttpOnly cookie -> 200
    good_cookie_mut = await api_client.patch(
        "/api/v1/auth/me",
        headers={"Origin": "http://localhost:3000", "X-CSRF-Token": csrf_tok},
        json={"display_name": "Verified Cookie User"},
    )
    assert good_cookie_mut.status_code == 200
    assert good_cookie_mut.json()["user"]["display_name"] == "Verified Cookie User"

    await api_client.post("/api/v1/auth/logout")

    # 3. Upload validation: reject bad extension (.exe -> 415) & oversized (>8MB -> 413)
    bad_ext = await api_client.post(
        f"/api/v1/profiles/{user['profile_id']}/prescriptions/upload",
        headers={"Authorization": f"Bearer {user['token']}"},
        data={"actor_user_id": user["user_id"]},
        files={"file": ("payload.exe", b"MZ...", "application/octet-stream")},
    )
    assert bad_ext.status_code == 415

    oversized = await api_client.post(
        f"/api/v1/profiles/{user['profile_id']}/prescriptions/upload",
        headers={"Authorization": f"Bearer {user['token']}"},
        data={"actor_user_id": user["user_id"]},
        files={"file": ("big.png", b"a" * (8 * 1024 * 1024 + 64), "image/png")},
    )
    assert oversized.status_code == 413

    # 4. Webhook authenticity & replay deduplication
    app = _app_from_client(api_client)
    settings = app.dependency_overrides[get_settings]()
    orig_wa_secret = settings.whatsapp_app_secret
    settings.whatsapp_app_secret = "unit-test-wa-secret"
    try:
        wa_payload = {
            "entry": [
                {
                    "changes": [
                        {
                            "value": {
                                "messages": [
                                    {
                                        "id": "wamid.dup.001",
                                        "from": "919820000001",
                                        "type": "text",
                                        "text": {"body": "namaste"},
                                    }
                                ]
                            }
                        }
                    ]
                }
            ]
        }
        raw_bytes = json.dumps(wa_payload).encode("utf-8")
        forged = await api_client.post(
            "/api/v1/channels/whatsapp/webhook",
            content=raw_bytes,
            headers={"Content-Type": "application/json", "X-Hub-Signature-256": "sha256=deadbeef"},
        )
        assert forged.status_code == 403

        sig = "sha256=" + hmac.new(b"unit-test-wa-secret", raw_bytes, hashlib.sha256).hexdigest()
        first = await api_client.post(
            "/api/v1/channels/whatsapp/webhook",
            content=raw_bytes,
            headers={"Content-Type": "application/json", "X-Hub-Signature-256": sig},
        )
        assert first.status_code == 200
        assert first.json()["status"] == "received"

        from app.db.models import ChannelEvent

        db_gen_ev1 = app.dependency_overrides[get_db]()
        db_ev1 = await anext(db_gen_ev1)
        try:
            count_after_first = len((await db_ev1.scalars(select(ChannelEvent))).all())
        finally:
            await db_gen_ev1.aclose()

        replay = await api_client.post(
            "/api/v1/channels/whatsapp/webhook",
            content=raw_bytes,
            headers={"Content-Type": "application/json", "X-Hub-Signature-256": sig},
        )
        assert replay.status_code == 200

        db_gen_ev2 = app.dependency_overrides[get_db]()
        db_ev2 = await anext(db_gen_ev2)
        try:
            count_after_replay = len((await db_ev2.scalars(select(ChannelEvent))).all())
        finally:
            await db_gen_ev2.aclose()
        assert count_after_replay == count_after_first
    finally:
        settings.whatsapp_app_secret = orig_wa_secret

    # 5. Auth rate limiting -> 429 + Retry-After + non-enumerating error message + reset
    rate_limiter.reset()
    saw_429 = False
    for _ in range(15):
        attempt = await api_client.post(
            "/api/v1/auth/login",
            json={"email": "nonexistent@home.in", "password": "wrong"},
        )
        if attempt.status_code == 401:
            assert attempt.json()["detail"] == "Invalid email or password."
        if attempt.status_code == 429:
            assert "Retry-After" in attempt.headers
            saw_429 = True
            break
    assert saw_429 is True
    rate_limiter.reset()
    after_reset = await api_client.post(
        "/api/v1/auth/login",
        json={"email": "nonexistent@home.in", "password": "wrong"},
    )
    assert after_reset.status_code == 401

    # 6. Simulated Refill Tracking run-out helper tests
    today = date(2026, 12, 3)
    chronic = estimate_refill_run_out(
        remaining_units=8,
        schedule_slots=["morning", "night"],
        course_type="chronic",
        today=today,
    )
    assert chronic["estimated_days_left"] == 4
    assert chronic["estimated_run_out_date"] == (today + timedelta(days=4)).isoformat()
    assert chronic["early_reminder_due"] is True

    sos = estimate_refill_run_out(
        remaining_units=10,
        schedule_slots=["sos"],
        course_type="as_needed_sos",
        today=today,
    )
    assert sos["estimated_days_left"] is None
    assert sos["early_reminder_due"] is False

    db_gen = app.dependency_overrides[get_db]()
    db = await anext(db_gen)
    try:
        assert await db.scalar(select(User).where(User.id == user["user_id"])) is not None
    finally:
        await db_gen.aclose()
