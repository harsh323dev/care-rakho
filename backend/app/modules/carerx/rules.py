"""Deterministic CareRx prescription quantity math and verification gate."""

from dataclasses import dataclass


@dataclass(frozen=True)
class RegimenVerificationInput:
    """Fields validated prior to allowing prescription activation."""

    brand_name: str
    course_type: str
    schedule_slots: list[str]
    duration_days: int | None
    confidence_status: str


def calculate_course_quantity(
    course_type: str,
    schedule_slots: list[str],
    duration_days: int | None,
) -> int | None:
    """Compute required units ONLY for verified fixed-duration schedules; return None for SOS/unknown."""
    if course_type == "as_needed_sos":
        return None
    if not duration_days or duration_days <= 0:
        return None

    active_slots = [s for s in schedule_slots if s != "sos"]
    if not active_slots:
        return None

    return len(active_slots) * duration_days


def validate_regimens_for_verification(regimens: list[RegimenVerificationInput]) -> list[str]:
    """Return blocking validation errors if any selected regimen still has unverified/uncertain data."""
    errors: list[str] = []
    if not regimens:
        errors.append("Select at least one medication before verifying the prescription.")
        return errors

    for reg in regimens:
        if reg.confidence_status == "uncertain":
            errors.append(
                f"{reg.brand_name}: uncertain fields must be reviewed and confirmed before activation."
            )
        if reg.course_type == "fixed_duration":
            if not reg.duration_days or reg.duration_days <= 0:
                errors.append(
                    f"{reg.brand_name}: fixed-duration medicine requires a valid number of days."
                )
            non_sos = [s for s in reg.schedule_slots if s != "sos"]
            if not non_sos:
                errors.append(
                    f"{reg.brand_name}: fixed-duration medicine requires at least one daily time slot."
                )
    return errors
