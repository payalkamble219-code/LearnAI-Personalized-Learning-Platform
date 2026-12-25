from collections.abc import Callable
from typing import Any

import database.data as db


def send_to_linked_parents(
    student_id: int,
    sender: Callable[..., tuple[bool, str]],
    **message: Any,
) -> dict[str, int | bool]:
    """Send only to guardian addresses linked to the specified student record."""
    recipients = db.get_parent_emails_for_student(student_id)
    return send_to_parent_addresses(recipients, sender, **message)


def send_to_parent_addresses(
    recipients: list[str],
    sender: Callable[..., tuple[bool, str]],
    **message: Any,
) -> dict[str, int | bool]:
    """Deliver to a resolved recipient snapshot without re-reading the database."""
    if not recipients:
        return {"linked": False, "sent": 0, "failed": 0}

    sent_count = 0
    failed_count = 0
    for receiver_email in recipients:
        sender_result = sender(receiver_email=receiver_email, **message)
        sent = sender_result[0]
        if sent:
            sent_count += 1
        else:
            failed_count += 1
    return {"linked": True, "sent": sent_count, "failed": failed_count}
