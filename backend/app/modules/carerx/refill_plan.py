"""Next Milestone: Deterministic simulated refill run-out & tracking helper (no live pharmacy checkout)."""

from datetime import date, timedelta


def estimate_refill_run_out(
    *,
    remaining_units: int | None,
    schedule_slots: list[str],
    course_type: str,
    today: date | None = None,
) -> dict[str, object]:
    """Estimate medication run-out date with explicit uncertainty notes (never promises live dispensing)."""
    base_day = today or date.today()
    clean_slots = [s for s in schedule_slots if s != "sos"]
    daily_units = len(clean_slots)

    if course_type == "as_needed_sos" or daily_units <= 0:
        return {
            "estimated_days_left": None,
            "estimated_run_out_date": None,
            "early_reminder_due": False,
            "uncertainty_note": (
                "SOS / as-needed schedule: run-out depends on symptom frequency and patient stock report."
            ),
        }

    if remaining_units is None or remaining_units < 0:
        return {
            "estimated_days_left": None,
            "estimated_run_out_date": None,
            "early_reminder_due": False,
            "uncertainty_note": (
                "Patient stock count not yet reported; confirm strips on hand before estimating run-out."
            ),
        }

    days_left = max(0, remaining_units // daily_units)
    run_out_day = base_day + timedelta(days=days_left)
    return {
        "estimated_days_left": days_left,
        "estimated_run_out_date": run_out_day.isoformat(),
        "early_reminder_due": days_left <= 5,
        "uncertainty_note": (
            f"Estimated from clinician schedule ({daily_units}/day) and patient-reported stock "
            f"({remaining_units} units). Unconfirmed/missed doses shift actual run-out."
        ),
    }
