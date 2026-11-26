"""Append-only audit logging helper."""

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import AuditLog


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
    """Append an immutable audit log record to the current transaction."""
    session.add(
        AuditLog(
            actor_user_id=actor_user_id,
            care_profile_id=care_profile_id,
            action=action,
            resource_type=resource_type,
            resource_id=resource_id,
            details_json=details or {},
        )
    )
