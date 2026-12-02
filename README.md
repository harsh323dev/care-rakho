# CareRakho — Your Personal Healthcare Companion

**अपनों का ख्याल, हर कदम पर।**

CareRakho is a multilingual, voice-first personal healthcare companion designed for elderly patients, low-digital-literacy households, and remote working families across India.

## Quick Start (Zero Secret Keys Required)

CareRakho starts completely out-of-the-box with **one command** and **zero API keys** using synthetic demo data for the Sharma Family (`Ramesh, 68`, `Sunita, 64`, and `Priya, 34`):

```bash
docker compose up --build
```
*(Or `docker-compose up --build` depending on your Docker CLI version.)*

- **Frontend (Voice-First PWA):** http://localhost:3000
- **Backend API & OpenAPI Docs:** http://localhost:8000/docs
- **Health Check:** http://localhost:8000/healthz

### Dual-Mode AI Behavior
- **Local Safe Mode (Default — Zero Keys):** Works immediately with browser Web Speech dictation/readback, 5 one-tap Hindi/Hinglish voice test scenarios, deterministic CareSafe allergy/duplicate-salt/red-flag checks, and synthetic sample prescriptions (`Augmentin 625` Penicillin allergy check & `Dolo + Crocin` duplicate Paracetamol check).
- **Enhanced Cloud AI (Optional Free Tiers):** Copy `.env.example` to `.env` and add optional free-tier `GROQ_API_KEY` (Hindi/Hinglish Whisper STT) and/or `GEMINI_API_KEY` (synthetic prescription vision parsing).

## Architecture Highlights
- **CareRx:** Preserves uploaded prescription documents (SHA-256) and enforces a mandatory **Human Verification Gate** before any dose schedule becomes active. Distinguishes fixed-course medications from `as_needed_sos`.
- **CareSafe:** Deterministic rule engine checking active salt normalization (`rapidfuzz`), allergy cross-reactivity, duplicate ingredients, and Hindi/Hinglish red-flag symptoms (e.g., *"chakkar aa rahe hain"*).
- **CareCircle:** Multi-patient family dashboard where every user manages their own health profile **and** holds granular, immediately revocable caregiver consents.
- **CareRecovery & CareMemory:** Strict dose truth tracking (`confirmed_intake` vs `reported_missed` vs `unconfirmed_intake`—never auto-confirming on ambiguity) plus append-only audit logs and provenance labels.

## Running Automated Tests

```bash
cd backend
pip install -e ".[dev]"
pytest tests -v
# 54 tests: 27 original + 27 Flagsmith integration tests
```

---

## 🚩 Flagsmith Feature Flags — WeMakeDevs Toggle Wars Hackathon

Branch: `feat/flagsmith-integration`

### Setup

1. **Get a Flagsmith account** at https://app.flagsmith.com (free tier is sufficient).
2. Create a **Project** named `CareRakho` and an **Environment** named `development`.
3. Copy your **Server-side SDK key** (Environments → Keys → Server-side).
4. Add to your `.env`:
   ```
   FLAGSMITH_SERVER_KEY=ser.your_server_side_key_here
   FLAGSMITH_API_URL=https://edge.api.flagsmith.com/api/v1/
   ```

### Environment Variables

| Variable | Required | Description |
|---|---|---|
| `FLAGSMITH_SERVER_KEY` | Optional | Server-side SDK key. Leave empty to use safe defaults. |
| `FLAGSMITH_API_URL` | Optional | Override for self-hosted Flagsmith. |

> **Security:** `FLAGSMITH_SERVER_KEY` is a **server-side secret**. It is never exposed to browsers or included in client builds.

### Defined Feature Flags

Create these flags in your Flagsmith dashboard (all boolean unless noted):

| Flag Name | Type | Default | Description |
|---|---|---|---|
| `daily_connect_panel_enabled` | Boolean | `true` | Show Daily Brain Booster & Family Connect panel |
| `voice_first_onboarding` | **Multivariate** | `control` | A/B experiment (see below) |
| `telegram_bot_banner_enabled` | Boolean | `true` | Show Telegram deeplink banner on login |
| `family_reunion_nudge_enabled` | Boolean | `true` | Enable Family Reunion Story nudge |
| `caretaker_invite_multichannel` | Boolean | `true` | WhatsApp/Telegram/SMS invite links |

> **Safety invariant:** Medication safety (CareSafe), emergency escalations, authentication, and consent enforcement are **never** placed behind feature flags.

### A/B Experiment: `voice_first_onboarding`

#### Hypothesis
> Elderly users assigned to the **voice-first onboarding flow** (`treatment`) will complete their first care profile setup at a significantly higher rate than those shown the classic tab-based onboarding (`control`), because large-text voice prompts reduce friction for low-digital-literacy users.

#### Flagsmith Setup (Multivariate)
1. Create flag `voice_first_onboarding` → type **Multivariate**.
2. Add two variants:
   - `control` — 50% weight (classic tab-based onboarding)
   - `treatment` — 50% weight (voice-first with 🎙️ badge and adapted copy)
3. Enable the flag and deploy.

#### How It Works
- **Stable allocation:** Each browser session gets a random UUID stored in `sessionStorage` → SHA-256 hashed → passed to Flagsmith as an anonymous identity. Same session always gets the same variant.
- **No PII transmitted:** Only the SHA-256 hash is sent to Flagsmith. No names, emails, medical records, or phone numbers.
- **Exposure tracking:** `POST /api/v1/flags/experiment/exposure` fires once per session when the onboarding UI renders.
- **Conversion metric:** `POST /api/v1/flags/experiment/conversion` with `metric=onboarding_completed` fires when the user authenticates successfully.

#### API Endpoints

```
GET  /api/v1/flags                                 → all flags + sdk status
GET  /api/v1/flags/{flag_name}                     → single flag state
GET  /api/v1/flags/experiment/onboarding-variant   → variant for a session
POST /api/v1/flags/experiment/exposure             → record variant exposure
POST /api/v1/flags/experiment/conversion           → record conversion event
```

#### Architecture Diagram

```
Browser (anonymous sessionId) ──▶ /api/v1/flags/experiment/onboarding-variant
                                            │
                              SHA-256 hash the sessionId
                                            │
                                   Flagsmith SDK (server-side)
                                            │
                              Returns: "control" or "treatment"
                                            │
                              Backend returns variant to browser
                                            │
         ┌──────────────────────────────────┴────────────────────────────────┐
         │  control                                              treatment     │
         │  Classic tab-based AuthPanel                 🎙️ Voice-First Auth  │
         │  "Quick Telegram Login"                 "Voice-First Quick Start"  │
         └──────────────────────────────────┬────────────────────────────────┘
                                            │
                              On auth success → track conversion
```

### Synthetic Traffic Script

For hackathon demonstration purposes only. All data is explicitly labelled `[SYNTHETIC]`.

```bash
# Dry run (prints requests without sending)
python scripts/synthetic_traffic.py --sessions 200 --dry-run

# Against local dev server
python scripts/synthetic_traffic.py --base-url http://localhost:8000 --sessions 200

# Against staging
python scripts/synthetic_traffic.py --base-url https://care-rakho.onrender.com --sessions 200
```

⚠️ **The synthetic traffic script generates SIMULATED data only. It does not represent real user behaviour.**

### Live Feature Toggle Demo

```bash
# 1. See current flag states
curl http://localhost:8000/api/v1/flags

# 2. Get variant for a specific session
curl "http://localhost:8000/api/v1/flags/experiment/onboarding-variant?session_id=demo-123"

# 3. Toggle daily_connect_panel_enabled OFF in Flagsmith dashboard → instantly reflects:
curl "http://localhost:8000/api/v1/flags/daily_connect_panel_enabled"
```

---

## Care Continuity MVP (`feat/care-continuity-mvp`)

Post-visit continuity workflow for Indian clinics, older-adult patients over ordinary phones (Hindi/Hinglish), and patient-authorized family caregivers:

- **No-Login Sample Patient Walkthrough (`/`):** Opens directly with an isolated fictional sample flow (**Kanta Devi, 67** via `/api/v1/demo/*`), separate from Flagsmith and unable to read or modify real accounts: Hindi/Hinglish one-question-at-a-time phone call (`replay`, keypad `1/2/3/9`, strict `"Haan, abhi leni hai"` pending rule, read-back confirmation) → **Clinic Inbox** (`schedule callback` / `doctor reply`) → **Versioned Instructions** (`v1`, `v2`) & **Redacted Reception View**.
- **Clinic Portal Tab (`Clinic Portal`):** Authenticated multi-tenant workspace (`/api/v1/clinic/*`) with doctor dashboard search/queue, 30-second patient summary & longitudinal timeline, append-only versioned instructions, least-privilege `reception` redaction, and patient/caregiver follow-up questions.
- **Security, Refill Schema & Roadmap:** Full threat model, negative test coverage (`backend/tests/test_security_and_continuity.py`), Next Milestone refill tracking schema/helper (`app/modules/carerx/refill_plan.py`), and production blockers (e.g., replacing the local rate limiter with Redis) are documented in [docs/CARE_CONTINUITY_SECURITY_AND_ROADMAP.md](docs/CARE_CONTINUITY_SECURITY_AND_ROADMAP.md).

