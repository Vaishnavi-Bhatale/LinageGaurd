from audit.audit_log import get_entries, get_entry, update_review
from services.pipeline import finalize_blocked


class ReviewNotFoundError(LookupError):
    pass


class ReviewAlreadyHandledError(ValueError):
    pass


def list_pending():
    return get_entries({"review_status": "pending"})


def approve(audit_id, reviewer, note=None):
    entry = get_entry(audit_id)
    if entry is None:
        raise ReviewNotFoundError("Unknown audit id: {}".format(audit_id))
    if entry["review_status"] == "approved":
        return entry
    if entry["review_status"] != "pending":
        raise ReviewAlreadyHandledError(
            "Audit id {} was already reviewed as {}".format(
                audit_id, entry["review_status"]
            )
        )

    finalize_blocked(audit_id)
    reviewed = update_review(
        audit_id,
        "approved",
        reviewer,
        note,
        human_override=True,
        expected_status="pending",
    )
    if reviewed is not None:
        return reviewed

    entry = get_entry(audit_id)
    if entry is not None and entry["review_status"] == "approved":
        return entry
    if entry is None:
        raise ReviewNotFoundError("Unknown audit id: {}".format(audit_id))
    raise ReviewAlreadyHandledError(
        "Audit id {} was already reviewed as {}".format(
            audit_id, entry["review_status"]
        )
    )


def reject(audit_id, reviewer, note=None):
    entry = get_entry(audit_id)
    if entry is None:
        raise ReviewNotFoundError("Unknown audit id: {}".format(audit_id))
    if entry["review_status"] != "pending":
        raise ReviewAlreadyHandledError(
            "Audit id {} was already reviewed as {}".format(
                audit_id, entry["review_status"]
            )
        )

    reviewed = update_review(
        audit_id,
        "rejected",
        reviewer,
        note,
        expected_status="pending",
    )
    if reviewed is not None:
        return reviewed

    entry = get_entry(audit_id)
    if entry is None:
        raise ReviewNotFoundError("Unknown audit id: {}".format(audit_id))
    raise ReviewAlreadyHandledError(
        "Audit id {} was already reviewed as {}".format(
            audit_id, entry["review_status"]
        )
    )
