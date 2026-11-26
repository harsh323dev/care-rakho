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
```
