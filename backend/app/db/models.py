"""SQLAlchemy 2.0 relational models with multi-patient Family Circle and safety constraints."""

from datetime import UTC, date, datetime
from uuid import uuid4

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base

JSONVariant = JSON().with_variant(JSONB(), "postgresql")


def utc_now() -> datetime:
    """Return timezone-aware UTC timestamp."""
    return datetime.now(UTC)


def new_uuid() -> str:
    """Generate a UUID4 string primary key."""
    return str(uuid4())


class User(Base):
    """Account holder who can both manage their own health and care for family members."""

    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    slug: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    display_name: Mapped[str] = mapped_column(String(120))
    preferred_language: Mapped[str] = mapped_column(String(16), default="hinglish")
    phone_masked: Mapped[str] = mapped_column(String(160), default="+91-98XXXXXX00")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)

    owned_profiles: Mapped[list["CareProfile"]] = relationship(back_populates="owner_user")


class UserCredential(Base):
    """Open-source local credentials for real user accounts (optional alongside instant demo mode)."""

    __tablename__ = "user_credentials"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), unique=True, index=True
    )
    email: Mapped[str] = mapped_column(String(160), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(128))
    salt: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class PasswordResetToken(Base):
    """Time-limited hashed reset code for self-serve account password recovery."""

    __tablename__ = "password_reset_tokens"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    code_hash: Mapped[str] = mapped_column(String(128))
    salt: Mapped[str] = mapped_column(String(64))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class CareProfile(Base):
    """Individual patient health profile (every user has their own; family members can view via consent)."""

    __tablename__ = "care_profiles"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    slug: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    owner_user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    display_name: Mapped[str] = mapped_column(String(120))
    age: Mapped[int] = mapped_column(Integer)
    relationship_label: Mapped[str] = mapped_column(String(64), default="Self")
    conditions_json: Mapped[list[str]] = mapped_column(JSONVariant, default=list)
    emergency_contact: Mapped[str] = mapped_column(String(64), default="112")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)

    owner_user: Mapped["User"] = relationship(back_populates="owned_profiles")


class CareCircle(Base):
    """Private family care circle grouping multiple family members."""

    __tablename__ = "care_circles"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    name: Mapped[str] = mapped_column(String(120))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class CareCircleMembership(Base):
    """Granular, revocable consent grant allowing a caregiver user to view/assist a CareProfile."""

    __tablename__ = "care_circle_memberships"
    __table_args__ = (
        UniqueConstraint("care_profile_id", "caregiver_user_id", name="uq_profile_caregiver"),
        CheckConstraint("status IN ('active', 'revoked')", name="ck_membership_status"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    circle_id: Mapped[str] = mapped_column(ForeignKey("care_circles.id", ondelete="CASCADE"))
    care_profile_id: Mapped[str] = mapped_column(
        ForeignKey("care_profiles.id", ondelete="CASCADE"), index=True
    )
    caregiver_user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    relationship_label: Mapped[str] = mapped_column(String(64))
    can_view_adherence: Mapped[bool] = mapped_column(Boolean, default=True)
    can_receive_alerts: Mapped[bool] = mapped_column(Boolean, default=True)
    can_verify_rx: Mapped[bool] = mapped_column(Boolean, default=True)
    can_view_documents: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String(16), default="active")
    granted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class PatientAllergy(Base):
    """Normalized patient allergy records used by deterministic CareSafe checks."""

    __tablename__ = "patient_allergies"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    care_profile_id: Mapped[str] = mapped_column(
        ForeignKey("care_profiles.id", ondelete="CASCADE"), index=True
    )
    substance_name: Mapped[str] = mapped_column(String(120))
    normalized_salt: Mapped[str] = mapped_column(String(120), index=True)
    severity: Mapped[str] = mapped_column(String(32), default="high")
    provenance: Mapped[str] = mapped_column(String(32), default="patient_reported")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class Document(Base):
    """Original uploaded medical document metadata with immutable SHA-256 fingerprint."""

    __tablename__ = "documents"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    care_profile_id: Mapped[str] = mapped_column(
        ForeignKey("care_profiles.id", ondelete="CASCADE"), index=True
    )
    doc_type: Mapped[str] = mapped_column(String(32), default="prescription")
    filename: Mapped[str] = mapped_column(String(255))
    storage_path: Mapped[str] = mapped_column(String(500))
    sha256: Mapped[str] = mapped_column(String(64))
    provenance: Mapped[str] = mapped_column(String(32), default="patient_reported")
    uploaded_by_user_id: Mapped[str] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class Prescription(Base):
    """Prescription header enforcing mandatory human verification before schedule activation."""

    __tablename__ = "prescriptions"
    __table_args__ = (
        CheckConstraint(
            "verification_status IN ('pending_verification', 'verified', 'rejected')",
            name="ck_rx_verification_status",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    care_profile_id: Mapped[str] = mapped_column(
        ForeignKey("care_profiles.id", ondelete="CASCADE"), index=True
    )
    document_id: Mapped[str | None] = mapped_column(
        ForeignKey("documents.id", ondelete="SET NULL"), nullable=True
    )
    reference_code: Mapped[str] = mapped_column(String(32), index=True)
    doctor_name: Mapped[str] = mapped_column(String(120), default="Unknown Doctor")
    clinic_name: Mapped[str] = mapped_column(String(160), default="Clinic Not Specified")
    clinic_phone: Mapped[str] = mapped_column(String(40), default="")
    prescribed_date: Mapped[date] = mapped_column(Date, default=date.today)
    verification_status: Mapped[str] = mapped_column(String(32), default="pending_verification")
    verified_by_user_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id"), nullable=True
    )
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    extraction_source: Mapped[str] = mapped_column(String(48), default="synthetic_sample")
    notes: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)

    regimens: Mapped[list["MedicationRegimen"]] = relationship(
        back_populates="prescription", cascade="all, delete-orphan"
    )


class MedicationRegimen(Base):
    """Structured medication item with fixed-vs-SOS course metadata and confidence tracking."""

    __tablename__ = "medication_regimens"
    __table_args__ = (
        CheckConstraint(
            "course_type IN ('fixed_duration', 'ongoing', 'as_needed_sos')",
            name="ck_regimen_course_type",
        ),
        CheckConstraint(
            "confidence_status IN ('high', 'uncertain')",
            name="ck_regimen_confidence",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    prescription_id: Mapped[str] = mapped_column(
        ForeignKey("prescriptions.id", ondelete="CASCADE"), index=True
    )
    care_profile_id: Mapped[str] = mapped_column(
        ForeignKey("care_profiles.id", ondelete="CASCADE"), index=True
    )
    brand_name: Mapped[str] = mapped_column(String(120))
    normalized_salts_json: Mapped[list[str]] = mapped_column(JSONVariant, default=list)
    strength: Mapped[str] = mapped_column(String(64), default="")
    purpose_en: Mapped[str] = mapped_column(String(255), default="")
    purpose_hi: Mapped[str] = mapped_column(String(255), default="")
    course_type: Mapped[str] = mapped_column(String(32), default="fixed_duration")
    schedule_slots_json: Mapped[list[str]] = mapped_column(JSONVariant, default=list)
    timing_instruction: Mapped[str] = mapped_column(String(120), default="After food")
    duration_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    calculated_total_units: Mapped[int | None] = mapped_column(Integer, nullable=True)
    remaining_units: Mapped[int | None] = mapped_column(Integer, nullable=True)
    confidence_status: Mapped[str] = mapped_column(String(16), default="high")
    uncertain_fields_json: Mapped[list[str]] = mapped_column(JSONVariant, default=list)
    jan_aushadhi_note: Mapped[str] = mapped_column(String(255), default="")
    is_active: Mapped[bool] = mapped_column(Boolean, default=False)

    prescription: Mapped["Prescription"] = relationship(back_populates="regimens")


class DoseEvent(Base):
    """Single scheduled or logged medication dose event with strict adherence states."""

    __tablename__ = "dose_events"
    __table_args__ = (
        UniqueConstraint("regimen_id", "scheduled_date", "slot_label", name="uq_dose_slot"),
        CheckConstraint(
            "status IN ('scheduled', 'confirmed_intake', 'reported_missed', 'unconfirmed_intake', 'skipped_sos')",
            name="ck_dose_status",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    regimen_id: Mapped[str] = mapped_column(
        ForeignKey("medication_regimens.id", ondelete="CASCADE"), index=True
    )
    care_profile_id: Mapped[str] = mapped_column(
        ForeignKey("care_profiles.id", ondelete="CASCADE"), index=True
    )
    scheduled_date: Mapped[date] = mapped_column(Date, default=date.today, index=True)
    slot_label: Mapped[str] = mapped_column(String(32))
    scheduled_time_label: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(32), default="scheduled")
    confirmation_source: Mapped[str] = mapped_column(String(32), default="system_schedule")
    notes: Mapped[str] = mapped_column(String(255), default="")
    logged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class SafetyAlert(Base):
    """Deterministic CareSafe warning or emergency escalation visible to patient & CareCircle."""

    __tablename__ = "safety_alerts"
    __table_args__ = (
        CheckConstraint(
            "alert_type IN ('allergy', 'duplicate_salt', 'interaction', 'red_flag_symptom', 'missed_dose')",
            name="ck_alert_type",
        ),
        CheckConstraint("severity IN ('info', 'warning', 'urgent')", name="ck_alert_severity"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    care_profile_id: Mapped[str] = mapped_column(
        ForeignKey("care_profiles.id", ondelete="CASCADE"), index=True
    )
    alert_type: Mapped[str] = mapped_column(String(32))
    severity: Mapped[str] = mapped_column(String(16))
    title: Mapped[str] = mapped_column(String(160))
    message_en: Mapped[str] = mapped_column(Text)
    message_hi: Mapped[str] = mapped_column(Text)
    source_citation: Mapped[str] = mapped_column(String(255), default="CareSafe Deterministic Rules")
    is_acknowledged: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class SymptomLog(Base):
    """Patient-reported symptoms with red-flag evaluation metadata."""

    __tablename__ = "symptom_logs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    care_profile_id: Mapped[str] = mapped_column(
        ForeignKey("care_profiles.id", ondelete="CASCADE"), index=True
    )
    raw_text: Mapped[str] = mapped_column(Text)
    detected_symptoms_json: Mapped[list[str]] = mapped_column(JSONVariant, default=list)
    is_red_flag: Mapped[bool] = mapped_column(Boolean, default=False)
    provenance: Mapped[str] = mapped_column(String(32), default="patient_reported")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class AuditLog(Base):
    """Append-only audit trail for verification, consent changes, safety alerts, and data access."""

    __tablename__ = "audit_logs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    actor_user_id: Mapped[str] = mapped_column(String(36), index=True)
    care_profile_id: Mapped[str] = mapped_column(String(36), index=True)
    action: Mapped[str] = mapped_column(String(64), index=True)
    resource_type: Mapped[str] = mapped_column(String(64))
    resource_id: Mapped[str] = mapped_column(String(64))
    details_json: Mapped[dict[str, object]] = mapped_column(JSONVariant, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class ChannelEvent(Base):
    """Omnichannel log of WhatsApp, Telegram, Voice Call, and MCP bot interactions."""

    __tablename__ = "channel_events"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    care_profile_id: Mapped[str] = mapped_column(
        ForeignKey("care_profiles.id", ondelete="CASCADE"), index=True
    )
    channel: Mapped[str] = mapped_column(String(32), index=True)  # whatsapp | telegram | voice_call | mcp_agent
    direction: Mapped[str] = mapped_column(String(16), default="inbound")  # inbound | outbound
    message_type: Mapped[str] = mapped_column(String(32), default="text")  # text | voice_note | rx_photo | reminder | call_escalation
    sender_handle: Mapped[str] = mapped_column(String(120), default="patient")
    inbound_text: Mapped[str] = mapped_column(Text, default="")
    intent: Mapped[str] = mapped_column(String(48), default="")
    response_text: Mapped[str] = mapped_column(Text, default="")
    escalation_level: Mapped[int] = mapped_column(Integer, default=0)  # 0=normal, 1=reminder, 2=voice_call
    status: Mapped[str] = mapped_column(String(32), default="delivered")  # delivered | awaiting_reply | confirmed | escalated_call
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class ChannelLoginCode(Base):
    """Time-limited 6-digit PIN requested over WhatsApp or Telegram for instant passwordless web login."""

    __tablename__ = "channel_login_codes"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    channel: Mapped[str] = mapped_column(String(32), default="whatsapp")  # whatsapp | telegram | link_telegram
    sender_handle: Mapped[str] = mapped_column(String(120), index=True)
    code_hash: Mapped[str] = mapped_column(String(128))
    salt: Mapped[str] = mapped_column(String(64))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class ChannelLink(Base):
    """Explicit, revocable mapping between a WhatsApp/Telegram identity and a CareProfile."""

    __tablename__ = "channel_links"
    __table_args__ = (
        UniqueConstraint("channel", "sender_handle", name="uq_channel_sender_handle"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    care_profile_id: Mapped[str] = mapped_column(
        ForeignKey("care_profiles.id", ondelete="CASCADE"), index=True
    )
    channel: Mapped[str] = mapped_column(String(32), index=True)  # telegram | whatsapp
    sender_handle: Mapped[str] = mapped_column(String(120), index=True)
    external_username: Mapped[str | None] = mapped_column(String(120), nullable=True, index=True)
    display_label: Mapped[str] = mapped_column(String(160), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class AppSetting(Base):
    """Persistent key-value runtime configuration stored in Postgres across Render restarts."""

    __tablename__ = "app_settings"

    key: Mapped[str] = mapped_column(String(80), primary_key=True)
    value: Mapped[str] = mapped_column(Text, default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class RxTrainingSample(Base):
    """Human-verified handwriting OCR training pair & correction telemetry for future fine-tuning."""

    __tablename__ = "rx_training_samples"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    care_profile_id: Mapped[str] = mapped_column(
        ForeignKey("care_profiles.id", ondelete="CASCADE"), index=True
    )
    prescription_id: Mapped[str] = mapped_column(
        ForeignKey("prescriptions.id", ondelete="CASCADE"), unique=True, index=True
    )
    document_sha256: Mapped[str] = mapped_column(String(64), default="")
    extraction_source: Mapped[str] = mapped_column(String(64), default="unknown")
    raw_ocr_text: Mapped[str] = mapped_column(Text, default="")
    predicted_json: Mapped[dict] = mapped_column(JSONVariant, default=dict)
    verified_json: Mapped[dict | None] = mapped_column(JSONVariant, nullable=True)
    human_corrected_count: Mapped[int] = mapped_column(Integer, default=0)
    is_verified: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class FamilyMoment(Base):
    """Warm family stories, daily mood check-ins, 1-min song/video notes & reunion reminders."""

    __tablename__ = "family_moments"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    care_profile_id: Mapped[str] = mapped_column(
        ForeignKey("care_profiles.id", ondelete="CASCADE"), index=True
    )
    author_user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    author_name: Mapped[str] = mapped_column(String(120))
    prompt_text: Mapped[str] = mapped_column(String(255), default="")
    mood: Mapped[str] = mapped_column(String(32), default="happy")
    story_text: Mapped[str] = mapped_column(Text, default="")
    song_or_memory_title: Mapped[str] = mapped_column(String(160), default="")
    media_kind: Mapped[str] = mapped_column(String(24), default="none")  # none | audio | video
    media_filename: Mapped[str] = mapped_column(String(255), default="")
    media_path: Mapped[str] = mapped_column(String(500), default="")
    reunion_schedule: Mapped[str] = mapped_column(String(80), default="")
    reactions_json: Mapped[list] = mapped_column(JSONVariant, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)



