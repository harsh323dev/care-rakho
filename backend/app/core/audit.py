"""Append-only audit logging helper with automatic raw-health/PII redaction."""

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import AuditLog

_SENSITIVE_DETAIL_KEYS = frozenset(
    {
        "transcript",
        "raw_text",
        "message",
        "patient_message",
        "story_text",
        "clinician_reply",
        "instruction_text",
        "diet_notes",
        "notes",
        "phone",
        "email",
        "password",
        "pin",
    }
)


def sanitize_audit_details(details: dict[str, object] | None) -> dict[str, object]:
    """Strip raw clinical prose, transcripts, and PII before appending to audit_logs."""
    if not details:
        return {}
    clean: dict[str, object] = {}
    for k, v in details.items():
        if k.lower() in _SENSITIVE_DETAIL_KEYS:
            clean[k] = "[redacted]"
        elif isinstance(v, str) and len(v) > 80:
            clean[k] = f"[len={len(v)}]"
        else:
            clean[k] = v
    return clean


async def record_audit_log(
    session: AsyncSession,
    *,
    actor_user_id: str,
    care_profile_id: str,
    action: str,
    resource_type: str,
    resource_id: str,
    details: dict[str, object] | None = None,
) -> None:
    """Append an immutable, minimally identifying audit log record."""
    session.add(
        AuditLog(
            actor_user_id=actor_user_id,
            care_profile_id=care_profile_id,
            action=action,
            resource_type=resource_type,
            resource_id=resource_id,
            details_json=sanitize_audit_details(details),
        )
    )
