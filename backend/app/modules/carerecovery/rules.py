"""Deterministic CareRecovery dose adherence state transitions."""

VALID_DOSE_STATUSES = frozenset(
    {
        "scheduled",
        "confirmed_intake",
        "reported_missed",
        "unconfirmed_intake",
        "skipped_sos",
    }
)


def resolve_dose_transition(current_status: str, action: str) -> str:
    """Resolve dose state transition strictly; ambiguous or missing responses NEVER confirm intake."""
    if current_status not in VALID_DOSE_STATUSES:
        raise ValueError(f"Unsupported current dose status: {current_status}")

    normalized_action = action.strip().lower()
    if normalized_action == "confirm":
        return "confirmed_intake"
    if normalized_action == "miss":
        return "reported_missed"
    if normalized_action == "skip_sos":
        return "skipped_sos"
    if normalized_action in {"ambiguous", "timeout", "unconfirmed"}:
        # Safety invariant: silence or ambiguity can never produce confirmed_intake.
        return "unconfirmed_intake"

    raise ValueError(f"Unsupported dose action: {action}")
