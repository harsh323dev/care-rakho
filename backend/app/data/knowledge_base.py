"""Curated clinical reference knowledge base & official PMBI Jan Aushadhi catalog.

Jan Aushadhi drug codes, unit sizes, and MRPs are loaded from the official PMBI
(`janaushadhi.gov.in`) Product & MRP dataset (`pmbi_products.json`, 2,453 items).
Drug interaction pairs remain educational decision-support notices requiring clinician review.
"""

import json
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path


@dataclass(frozen=True)
class MedicineCatalogEntry:
    """Normalized reference entry mapping Indian brand names to active salts."""

    canonical_brand: str
    aliases: tuple[str, ...]
    salts: tuple[str, ...]
    purpose_en: str
    purpose_hi: str
    jan_aushadhi_note: str


MEDICINE_CATALOG: tuple[MedicineCatalogEntry, ...] = (
    MedicineCatalogEntry(
        canonical_brand="Dolo 650",
        aliases=("dolo", "dolo 650", "dolo-650", "paracetamol", "pcm 650"),
        salts=("paracetamol",),
        purpose_en="Reduces fever and relieves mild-to-moderate pain.",
        purpose_hi="Bukhar kam karne aur halka dard theek karne ke liye.",
        jan_aushadhi_note="PMBI Code #511: Paracetamol Tablets IP 650 mg — ₹15.47 / 15's (Official PMBI MRP)",
    ),
    MedicineCatalogEntry(
        canonical_brand="Crocin 650",
        aliases=("crocin", "crocin 650", "crocin advance"),
        salts=("paracetamol",),
        purpose_en="Reduces fever and relieves pain.",
        purpose_hi="Bukhar aur dard kam karne ke liye.",
        jan_aushadhi_note="PMBI Code #511: Paracetamol Tablets IP 650 mg — ₹15.47 / 15's (Official PMBI MRP)",
    ),
    MedicineCatalogEntry(
        canonical_brand="Calpol 500",
        aliases=("calpol", "calpol 500", "calpol 650"),
        salts=("paracetamol",),
        purpose_en="Reduces fever and body ache.",
        purpose_hi="Bukhar aur badan dard kam karne ke liye.",
        jan_aushadhi_note="PMBI Code #23: Paracetamol Tablets IP 500 mg — ₹6.56 / 10's (Official PMBI MRP)",
    ),
    MedicineCatalogEntry(
        canonical_brand="Combiflam",
        aliases=("combiflam", "ibuprofen paracetamol"),
        salts=("ibuprofen", "paracetamol"),
        purpose_en="Pain and inflammation relief (contains both Ibuprofen and Paracetamol).",
        purpose_hi="Dard aur sujan ke liye (isme Ibuprofen aur Paracetamol dono hain).",
        jan_aushadhi_note="PMBI Code #14: Ibuprofen 400mg + Paracetamol 325mg Tablets IP — ₹8.25 / 10's (Official PMBI MRP)",
    ),
    MedicineCatalogEntry(
        canonical_brand="Amlong 5",
        aliases=("amlong", "amlong 5", "amlodipine", "amlodipine 5mg"),
        salts=("amlodipine",),
        purpose_en="Controls high blood pressure (BP) and reduces strain on the heart.",
        purpose_hi="Blood pressure (BP) control rakhne ke liye.",
        jan_aushadhi_note="PMBI Code #264: Amlodipine Tablets IP 5mg — ₹5.68 / 10's (Official PMBI MRP)",
    ),
    MedicineCatalogEntry(
        canonical_brand="Telma 40",
        aliases=("telma", "telma 40", "telmisartan", "telmisartan 40mg"),
        salts=("telmisartan",),
        purpose_en="Helps lower high blood pressure and protect kidneys/heart.",
        purpose_hi="BP control aur dil/kidney ki suraksha ke liye.",
        jan_aushadhi_note="PMBI Code #300: Telmisartan Tablets IP 40mg — ₹12.38 / 10's (Official PMBI MRP)",
    ),
    MedicineCatalogEntry(
        canonical_brand="Glycomet 500",
        aliases=("glycomet", "glycomet 500", "metformin", "metformin 500mg"),
        salts=("metformin",),
        purpose_en="Helps control blood sugar in Type 2 diabetes.",
        purpose_hi="Sugar (diabetes) control mein rakhne ke liye.",
        jan_aushadhi_note="PMBI Code #145: Metformin Hydrochloride Tablets IP 500mg — ₹6.81 / 10's (Official PMBI MRP)",
    ),
    MedicineCatalogEntry(
        canonical_brand="Atorva 10",
        aliases=("atorva", "atorva 10", "atorvastatin", "atorvastatin 10mg"),
        salts=("atorvastatin",),
        purpose_en="Lowers cholesterol to protect heart and blood vessels.",
        purpose_hi="Cholesterol kam rakhne aur heart ki suraksha ke liye.",
        jan_aushadhi_note="PMBI Code #266: Atorvastatin Tablets IP 10mg — ₹9.08 / 10's (Official PMBI MRP)",
    ),
    MedicineCatalogEntry(
        canonical_brand="Thyronorm 50",
        aliases=("thyronorm", "thyronorm 50", "levothyroxine", "thyroxine"),
        salts=("levothyroxine",),
        purpose_en="Replaces thyroid hormone; usually taken empty stomach in the morning.",
        purpose_hi="Thyroid balance ke liye; aksar subah khali pet li jaati hai.",
        jan_aushadhi_note="PMBI Code #1221: Thyroxine Sodium Tablets IP 50mcg — ₹55.65 / 100's Bottle (Official PMBI MRP)",
    ),
    MedicineCatalogEntry(
        canonical_brand="Augmentin 625",
        aliases=("augmentin", "augmentin 625", "amoxyclav", "amoxicillin clavulanate"),
        salts=("amoxicillin", "clavulanic acid"),
        purpose_en="Antibiotic for bacterial infections (finish prescribed fixed course).",
        purpose_hi="Bacterial infection ke liye antibiotic (poora prescribed course karein).",
        jan_aushadhi_note="PMBI Code #39: Amoxycillin 500mg + Potassium Clavulanate 125mg Tablets IP — ₹57.85 / 6's (Official PMBI MRP)",
    ),
    MedicineCatalogEntry(
        canonical_brand="Pan-D",
        aliases=("pan-d", "pan d", "pantoprazole domperidone"),
        salts=("pantoprazole", "domperidone"),
        purpose_en="Reduces acidity, gas, and nausea before meals.",
        purpose_hi="Acidity, gas aur ulti-jaisa lagna kam karne ke liye.",
        jan_aushadhi_note="PMBI Code #465: Pantoprazole 40mg + Domperidone 30mg Capsules IP — ₹22.69 / 10's (Official PMBI MRP)",
    ),
    MedicineCatalogEntry(
        canonical_brand="Ecosprin 75",
        aliases=("ecosprin", "ecosprin 75", "aspirin", "aspirin 75"),
        salts=("aspirin",),
        purpose_en="Blood thinner used to reduce risk of heart attack or clot.",
        purpose_hi="Khoon patla rakhne aur heart block risk kam karne ke liye.",
        jan_aushadhi_note="PMBI Code #790: Aspirin Enteric Coated Tablets IP 75mg — ₹2.81 / 14's (Official PMBI MRP)",
    ),
)

_PMBI_JSON_PATH = Path(__file__).resolve().parent / "pmbi_products.json"


@lru_cache(maxsize=1)
def load_pmbi_catalog() -> tuple[dict[str, object], ...]:
    """Load the official PMBI Jan Aushadhi Product & MRP dataset cached in memory."""
    if not _PMBI_JSON_PATH.exists():
        return ()
    try:
        raw = json.loads(_PMBI_JSON_PATH.read_text(encoding="utf-8"))
        if isinstance(raw, list):
            return tuple(x for x in raw if isinstance(x, dict))
    except Exception:
        return ()
    return ()


def search_pmbi_catalog(query: str, limit: int = 8) -> list[dict[str, object]]:
    """Search official PMBI Jan Aushadhi items by drug code, generic name, or salt tokens."""
    clean_q = query.strip().lower()
    if not clean_q:
        return []

    catalog = load_pmbi_catalog()
    if not catalog:
        return []

    if clean_q.isdigit():
        exact = [row for row in catalog if str(row.get("code")) == clean_q]
        if exact:
            return exact[:limit]

    # Expand brand aliases (e.g. Dolo -> paracetamol) if recognized
    expanded_q = clean_q
    for entry in MEDICINE_CATALOG:
        if any(alias in clean_q for alias in entry.aliases):
            expanded_q = f"{expanded_q} {' '.join(entry.salts)}"
            break

    tokens = [t for t in re.findall(r"[a-z0-9]+", expanded_q) if len(t) >= 2]
    alpha_tokens = [t for t in tokens if not t.isdigit() and len(t) >= 3]
    if not tokens:
        return []

    scored: list[tuple[float, dict[str, object]]] = []
    wants_liquid_or_inj = any(
        w in clean_q for w in ("syrup", "suspension", "drops", "injection", "cream", "gel", "ointment")
    )

    for row in catalog:
        name_lower = str(row.get("name") or "").lower()
        code_str = str(row.get("code") or "")
        if code_str == clean_q:
            scored.append((200.0, row))
            continue

        matched_tokens = [t for t in tokens if t in name_lower]
        if not matched_tokens:
            continue
        if alpha_tokens and not any(t in name_lower for t in alpha_tokens):
            continue

        score = (len(matched_tokens) / len(tokens)) * 100.0
        if len(matched_tokens) == len(tokens):
            score += 25.0
        if not wants_liquid_or_inj and ("tablet" in name_lower or "capsule" in name_lower):
            score += 12.0
        if float(row.get("mrp") or 0) > 0:
            score += 3.0
        # Slight preference for simpler single/exact formulations (shorter names)
        score -= len(name_lower) * 0.05
        scored.append((score, row))

    scored.sort(key=lambda pair: (-pair[0], float(pair[1].get("mrp") or 999999)))
    return [row for _, row in scored[:limit]]


def format_pmbi_note(item: dict[str, object]) -> str:
    """Format an official PMBI product entry into a clear single-line reference note."""
    code = item.get("code")
    name = str(item.get("name") or "").strip()
    unit = str(item.get("unit") or "").strip()
    mrp = float(item.get("mrp") or 0)
    price_part = f"₹{mrp:.2f}" if mrp > 0 else "MRP updating"
    unit_part = f" / {unit}" if unit else ""
    return f"PMBI Code #{code}: {name} — {price_part}{unit_part} (Official PMBI MRP)"


def lookup_pmbi_jan_aushadhi_note(query: str) -> str:
    """Return formatted official PMBI Jan Aushadhi reference for any matching medicine name."""
    matches = search_pmbi_catalog(query, limit=1)
    if not matches:
        return ""
    return format_pmbi_note(matches[0])

# Cross-reactivity salt groups for deterministic allergy safety checks.
ALLERGY_CROSS_REACTIVITY: dict[str, tuple[str, ...]] = {
    "penicillin": ("penicillin", "amoxicillin", "ampicillin", "piperacillin"),
    "sulfa": ("sulfamethoxazole", "sulfasalazine"),
    "nsaid": ("ibuprofen", "diclofenac", "naproxen", "aspirin"),
}

# Curated interaction warnings (pair of normalized salts -> severity + guidance + source).
INTERACTION_RULES: dict[tuple[str, str], dict[str, str]] = {
    ("aspirin", "ibuprofen"): {
        "severity": "warning",
        "title": "Aspirin + Ibuprofen Interaction",
        "message_en": (
            "Taking Ibuprofen with low-dose Aspirin can increase stomach bleeding risk "
            "and may reduce Aspirin's heart-protective effect. Confirm timing with your doctor."
        ),
        "message_hi": (
            "Aspirin aur Ibuprofen saath lene se pet mein jalan/bleeding ka risk badh sakta hai. "
            "Doctor ya pharmacist se confirm karein."
        ),
        "citation": "openFDA Drug Label / DDInter Reference (Educational Dev Dataset)",
    },
    ("amlodipine", "telmisartan"): {
        "severity": "info",
        "title": "Dual Blood-Pressure Medicines Active",
        "message_en": (
            "Both Amlodipine and Telmisartan lower blood pressure. Watch for dizziness when "
            "standing up quickly and check BP as advised by your doctor."
        ),
        "message_hi": (
            "Amlodipine aur Telmisartan dono BP kam karti hain. Uthne par chakkar aaye toh "
            "doctor ko batayein."
        ),
        "citation": "openFDA Antihypertensive Monitoring Guidance",
    },
}

# Deterministic red-flag symptom keywords (Hindi Devanagari / Hinglish / English).
RED_FLAG_KEYWORDS: tuple[tuple[str, str], ...] = (
    ("chest pain", "Chest pain reported"),
    ("seene mein dard", "Chest pain reported"),
    ("chhati mein dard", "Chest pain reported"),
    ("सीने में दर्द", "Chest pain reported"),
    ("छाती में दर्द", "Chest pain reported"),
    ("breathing", "Breathing difficulty reported"),
    ("saans", "Breathing difficulty reported"),
    ("सांस", "Breathing difficulty reported"),
    ("साँस", "Breathing difficulty reported"),
    ("chakkar", "Dizziness after medication reported"),
    ("चक्कर", "Dizziness after medication reported"),
    ("dizz", "Dizziness reported"),
    ("faint", "Fainting / syncope risk reported"),
    ("behosh", "Unconsciousness / fainting risk reported"),
    ("बेहोश", "Unconsciousness / fainting risk reported"),
    ("overdose", "Suspected medication overdose"),
    ("ओवरडोज", "Suspected medication overdose"),
    ("zyada goli", "Possible extra dose / overdose reported"),
    ("double dose", "Possible double dose reported"),
    ("do baar le li", "Possible double dose reported"),
    ("दो बार", "Possible double dose reported"),
    ("galat dawai", "Wrong medicine taken"),
    ("गलत दवाई", "Wrong medicine taken"),
    ("wrong medicine", "Wrong medicine taken"),
    ("swelling", "Possible allergic swelling"),
    ("sujan", "Possible allergic swelling"),
    ("सूजन", "Possible allergic swelling"),
    ("rash", "Possible allergic skin reaction"),
    ("bleeding", "Bleeding reported"),
    ("khoon", "Bleeding reported"),
    ("खून", "Bleeding reported"),
)
