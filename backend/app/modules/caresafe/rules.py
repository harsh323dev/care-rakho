"""Deterministic CareSafe clinical guardrail engine (zero LLM dependency)."""

from dataclasses import dataclass

from rapidfuzz import fuzz

from app.data.knowledge_base import (
    ALLERGY_CROSS_REACTIVITY,
    INTERACTION_RULES,
    MEDICINE_CATALOG,
    RED_FLAG_KEYWORDS,
    MedicineCatalogEntry,
)


@dataclass(frozen=True)
class SafetyFinding:
    """Deterministic safety alert emitted by CareSafe rules."""

    alert_type: str  # allergy | duplicate_salt | interaction | red_flag_symptom
    severity: str  # info | warning | urgent
    title: str
    message_en: str
    message_hi: str
    source_citation: str


@dataclass(frozen=True)
class RegimenSafetyInput:
    """Minimal normalized representation of a medication regimen for safety checks."""

    brand_name: str
    salts: tuple[str, ...]
    is_active_or_selected: bool = True


def normalize_medicine(raw_name: str) -> MedicineCatalogEntry | None:
    """Match a raw medicine name against the curated Indian catalog using fuzzy matching."""
    cleaned = raw_name.strip().lower()
    if not cleaned:
        return None

    best_entry: MedicineCatalogEntry | None = None
    best_score = 0.0

    for entry in MEDICINE_CATALOG:
        candidates = (entry.canonical_brand.lower(), *entry.aliases, *entry.salts)
        for alias in candidates:
            if alias in cleaned or cleaned in alias:
                score = 95.0
            else:
                score = fuzz.token_set_ratio(cleaned, alias)
            if score > best_score:
                best_score = score
                best_entry = entry

    return best_entry if best_score >= 75.0 else None


def normalize_allergy_substance(raw_substance: str) -> str:
    """Normalize a patient-reported allergy name to its canonical lowercase salt key."""
    cleaned = raw_substance.strip().lower()
    if not cleaned:
        return ""
    hit = normalize_medicine(cleaned)
    if hit and hit.salts:
        return hit.salts[0]
    return cleaned


def _expand_allergy_salts(allergy_salt: str) -> set[str]:
    """Expand an allergy class (e.g., penicillin) into cross-reactive active salts."""
    normalized = allergy_salt.strip().lower()
    expanded = {normalized}
    for group_key, members in ALLERGY_CROSS_REACTIVITY.items():
        if normalized == group_key or normalized in members:
            expanded.update(members)
    return expanded


def evaluate_prescription_safety(
    candidate_regimens: list[RegimenSafetyInput],
    existing_active_regimens: list[RegimenSafetyInput],
    patient_allergy_salts: list[str],
) -> list[SafetyFinding]:
    """Check candidate medicines against patient allergies, duplicate salts, and interactions."""
    findings: list[SafetyFinding] = []
    seen_keys: set[tuple[str, str]] = set()

    selected = [r for r in candidate_regimens if r.is_active_or_selected]
    combined = [*existing_active_regimens, *selected]

    # 1. Allergy cross-check (highest urgency)
    blocked_salts: dict[str, str] = {}
    for allergy in patient_allergy_salts:
        for salt in _expand_allergy_salts(allergy):
            blocked_salts[salt] = allergy

    for reg in selected:
        for salt in reg.salts:
            s_lower = salt.strip().lower()
            if s_lower in blocked_salts:
                key = ("allergy", f"{reg.brand_name}:{s_lower}")
                if key not in seen_keys:
                    seen_keys.add(key)
                    allergy_name = blocked_salts[s_lower]
                    findings.append(
                        SafetyFinding(
                            alert_type="allergy",
                            severity="urgent",
                            title=f"Allergy Risk: {reg.brand_name} ({s_lower.title()})",
                            message_en=(
                                f"{reg.brand_name} contains {s_lower.title()}, which conflicts with "
                                f"recorded allergy '{allergy_name}'. Do NOT take until your doctor confirms."
                            ),
                            message_hi=(
                                f"{reg.brand_name} mein {s_lower.title()} hai jo aapki '{allergy_name}' "
                                "allergy se takra sakta hai. Doctor se poochhe bina na lein."
                            ),
                            source_citation="CareSafe Allergy Cross-Reactivity Rules",
                        )
                    )

    # 2. Duplicate active salt check across active + newly selected regimens
    salt_to_brands: dict[str, list[str]] = {}
    for reg in combined:
        for salt in reg.salts:
            s_lower = salt.strip().lower()
            salt_to_brands.setdefault(s_lower, []).append(reg.brand_name)

    for salt, brands in salt_to_brands.items():
        if len(brands) > 1:
            unique_brands = sorted(set(brands))
            brand_list = ", ".join(unique_brands) if len(unique_brands) > 1 else f"{brands[0]} (twice)"
            key = ("duplicate_salt", salt)
            if key not in seen_keys:
                seen_keys.add(key)
                findings.append(
                    SafetyFinding(
                        alert_type="duplicate_salt",
                        severity="warning",
                        title=f"Duplicate Ingredient: {salt.title()}",
                        message_en=(
                            f"Multiple medicines contain {salt.title()} ({brand_list}). "
                            "Taking overlapping brands can cause accidental excess dose. Verify with your pharmacist."
                        ),
                        message_hi=(
                            f"Ek se zyada dawaiyon ({brand_list}) mein {salt.title()} hai. "
                            "Zyada dose se bachne ke liye doctor ya pharmacist se verify karein."
                        ),
                        source_citation="CareSafe Duplicate Salt Detection",
                    )
                )

    # 3. Curated drug-drug interaction rules
    active_salts = sorted(salt_to_brands.keys())
    for i, s1 in enumerate(active_salts):
        for s2 in active_salts[i + 1 :]:
            pair = (s1, s2)
            rule = INTERACTION_RULES.get(pair)
            if rule:
                key = ("interaction", f"{s1}+{s2}")
                if key not in seen_keys:
                    seen_keys.add(key)
                    findings.append(
                        SafetyFinding(
                            alert_type="interaction",
                            severity=rule["severity"],
                            title=rule["title"],
                            message_en=rule["message_en"],
                            message_hi=rule["message_hi"],
                            source_citation=rule["citation"],
                        )
                    )

    return findings


def evaluate_symptom_red_flags(text: str) -> tuple[bool, list[str], SafetyFinding | None]:
    """Deterministically detect red-flag symptoms in Hindi, Hinglish, or English."""
    lowered = text.strip().lower()
    if not lowered:
        return False, [], None

    matched: list[str] = []
    for keyword, reason in RED_FLAG_KEYWORDS:
        if keyword in lowered and reason not in matched:
            matched.append(reason)

    if not matched:
        return False, [], None

    reason_summary = "; ".join(matched)
    finding = SafetyFinding(
        alert_type="red_flag_symptom",
        severity="urgent",
        title="Urgent Symptom Guidance — Seek Medical Help",
        message_en=(
            f"Reported: {reason_summary}. Sit or lie down safely. Do NOT change or stop prescribed "
            "medicines on your own. Call emergency services (112 / 108) or your doctor immediately."
        ),
        message_hi=(
            f"Report kiya gaya: {reason_summary}. Aaram se baith ya let jaayein. Khud se dawai "
            "band ya change na karein. Turant 112 / 108 ya apne doctor ko call karein."
        ),
        source_citation="CareSafe Emergency Red-Flag Protocol",
    )
    return True, matched, finding
