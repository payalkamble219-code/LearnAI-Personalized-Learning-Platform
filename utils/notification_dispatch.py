"""Central fan-out policy for parent and admin notifications.

Database rows are always written inside the event's own transaction via the
cursor-based helpers in database.data (_fanout_parent_notifications,
_insert_admin_notification). This module only decides *policy*: which event
types email parents, and how to deliver those emails AFTER commit.
"""
from collections.abc import Callable
from typing import Any

import database.data as db
from utils.email_otp import send_parent_event_email
from utils.parent_notifications import send_to_linked_parents

# Event types important enough to also email the linked guardians.
# Email is sent only after the notification rows have committed.
PARENT_EMAIL_EVENT_TYPES = frozenset({
    "assignment_graded",
    "paper_checked",
    "quiz_result",
    "assessment_completed",
    "certificate_issued",
    "badge_earned",
    "course_completed",
})


def parent_email_enabled(notification_type: str) -> bool:
    return notification_type in PARENT_EMAIL_EVENT_TYPES


def send_parent_event_emails(
    student_id: int,
    student_name: str,
    title: str,
    message: str,
    notification_type: str,
) -> dict[str, int | bool]:
    """Email linked guardians for important events. Call only after commit.

    Never raises: email failure must not affect committed data.
    """
    if not parent_email_enabled(notification_type):
        return {"linked": False, "sent": 0, "failed": 0, "skipped": True}
    try:
        return send_to_linked_parents(
            student_id,
            send_parent_event_email,
            student_name=student_name or "Your child",
            title=title,
            message=message,
        )
    except Exception:
        return {"linked": True, "sent": 0, "failed": 0, "error": True}


def notify_parents_post_commit(
    student_id: int,
    notification_type: str,
    title: str,
    message: str = "",
) -> dict[str, int | bool]:
    """Convenience wrapper: resolve the student name, then email if policy allows."""
    try:
        student = db.get_student_by_id(student_id)
        name = student["name"] if student else ""
    except Exception:
        name = ""
    return send_parent_event_emails(student_id, name, title, message, notification_type)


def make_admin_actor(actor_type: str, actor_name: str = "") -> tuple[str, str]:
    """Normalize actor metadata for admin activity entries."""
    return (actor_type or "").strip()[:40], (actor_name or "").strip()[:120]
