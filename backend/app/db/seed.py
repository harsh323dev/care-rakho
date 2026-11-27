"""Idempotent synthetic demo data seeder for the Sharma Family."""

from datetime import UTC, date, datetime, timedelta

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import (
    AuditLog,
    CareCircle,
    CareCircleMembership,
    CareProfile,
    ChannelEvent,
    ChannelLink,
    ChannelLoginCode,
    Document,
    DoseEvent,
    MedicationRegimen,
    PasswordResetToken,
    PatientAllergy,
    Prescription,
    SafetyAlert,
    SymptomLog,
    User,
    UserCredential,
)


async def seed_demo_data(session: AsyncSession) -> None:
    """Seed synthetic multi-patient Family Circle demo data if the database is empty."""
    existing = await session.scalar(select(User.id).limit(1))
    if existing is not None:
        return

    now = datetime.now(UTC)
    today = date.today()

    # 1. Users (each user is a person who can both have their own meds and care for family)
    ramesh_user = User(
        slug="ramesh",
        display_name="Ramesh Sharma",
        preferred_language="hinglish",
        phone_masked="+91-98XXXXXX11",
    )
    sunita_user = User(
        slug="sunita",
        display_name="Sunita Sharma",
        preferred_language="hi",
        phone_masked="+91-98XXXXXX12",
    )
    priya_user = User(
        slug="priya",
        display_name="Priya Sharma",
        preferred_language="en",
        phone_masked="+91-98XXXXXX13",
    )
    session.add_all([ramesh_user, sunita_user, priya_user])
    await session.flush()

    # 2. Personal CareProfiles (every user owns their own health profile)
    ramesh_profile = CareProfile(
        slug="ramesh",
        owner_user_id=ramesh_user.id,
        display_name="Ramesh Sharma",
        age=68,
        relationship_label="Dad (Father)",
        conditions_json=["Hypertension (BP)", "Type 2 Diabetes"],
        emergency_contact="112 / Dr. Verma Clinic (+91-98110-12345)",
    )
    sunita_profile = CareProfile(
        slug="sunita",
        owner_user_id=sunita_user.id,
        display_name="Sunita Sharma",
        age=64,
        relationship_label="Mom (Mother)",
        conditions_json=["Hypertension (BP)"],
        emergency_contact="112 / Priya (+91-98XXXXXX13)",
    )
    priya_profile = CareProfile(
        slug="priya",
        owner_user_id=priya_user.id,
        display_name="Priya Sharma",
        age=34,
        relationship_label="You (Caregiver & Patient)",
        conditions_json=["Hypothyroidism"],
        emergency_contact="112",
    )
    session.add_all([ramesh_profile, sunita_profile, priya_profile])
    await session.flush()

    # 3. Family CareCircle + Granular Revocable Memberships
    circle = CareCircle(name="Sharma Family")
    session.add(circle)
    await session.flush()

    session.add_all(
        [
            CareCircleMembership(
                circle_id=circle.id,
                care_profile_id=ramesh_profile.id,
                caregiver_user_id=priya_user.id,
                relationship_label="Daughter",
                can_view_adherence=True,
                can_receive_alerts=True,
                can_verify_rx=True,
                can_view_documents=True,
                status="active",
            ),
            CareCircleMembership(
                circle_id=circle.id,
                care_profile_id=sunita_profile.id,
                caregiver_user_id=priya_user.id,
                relationship_label="Daughter",
                can_view_adherence=True,
                can_receive_alerts=True,
                can_verify_rx=True,
                can_view_documents=False,
                status="active",
            ),
        ]
    )

    # 4. Ramesh's Allergies
    session.add(
        PatientAllergy(
            care_profile_id=ramesh_profile.id,
            substance_name="Penicillin",
            normalized_salt="penicillin",
            severity="high",
            provenance="clinical_verified",
        )
    )

    # 5. Ramesh's Verified Active Prescription (#RX-101)
    rx_ramesh_verified = Prescription(
        care_profile_id=ramesh_profile.id,
        reference_code="RX-101",
        doctor_name="Dr. A. K. Verma (MD Medicine)",
        clinic_name="Verma Heart & Sugar Clinic, Indiranagar",
        clinic_phone="+91-98110-12345",
        prescribed_date=today - timedelta(days=12),
        verification_status="verified",
        verified_by_user_id=priya_user.id,
        verified_at=now - timedelta(days=12),
        extraction_source="synthetic_verified",
        notes="Regular BP & Sugar follow-up prescription (Synthetic Demo).",
    )
    session.add(rx_ramesh_verified)
    await session.flush()

    amlong = MedicationRegimen(
        prescription_id=rx_ramesh_verified.id,
        care_profile_id=ramesh_profile.id,
        brand_name="Amlong 5",
        normalized_salts_json=["amlodipine"],
        strength="5 mg",
        purpose_en="Controls high blood pressure (BP) and reduces strain on the heart.",
        purpose_hi="Blood pressure (BP) control rakhne ke liye.",
        course_type="ongoing",
        schedule_slots_json=["morning"],
        timing_instruction="After breakfast",
        duration_days=30,
        calculated_total_units=30,
        remaining_units=18,
        confidence_status="high",
        uncertain_fields_json=[],
        jan_aushadhi_note="PMBI Code #264: Amlodipine Tablets IP 5mg — ₹5.68 / 10's (Official PMBI MRP)",
        is_active=True,
    )
    metformin = MedicationRegimen(
        prescription_id=rx_ramesh_verified.id,
        care_profile_id=ramesh_profile.id,
        brand_name="Glycomet 500",
        normalized_salts_json=["metformin"],
        strength="500 mg",
        purpose_en="Helps control blood sugar in Type 2 diabetes.",
        purpose_hi="Sugar (diabetes) control mein rakhne ke liye.",
        course_type="ongoing",
        schedule_slots_json=["morning", "night"],
        timing_instruction="After food",
        duration_days=30,
        calculated_total_units=60,
        remaining_units=36,
        confidence_status="high",
        uncertain_fields_json=[],
        jan_aushadhi_note="PMBI Code #145: Metformin Hydrochloride Tablets IP 500mg — ₹6.81 / 10's (Official PMBI MRP)",
        is_active=True,
    )
    atorva = MedicationRegimen(
        prescription_id=rx_ramesh_verified.id,
        care_profile_id=ramesh_profile.id,
        brand_name="Atorva 10",
        normalized_salts_json=["atorvastatin"],
        strength="10 mg",
        purpose_en="Lowers cholesterol to protect heart and blood vessels.",
        purpose_hi="Cholesterol kam rakhne aur heart ki suraksha ke liye.",
        course_type="ongoing",
        schedule_slots_json=["night"],
        timing_instruction="After dinner",
        duration_days=30,
        calculated_total_units=30,
        remaining_units=18,
        confidence_status="high",
        uncertain_fields_json=[],
        jan_aushadhi_note="PMBI Code #266: Atorvastatin Tablets IP 10mg — ₹9.08 / 10's (Official PMBI MRP)",
        is_active=True,
    )
    session.add_all([amlong, metformin, atorva])
    await session.flush()

    # Today's DoseEvents for Ramesh
    session.add_all(
        [
            DoseEvent(
                regimen_id=amlong.id,
                care_profile_id=ramesh_profile.id,
                scheduled_date=today,
                slot_label="morning",
                scheduled_time_label="08:00 AM",
                status="unconfirmed_intake",
                confirmation_source="system_schedule",
            ),
            DoseEvent(
                regimen_id=metformin.id,
                care_profile_id=ramesh_profile.id,
                scheduled_date=today,
                slot_label="morning",
                scheduled_time_label="08:00 AM",
                status="unconfirmed_intake",
                confirmation_source="system_schedule",
            ),
            DoseEvent(
                regimen_id=metformin.id,
                care_profile_id=ramesh_profile.id,
                scheduled_date=today,
                slot_label="night",
                scheduled_time_label="09:00 PM",
                status="scheduled",
                confirmation_source="system_schedule",
            ),
            DoseEvent(
                regimen_id=atorva.id,
                care_profile_id=ramesh_profile.id,
                scheduled_date=today,
                slot_label="night",
                scheduled_time_label="09:00 PM",
                status="scheduled",
                confirmation_source="system_schedule",
            ),
        ]
    )

    # 6. Pending Verification Sample Prescription for Ramesh (#RX-102)
    # Demonstrates Uncertain Extraction + Duplicate Paracetamol Detection!
    rx_ramesh_pending = Prescription(
        care_profile_id=ramesh_profile.id,
        reference_code="RX-102",
        doctor_name="Dr. Meera Nair (OPD)",
        clinic_name="City Care Polyclinic",
        clinic_phone="+91-98220-54321",
        prescribed_date=today,
        verification_status="pending_verification",
        extraction_source="synthetic_sample_ocr",
        notes="Pending verification: check duplicate Paracetamol (Dolo + Crocin) and uncertain duration.",
    )
    session.add(rx_ramesh_pending)
    await session.flush()

    session.add_all(
        [
            MedicationRegimen(
                prescription_id=rx_ramesh_pending.id,
                care_profile_id=ramesh_profile.id,
                brand_name="Dolo 650",
                normalized_salts_json=["paracetamol"],
                strength="650 mg",
                purpose_en="Reduces fever and relieves mild-to-moderate pain.",
                purpose_hi="Bukhar kam karne aur halka dard theek karne ke liye.",
                course_type="fixed_duration",
                schedule_slots_json=["morning", "night"],
                timing_instruction="After food",
                duration_days=5,
                calculated_total_units=10,
                remaining_units=10,
                confidence_status="high",
                uncertain_fields_json=[],
                jan_aushadhi_note="PMBI Code #511: Paracetamol Tablets IP 650 mg — ₹15.47 / 15's (Official PMBI MRP)",
                is_active=False,
            ),
            MedicationRegimen(
                prescription_id=rx_ramesh_pending.id,
                care_profile_id=ramesh_profile.id,
                brand_name="Crocin 650",
                normalized_salts_json=["paracetamol"],
                strength="650 mg",
                purpose_en="Reduces fever and relieves pain.",
                purpose_hi="Bukhar aur dard kam karne ke liye.",
                course_type="fixed_duration",
                schedule_slots_json=["afternoon"],
                timing_instruction="After food",
                duration_days=None,
                calculated_total_units=None,
                remaining_units=None,
                confidence_status="uncertain",
                uncertain_fields_json=["duration_days", "duplicate_paracetamol_check"],
                jan_aushadhi_note="PMBI Code #511: Paracetamol Tablets IP 650 mg — ₹15.47 / 15's (Official PMBI MRP)",
                is_active=False,
            ),
            MedicationRegimen(
                prescription_id=rx_ramesh_pending.id,
                care_profile_id=ramesh_profile.id,
                brand_name="Pan-D",
                normalized_salts_json=["pantoprazole", "domperidone"],
                strength="40 mg / 30 mg",
                purpose_en="Reduces acidity, gas, and nausea before meals.",
                purpose_hi="Acidity, gas aur ulti-jaisa lagna kam karne ke liye.",
                course_type="as_needed_sos",
                schedule_slots_json=["sos"],
                timing_instruction="Before breakfast (only if acidity)",
                duration_days=None,
                calculated_total_units=None,
                remaining_units=None,
                confidence_status="high",
                uncertain_fields_json=[],
                jan_aushadhi_note="PMBI Code #465: Pantoprazole 40mg + Domperidone 30mg Capsules IP — ₹22.69 / 10's (Official PMBI MRP)",
                is_active=False,
            ),
        ]
    )

    # 7. Sunita (Mom) Verified Regimens + Confirmed Morning Doses
    rx_sunita = Prescription(
        care_profile_id=sunita_profile.id,
        reference_code="RX-201",
        doctor_name="Dr. A. K. Verma (MD Medicine)",
        clinic_name="Verma Heart & Sugar Clinic, Indiranagar",
        clinic_phone="+91-98110-12345",
        prescribed_date=today - timedelta(days=8),
        verification_status="verified",
        verified_by_user_id=priya_user.id,
        verified_at=now - timedelta(days=8),
        extraction_source="synthetic_verified",
    )
    session.add(rx_sunita)
    await session.flush()

    telma = MedicationRegimen(
        prescription_id=rx_sunita.id,
        care_profile_id=sunita_profile.id,
        brand_name="Telma 40",
        normalized_salts_json=["telmisartan"],
        strength="40 mg",
        purpose_en="Helps lower high blood pressure and protect kidneys/heart.",
        purpose_hi="BP control aur dil/kidney ki suraksha ke liye.",
        course_type="ongoing",
        schedule_slots_json=["morning"],
        timing_instruction="After breakfast",
        duration_days=30,
        calculated_total_units=30,
        remaining_units=22,
        confidence_status="high",
        uncertain_fields_json=[],
        jan_aushadhi_note="PMBI Code #300: Telmisartan Tablets IP 40mg — ₹12.38 / 10's (Official PMBI MRP)",
        is_active=True,
    )
    session.add(telma)
    await session.flush()

    session.add(
        DoseEvent(
            regimen_id=telma.id,
            care_profile_id=sunita_profile.id,
            scheduled_date=today,
            slot_label="morning",
            scheduled_time_label="08:30 AM",
            status="confirmed_intake",
            confirmation_source="voice",
            logged_at=now - timedelta(hours=1),
        )
    )

    # 8. Priya (Caregiver who is ALSO a Patient!) Own Regimen
    rx_priya = Prescription(
        care_profile_id=priya_profile.id,
        reference_code="RX-301",
        doctor_name="Dr. Kavita Rao",
        clinic_name="Bengaluru Endocrine Care",
        clinic_phone="+91-80-4000-2211",
        prescribed_date=today - timedelta(days=20),
        verification_status="verified",
        verified_by_user_id=priya_user.id,
        verified_at=now - timedelta(days=20),
        extraction_source="synthetic_verified",
    )
    session.add(rx_priya)
    await session.flush()

    thyronorm = MedicationRegimen(
        prescription_id=rx_priya.id,
        care_profile_id=priya_profile.id,
        brand_name="Thyronorm 50",
        normalized_salts_json=["levothyroxine"],
        strength="50 mcg",
        purpose_en="Replaces thyroid hormone; taken empty stomach in the morning.",
        purpose_hi="Thyroid balance ke liye; subah khali pet li jaati hai.",
        course_type="ongoing",
        schedule_slots_json=["morning"],
        timing_instruction="Empty stomach (30 min before tea/breakfast)",
        duration_days=60,
        calculated_total_units=60,
        remaining_units=40,
        confidence_status="high",
        uncertain_fields_json=[],
        jan_aushadhi_note="PMBI Code #1221: Thyroxine Sodium Tablets IP 50mcg — ₹55.65 / 100's Bottle (Official PMBI MRP)",
        is_active=True,
    )
    session.add(thyronorm)
    await session.flush()

    session.add(
        DoseEvent(
            regimen_id=thyronorm.id,
            care_profile_id=priya_profile.id,
            scheduled_date=today,
            slot_label="morning",
            scheduled_time_label="07:00 AM",
            status="confirmed_intake",
            confirmation_source="button",
            logged_at=now - timedelta(hours=2),
        )
    )

    # 9. Initial CareSafe Informational Alert on Pending Rx + Audit Entry
    session.add(
        SafetyAlert(
            care_profile_id=ramesh_profile.id,
            alert_type="duplicate_salt",
            severity="warning",
            title="Pending Rx #RX-102: Duplicate Paracetamol Detected",
            message_en=(
                "Both Dolo 650 and Crocin 650 contain Paracetamol. Do not activate both "
                "without confirming with Dr. Meera Nair or your pharmacist."
            ),
            message_hi=(
                "Dolo 650 aur Crocin 650 dono mein Paracetamol hai. Doctor ya pharmacist se "
                "poochhe bina dono chalu na karein."
            ),
            source_citation="CareSafe Salt Normalization Engine",
        )
    )
    session.add(
        AuditLog(
            actor_user_id=priya_user.id,
            care_profile_id=ramesh_profile.id,
            action="demo_seed_initialized",
            resource_type="care_circle",
            resource_id=circle.id,
            details_json={"note": "Synthetic Sharma Family initialized for demo"},
        )
    )

    await session.commit()


async def purge_demo_data(session: AsyncSession) -> None:
    """Remove synthetic Sharma demo profiles/users when running in real production mode."""
    demo_users = list(
        (await session.scalars(select(User).where(User.slug.in_(["ramesh", "sunita", "priya"])))).all()
    )
    if not demo_users:
        return

    demo_user_ids = [u.id for u in demo_users]
    demo_profiles = list(
        (
            await session.scalars(
                select(CareProfile).where(
                    CareProfile.owner_user_id.in_(demo_user_ids)
                    | CareProfile.slug.in_(["ramesh", "sunita", "priya"])
                )
            )
        ).all()
    )
    demo_profile_ids = [p.id for p in demo_profiles]

    if demo_profile_ids:
        await session.execute(delete(DoseEvent).where(DoseEvent.care_profile_id.in_(demo_profile_ids)))
        await session.execute(
            delete(MedicationRegimen).where(MedicationRegimen.care_profile_id.in_(demo_profile_ids))
        )
        await session.execute(
            delete(Prescription).where(
                Prescription.care_profile_id.in_(demo_profile_ids)
                | Prescription.verified_by_user_id.in_(demo_user_ids)
            )
        )
        await session.execute(
            delete(Document).where(
                Document.care_profile_id.in_(demo_profile_ids)
                | Document.uploaded_by_user_id.in_(demo_user_ids)
            )
        )
        await session.execute(delete(SafetyAlert).where(SafetyAlert.care_profile_id.in_(demo_profile_ids)))
        await session.execute(delete(SymptomLog).where(SymptomLog.care_profile_id.in_(demo_profile_ids)))
        await session.execute(delete(PatientAllergy).where(PatientAllergy.care_profile_id.in_(demo_profile_ids)))
        await session.execute(delete(ChannelEvent).where(ChannelEvent.care_profile_id.in_(demo_profile_ids)))
        await session.execute(
            delete(ChannelLink).where(
                ChannelLink.care_profile_id.in_(demo_profile_ids)
                | ChannelLink.user_id.in_(demo_user_ids)
            )
        )
        await session.execute(
            delete(CareCircleMembership).where(
                CareCircleMembership.care_profile_id.in_(demo_profile_ids)
                | CareCircleMembership.caregiver_user_id.in_(demo_user_ids)
            )
        )
        await session.execute(delete(CareProfile).where(CareProfile.id.in_(demo_profile_ids)))

    await session.execute(delete(ChannelLoginCode).where(ChannelLoginCode.user_id.in_(demo_user_ids)))
    await session.execute(delete(PasswordResetToken).where(PasswordResetToken.user_id.in_(demo_user_ids)))
    await session.execute(delete(UserCredential).where(UserCredential.user_id.in_(demo_user_ids)))
    await session.execute(delete(AuditLog).where(AuditLog.actor_user_id.in_(demo_user_ids)))
    await session.execute(delete(User).where(User.id.in_(demo_user_ids)))
    await session.commit()
