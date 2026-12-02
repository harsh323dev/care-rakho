# CareRakho — Care Continuity MVP Security, Architecture & Roadmap

This document covers the **Care Continuity MVP** slice implemented on `feat/care-continuity-mvp` (no-login Hindi/Hinglish sample phone flow, Clinic Portal, least-privilege authorization, CSRF/rate-limiting/webhook security, Next Milestone refill schema & plan, and pilot roadmap).

---

## 1. Threat Model & Trust Boundaries

| Boundary | Intended Actors | Enforcement Implemented |
|---|---|---|
| **No-Login Sample Demo** (`/api/v1/demo/*`) | Anonymous visitors | Strictly scoped to `AppSetting` keys prefixed `demo_state:*`. Cannot query or mutate `CareProfile`, `Prescription`, `ClinicianInstruction`, `CareInboxItem`, or `User`. Fictional patient (`Kanta Devi (Sample), 67`). Flagsmith-independent. |
| **Patient & Caregiver Portal** (`/api/v1/profiles/*`, `/api/v1/family/*`, `/api/v1/clinic/patient-questions*`) | Patient owner + active consented `CareCircleMembership` | Session token (`Bearer` or `HttpOnly` cookie `carerakho_session`) verified via `require_verified_session` / `resolve_actor_user_id`. Body/query `actor_user_id` mismatches against verified session return `403`. Revoked caregiver consent takes effect on the next request. |
| **Clinic / Staff / Doctor Boundary** (`/api/v1/clinic/*`) | `doctor`, `staff`, `reception` members of the patient's assigned clinic | Multi-tenant isolation via `ClinicMembership` + `ClinicPatientAssignment`. Cross-clinic reads/writes return `403`. Doctors only may create versioned instructions (`ClinicianInstruction`) or approve replies (`POST /inbox/{id}/reply`). Reception sees routing & callback metadata only (`clinical_redacted: true`; blocked `403` from patient detail/timeline). |
| **Webhook & Call Adapters** (`/api/v1/channels/*/webhook`, `/api/v1/clinic/patients/*/calls/simulate`) | Telegram, Meta WhatsApp, Twilio, and mock telephony state machine | Signature/token verification (`X-Hub-Signature-256`, `X-Telegram-Bot-Api-Secret-Token`, `X-Twilio-Signature`), replay deduplication via `WebhookReplayEvent` (`event_id`) and `CallSession.last_event_id`. No public unauthenticated demo callbacks. |

---

## 2. Implemented & Tested Controls vs. Production Readiness Gaps

| Control | Status | Details & Evidence | Production Readiness Gate |
|---|---|---|---|
| **Tenant, Role & Revoked Consent AuthZ** | Implemented & Tested | `ClinicMembership`, `ClinicPatientAssignment`, `assert_profile_access`, `resolve_actor_user_id` verified in `test_cross_tenant_isolation_roles_revoked_consent_and_spoofing`. | Enforce mandatory clinic onboarding review before issuing `doctor`/`staff` roles in production. |
| **XSS & Security Headers** | Implemented & Tested | React JSX text rendering (zero `dangerouslySetInnerHTML`/`innerHTML`), `validate_safe_url` (`http`/`https`/`tel`/`mailto`), backend & Next.js CSP / `X-Frame-Options: DENY` / `nosniff` / `Referrer-Policy: no-referrer`. Regression test keeps `<script>alert(1)</script>` inert. | Remove `'unsafe-inline'` in Next.js `script-src` via nonces if strict Tier-1 CSP audit is required. |
| **CSRF & HttpOnly Cookies** | Implemented & Tested | `carerakho_session` (`HttpOnly`, `SameSite=Lax`, `Secure` in prod) + CSRF double-submit header (`X-CSRF-Token`) + strict `Origin`/`Referer` verification (`403` on mismatch) verified in `test_csrf_uploads_rate_limit_webhooks_url_and_refill_plan`. | Pin exact production `CORS_ORIGINS` env var on deployment host (`Render` / `Vercel`). |
| **Upload & Input Validation** | Implemented & Tested | Extension + MIME allowlist (`8 MB` Rx / `15 MB` media), path traversal sanitization (`413` / `415`), parameterized SQLAlchemy ORM queries, generic auth error (`"Invalid email or password."`). | Add async malware scanning (e.g. ClamAV) on uploaded binary artifacts before scaling. |
| **Rate Limiting** | **Local Limiter Only (Test-Verified, Production Blocker)** | `LocalSlidingWindowRateLimiter` (`is_shared_store=False`) returns `429` + `Retry-After` on auth, demo, messages, and inbox routes. Limits: auth `10/60s`, demo `30/60s`, messages/writes `20/60s`. | **Production Blocker:** Replace local in-memory limiter with a shared `REDIS_URL` store (`Redis`) before multi-instance / autoscaled deployment. |
| **Audit Logging & Minimal Data** | Implemented & Tested | `sanitize_audit_details` strips raw notes, transcripts, and health prose (`[redacted]`) from `AuditLog`. Demo mode records no raw call audio. | Configure automated DB retention/deletion cron for `ChannelEvent`, `CallSession`, and `WebhookReplayEvent` (e.g., 90-day clinical retention policy). |
| **Phone Truth & Clinical Boundaries** | Implemented & Tested | Identity gate before disclosures, `"Haan, abhi leni hai"` stays pending, silence/disconnect stays unconfirmed, read-back required before single idempotent `confirmed_intake`, callback creates owned inbox item, instruction edits append `v1 -> v2`. | Connect licensed Indian telephony carrier + DND/TRAI DLT template registration for live outbound calling. |

---

## 3. Data Retention & Privacy Expectations

- **Minimal Metadata First:** No raw voice recordings are persisted by default. `CallSession.transcript_summary` records structured outcome summaries, not verbatim full-call audio.
- **Zero PHI in URLs/Logs:** Patient names, salts, and notes are never placed in query URLs or emitted in `AuditLog` JSON metadata (`sanitize_audit_details`).
- **Right to Revoke & Delete:** Patients can immediately revoke CareCircle caregiver consent (`PATCH /api/v1/family/consents/{id}`), stopping subsequent clinical reads/questions on the very next request.

---

## 4. Next Milestone Plan: Simulated Refill Tracking (Schema & Plan Only)

- **Schema Defined:** `RefillRequest` table in `backend/app/db/models.py` tracking `clinic_id`, `care_profile_id`, `regimen_id`, `estimated_run_out_date`, `estimated_days_left`, `uncertainty_note`, `status` (`reminder_due | requested | clinic_review | pharmacy_checking | confirmed_by_patient | cancelled`), `requires_new_rx`, `licensed_pharmacy_name`, `pharmacy_license_id`, `availability_eta`, `patient_confirmed_at`, and consent/audit trails.
- **Deterministic Estimator (`app/modules/carerx/refill_plan.py`):** `estimate_refill_run_out()` calculates run-out from clinician-verified `schedule_slots` and patient-reported `remaining_units`, triggers an `early_reminder_due` flag when `<= 5 days` remain, and surfaces explicit uncertainty for missed/unconfirmed doses or `as_needed_sos` medicines.
- **Safety & Regulatory Gates (Required Before Any Live Refill Pilot):**
  1. Separate basic consumables/supplies from scheduled prescription medications.
  2. Clinic review and a **new valid prescription** whenever chronic duration or Schedule H/H1 rules require one.
  3. **Licensed pharmacy verification** (`Drug License No.` check), real availability & ETA confirmation, and **explicit patient confirmation** before any dispatch.
  4. **Explicit Exclusions in This Build:** No live pharmacy checkout, automatic orders, brand/salt substitutions, online payments, or unapproved pharmacy APIs. A doctor approval button alone does **not** establish dispensing legality — local state pharmacy licensing, tele-prescription guidelines, and privacy legal review are mandatory launch gates.

---

## 5. Pilot & Real-Telephony Roadmap (Future Milestones — Not This Build)

- **Outbound Telephony & Quiet Hours:** Integrate licensed telephony with verified CLI, India DND/quiet-hour enforcement (e.g., no automated calls between 9:00 PM and 8:00 AM IST), consent recording, and keypad DTMF fallback for feature phones.
- **Operational Pilot Gates:** Run staff dry-runs on synthetic patients (verified `doctor`/`staff`/`reception` boundary behavior) before any patient cohort; validate operational assumptions (e.g., whether a clinic serves ~15 follow-up calls/day or scales to ~50 — treated strictly as a pilot hypothesis to measure, not a guaranteed SLA).
- **Clear Urgent-Help Boundaries:** Every patient question screen, call prompt, and inbox window displays **"Not a 24/7 emergency monitor — call 112 in an emergency."**
