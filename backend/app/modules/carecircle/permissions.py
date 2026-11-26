"""Consent-first CareCircle authorization and permission enforcement."""

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import CareCircleMembership, CareProfile


async def assert_profile_access(
    session: AsyncSession,
    actor_user_id: str,
    care_profile_id: str,
    required_permission: str | None = None,
) -> CareProfile:
    """Verify actor owns the CareProfile OR holds an active CareCircleMembership with the permission."""
    profile = await session.get(CareProfile, care_profile_id)
    if profile is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Care profile not found.",
        )

    if profile.owner_user_id == actor_user_id:
        return profile

    membership = await session.scalar(
        select(CareCircleMembership).where(
            CareCircleMembership.care_profile_id == care_profile_id,
            CareCircleMembership.caregiver_user_id == actor_user_id,
            CareCircleMembership.status == "active",
        )
    )
    if membership is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied: no active CareCircle consent for this family member.",
        )

    if required_permission is not None and not getattr(membership, required_permission, False):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Access denied: missing CareCircle permission '{required_permission}'.",
        )

    return profile
