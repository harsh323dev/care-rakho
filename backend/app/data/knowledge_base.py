"""Curated open/synthetic clinical reference knowledge base for CareSafe & CareRx.

NOTE: Drug interaction pairs and Jan Aushadhi MRP figures are synthetic/educational
reference entries for prototype decision support and require pharmacist/clinician verification.
"""

from dataclasses import dataclass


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
        jan_aushadhi_note="Jan Aushadhi Paracetamol 650mg ref ~₹10–14 / 10 tabs (verify with pharmacist)",
    ),
    MedicineCatalogEntry(
        canonical_brand="Crocin 650",
        aliases=("crocin", "crocin 650", "crocin advance"),
        salts=("paracetamol",),
        purpose_en="Reduces fever and relieves pain.",
        purpose_hi="Bukhar aur dard kam karne ke liye.",
        jan_aushadhi_note="Jan Aushadhi Paracetamol 650mg ref ~₹10–14 / 10 tabs (verify with pharmacist)",
    ),
    MedicineCatalogEntry(
        canonical_brand="Calpol 500",
        aliases=("calpol", "calpol 500", "calpol 650"),
        salts=("paracetamol",),
        purpose_en="Reduces fever and body ache.",
        purpose_hi="Bukhar aur badan dard kam karne ke liye.",
        jan_aushadhi_note="Jan Aushadhi Paracetamol 500mg ref ~₹7–10 / 10 tabs (verify with pharmacist)",
    ),
    MedicineCatalogEntry(
        canonical_brand="Combiflam",
        aliases=("combiflam", "ibuprofen paracetamol"),
        salts=("ibuprofen", "paracetamol"),
        purpose_en="Pain and inflammation relief (contains both Ibuprofen and Paracetamol).",
        purpose_hi="Dard aur sujan ke liye (isme Ibuprofen aur Paracetamol dono hain).",
        jan_aushadhi_note="Jan Aushadhi Ibuprofen+Paracetamol ref ~₹12–16 / 10 tabs (verify with pharmacist)",
    ),
    MedicineCatalogEntry(
        canonical_brand="Amlong 5",
        aliases=("amlong", "amlong 5", "amlodipine", "amlodipine 5mg"),
        salts=("amlodipine",),
        purpose_en="Controls high blood pressure (BP) and reduces strain on the heart.",
        purpose_hi="Blood pressure (BP) control rakhne ke liye.",
        jan_aushadhi_note="Jan Aushadhi Amlodipine 5mg ref ~₹4–7 / 10 tabs (verify with pharmacist)",
    ),
    MedicineCatalogEntry(
        canonical_brand="Telma 40",
        aliases=("telma", "telma 40", "telmisartan", "telmisartan 40mg"),
        salts=("telmisartan",),
        purpose_en="Helps lower high blood pressure and protect kidneys/heart.",
        purpose_hi="BP control aur dil/kidney ki suraksha ke liye.",
        jan_aushadhi_note="Jan Aushadhi Telmisartan 40mg ref ~₹12–18 / 10 tabs (verify with pharmacist)",
    ),
    MedicineCatalogEntry(
        canonical_brand="Glycomet 500",
        aliases=("glycomet", "glycomet 500", "metformin", "metformin 500mg"),
        salts=("metformin",),
        purpose_en="Helps control blood sugar in Type 2 diabetes.",
        purpose_hi="Sugar (diabetes) control mein rakhne ke liye.",
        jan_aushadhi_note="Jan Aushadhi Metformin 500mg ref ~₹7–12 / 10 tabs (verify with pharmacist)",
    ),
    MedicineCatalogEntry(
        canonical_brand="Atorva 10",
        aliases=("atorva", "atorva 10", "atorvastatin", "atorvastatin 10mg"),
        salts=("atorvastatin",),
        purpose_en="Lowers cholesterol to protect heart and blood vessels.",
        purpose_hi="Cholesterol kam rakhne aur heart ki suraksha ke liye.",
        jan_aushadhi_note="Jan Aushadhi Atorvastatin 10mg ref ~₹8–12 / 10 tabs (verify with pharmacist)",
    ),
    MedicineCatalogEntry(
        canonical_brand="Thyronorm 50",
        aliases=("thyronorm", "thyronorm 50", "levothyroxine", "thyroxine"),
        salts=("levothyroxine",),
        purpose_en="Replaces thyroid hormone; usually taken empty stomach in the morning.",
        purpose_hi="Thyroid balance ke liye; aksar subah khali pet li jaati hai.",
        jan_aushadhi_note="Jan Aushadhi Levothyroxine 50mcg ref ~₹12–18 / 100 tabs (verify with pharmacist)",
    ),
    MedicineCatalogEntry(
        canonical_brand="Augmentin 625",
        aliases=("augmentin", "augmentin 625", "amoxyclav", "amoxicillin clavulanate"),
        salts=("amoxicillin", "clavulanic acid"),
        purpose_en="Antibiotic for bacterial infections (finish prescribed fixed course).",
        purpose_hi="Bacterial infection ke liye antibiotic (poora prescribed course karein).",
        jan_aushadhi_note="Jan Aushadhi Amoxycillin+Clavulanic 625mg ref ~₹45–65 / 6 tabs (verify with pharmacist)",
    ),
    MedicineCatalogEntry(
        canonical_brand="Pan-D",
        aliases=("pan-d", "pan d", "pantoprazole domperidone"),
        salts=("pantoprazole", "domperidone"),
        purpose_en="Reduces acidity, gas, and nausea before meals.",
        purpose_hi="Acidity, gas aur ulti-jaisa lagna kam karne ke liye.",
        jan_aushadhi_note="Jan Aushadhi Pantoprazole+Domperidone ref ~₹15–22 / 10 caps (verify with pharmacist)",
    ),
    MedicineCatalogEntry(
        canonical_brand="Ecosprin 75",
        aliases=("ecosprin", "ecosprin 75", "aspirin", "aspirin 75"),
        salts=("aspirin",),
        purpose_en="Blood thinner used to reduce risk of heart attack or clot.",
        purpose_hi="Khoon patla rakhne aur heart block risk kam karne ke liye.",
        jan_aushadhi_note="Jan Aushadhi Aspirin 75mg ref ~₹3–5 / 14 tabs (verify with pharmacist)",
    ),
)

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
