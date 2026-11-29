# 🚩 CareRakho × Flagsmith — Hackathon Demo Script
## WeMakeDevs Toggle Wars — November 2026

---

## Pre-Demo Setup Checklist

- [ ] Flagsmith dashboard open at https://app.flagsmith.com (dev environment)
- [ ] `voice_first_onboarding` multivariate flag configured (control 50% / treatment 50%)
- [ ] All 5 flags created and enabled in dashboard
- [ ] Local server running: `docker compose up --build`
- [ ] Terminal open in `care-rakho/` directory
- [ ] Browser devtools open (Network tab + Console)

---

## Demo Script (~8 minutes)

### Part 1 — Feature Flags Overview (2 min)

**Say:** "CareRakho integrates Flagsmith as its feature flag backbone. We have 5 flags controlling non-critical UI features, plus one multivariate experiment."

```bash
# Show all flag states from the API
curl -s http://localhost:8000/api/v1/flags | python -m json.tool
```

**Expected output:** JSON with 5 flags (`daily_connect_panel_enabled`, `voice_first_onboarding`, etc.) all showing `enabled: true` and their values. `sdk.sdk_available` will be `true` if `FLAGSMITH_SERVER_KEY` is set, `false` in zero-key mode (but safe defaults still serve the app correctly).

**Say:** "Notice the `sdk_available` field — if Flagsmith is unreachable or the key isn't set, the app automatically falls back to safe defaults. Zero downtime, zero failed requests."

---

### Part 2 — Live Flag Toggle (2 min)

**Say:** "Watch what happens when I toggle the Daily Connect panel off in the Flagsmith dashboard."

1. Open `https://app.flagsmith.com` → `CareRakho` project → `development` environment.
2. Click `daily_connect_panel_enabled` → **toggle OFF** → Save.
3. Run immediately:

```bash
curl -s "http://localhost:8000/api/v1/flags/daily_connect_panel_enabled" | python -m json.tool
```

**Expected:** `{"enabled": false, "value": false, ...}` — instant, no redeploy.

4. Toggle it back **ON** in the dashboard.
5. Re-run the curl — shows `enabled: true` again.

**Say:** "No code change. No deployment. Toggle in the dashboard, see it reflected in the API within seconds."

---

### Part 3 — A/B Experiment (3 min)

**Say:** "Our experiment tests whether voice-first onboarding increases completion rates for elderly users."

**Hypothesis:** Voice-first onboarding (🎙️ badge, adapted copy, voice prompts first) → higher care profile creation rate than classic tab-based onboarding.

**Conversion metric:** `onboarding_completed` — user authenticates and creates their first care profile.

```bash
# Session A gets control
curl -s "http://localhost:8000/api/v1/flags/experiment/onboarding-variant?session_id=demo-session-A" | python -m json.tool
# → {"flag": "voice_first_onboarding", "variant": "control", ...}

# Session B gets treatment (try different IDs until you get "treatment")
curl -s "http://localhost:8000/api/v1/flags/experiment/onboarding-variant?session_id=demo-session-B" | python -m json.tool
# → {"flag": "voice_first_onboarding", "variant": "treatment", ...}
```

**Show in browser:** Open http://localhost:3000 → Click "Get Started" or "Sign In". A/B badge "🎙️ Voice-First Mode" appears for treatment variant users.

**Record exposure + conversion:**
```bash
# Record that session-B was shown the treatment
curl -s -X POST http://localhost:8000/api/v1/flags/experiment/exposure \
  -H "Content-Type: application/json" \
  -d '{"flag_name": "voice_first_onboarding", "variant": "treatment", "session_id": "demo-session-B"}' \
  -o /dev/null -w "HTTP %{http_code}\n"
# → HTTP 204

# After signup succeeds, record conversion
curl -s -X POST http://localhost:8000/api/v1/flags/experiment/conversion \
  -H "Content-Type: application/json" \
  -d '{"flag_name": "voice_first_onboarding", "metric": "onboarding_completed", "session_id": "demo-session-B"}' \
  -o /dev/null -w "HTTP %{http_code}\n"
# → HTTP 204
```

**Show Flagsmith dashboard:** Traits set on the anonymous identity: `experiment_voice_first_onboarding_variant = treatment` and `experiment_voice_first_onboarding_onboarding_completed = 1`.

---

### Part 4 — Synthetic Traffic & Results (1 min)

⚠️ **Explicitly state: "What I am about to run generates SIMULATED data only. It is not real user behaviour."**

```bash
# Run 200 synthetic sessions (reproducible with --seed 42)
python scripts/synthetic_traffic.py --base-url http://localhost:8000 --sessions 200
```

**Expected output:**
```
⚠️  SYNTHETIC EXPERIMENT REPORT — NOT REAL USER DATA
======================================================================
Experiment:     voice_first_onboarding A/B
Variant       Exposed  Converted     Rate
control          ~100        ~55     55.0%
treatment        ~100        ~72     72.0%
Relative lift:  +30.9% (treatment vs control) [SYNTHETIC]
⚠️  All numbers above are SIMULATED.
```

**Say:** "The script uses a fixed random seed so results are identical every run — fully reproducible. Each event is prefixed `[SYNTHETIC]` and the final report explicitly warns these are not real users."

---

### Part 5 — Privacy & Safety Guarantees (30 sec)

**Show `flagsmith_service.py`:**

```python
def _anonymous_identity(raw_id: str) -> str:
    """SHA-256 hash — raw_id is NEVER sent to Flagsmith."""
    return hashlib.sha256(raw_id.encode()).hexdigest()
```

**Say:**
- "Only SHA-256 hashes go to Flagsmith. No PII, no medical data, no phone numbers."
- "CareSafe duplicate checks, allergy alerts, and emergency escalations are **never** behind flags — they always run."
- "Authentication and consent are **never** behind flags."

---

### Key Takeaways

1. ✅ **Zero-downtime feature control** — toggle without redeploy
2. ✅ **Meaningful A/B experiment** — voice-first vs classic onboarding for elderly users
3. ✅ **Full privacy** — only SHA-256 hashes sent to Flagsmith
4. ✅ **Safe defaults** — app works identically if Flagsmith is down or key not set
5. ✅ **54 automated tests pass** (27 original + 27 Flagsmith integration tests)
6. ✅ **Explicitly labelled synthetic data** — no fake results presented as real

---

## Repository Structure

```
care-rakho/
├── backend/
│   ├── app/
│   │   ├── core/
│   │   │   └── flagsmith_service.py    # ← Centralised flag service
│   │   └── modules/
│   │       └── flags/
│   │           ├── __init__.py
│   │           └── router.py           # ← /api/v1/flags endpoints
│   └── tests/
│       └── test_flagsmith_integration.py  # ← 27 test cases
├── frontend/
│   └── src/
│       └── lib/
│           └── useFlagsmith.ts         # ← React hook + exposure/conversion tracking
├── scripts/
│   └── synthetic_traffic.py           # ← Reproducible synthetic data generator
└── .env.example                        # ← FLAGSMITH_SERVER_KEY documented
```
