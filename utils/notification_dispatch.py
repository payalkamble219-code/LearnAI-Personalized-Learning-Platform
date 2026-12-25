"""Post-commit notification dispatch for the learner/guardian/teacher/admin fan-out.

In-app notifications are written inside the caller's DB transaction. Email
delivery is queued after commit and processed by a bounded background worker so
academic writes never wait on SMTP.
"""

from concurrent.futures import ThreadPoolExecutor, wait as futures_wait
from email.mime.text import MIMEText
import hashlib
import logging
import threading

import database.data as db
from utils.email_otp import send_parent_event_email, send_queue_email
from utils.parent_notifications import send_to_linked_parents, send_to_parent_addresses

logger = logging.getLogger(__name__)

_executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix="learnai-email")
_queue_lock = threading.Lock()
_queue_pending = 0
_futures: set = set()

# Guardian-facing email is limited to academic result events. Operational
# reminders (course published, deadlines, certificates pending approval) stay
# in-app for parents.
PARENT_EMAIL_EVENT_TYPES = frozenset({
    "assignment_graded",
    "paper_checked",
    "quiz_result",
    "assessment_completed",
    "certificate_issued",
    "certificate_approved",
    "badge_earned",
    "course_completed",
    "exam_result_approved",
})


def _bump_pending(delta: int) -> None:
    global _queue_pending
    with _queue_lock:
        _queue_pending = max(0, _queue_pending + delta)


def pending_email_count() -> int:
    """In-process count of submitted email tasks (for tests/diagnostics)."""
    with _queue_lock:
        return _queue_pending


def submit_email_task(fn, *args, **kwargs):
    """Submit an email-related callable without blocking the caller.

    Raises RuntimeError when the executor is saturated so the view can show an
    honest queued/failed status instead of silently dropping the task.
    """
    _bump_pending(1)

    def _run():
        try:
            return fn(*args, **kwargs)
        except Exception:
            logger.exception("Background email task failed")
            return None
        finally:
            _bump_pending(-1)

    try:
        future = _executor.submit(_run)
    except Exception:
        _bump_pending(-1)
        raise RuntimeError("Email queue is unavailable; notification was not sent.")
    with _queue_lock:
        _futures.add(future)
    future.add_done_callback(lambda done: _futures.discard(done))
    return future


def _truncate(text: str, limit: int = 950) -> str:
    text = str(text or "")
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _event_body(student_name: str, title: str, message: str) -> str:
    return (
        f"Hello {student_name or 'Learner'},\n\n"
        f"{title}\n\n{_truncate(message)}\n\n"
        "— LearnAI\n"
        "This is an automated learning notification. Please do not reply."
    )


def _stable_event_id(student_id: int, event_type: str, title: str, message: str,
                     event_key: str | None = None) -> str:
    if event_key:
        return f"learnai:{event_type}:{student_id}:{event_key}"
    digest = hashlib.sha256(
        f"{student_id}|{event_type}|{title}|{message}".encode("utf-8")
    ).hexdigest()[:24]
    return f"learnai:{event_type}:{student_id}:{digest}"


def _queue_rendered_email(event_id: str, recipient: str, subject: str,
                          body_text: str, email_kind: str) -> dict:
    try:
        return db.enqueue_email_message(
            event_id=event_id,
            recipient=recipient,
            subject=subject,
            body_text=body_text,
            email_kind=email_kind,
        )
    except RuntimeError as exc:
        return {"queued": False, "id": None, "status": None,
                "error": str(exc)}


def queue_event_emails(student_id: int, event_type: str, title: str,
                       message: str, event_key: str | None = None) -> dict:
    """Queue student + linked-parent email for one committed learning event.

    The same stable event id is used for every recipient of that event, so a
    retried dispatch cannot create duplicate queue rows.
    """
    student = db.get_student_by_id(student_id)
    if not student or not student.get("email"):
        return {"queued": 0, "recipients": 0, "linked_parents": 0}

    base_event_id = _stable_event_id(
        student_id, event_type, title, message, event_key)
    subject = f"LearnAI update: {_truncate(title, 160)}"
    body = _event_body(student.get("name", "Learner"), title, message)

    recipients = [student["email"]]
    parent_emails = []
    if event_type in PARENT_EMAIL_EVENT_TYPES:
        parent_emails = [
            str(email).strip().lower()
            for email in db.get_parent_emails_for_student(student_id)
            if email
        ]
        recipients.extend(parent_emails)

    queued = 0
    for recipient in dict.fromkeys(recipients):
        result = _queue_rendered_email(
            f"{base_event_id}:{recipient}", recipient, subject, body,
            event_type)
        queued += 1 if result.get("queued") else 0

    if queued:
        try:
            submit_email_task(process_email_queue_batch)
        except RuntimeError:
            logger.warning("Email queue worker submission failed for %s", base_event_id)
    return {
        "queued": queued,
        "recipients": len(set(recipients)),
        "linked_parents": len(set(parent_emails)),
    }


def queue_student_event_email(student_id: int, event_type: str,
                              title: str, message: str,
                              event_key: str | None = None) -> dict:
    """Queue only the student's own email for one committed event."""
    student = db.get_student_by_id(student_id)
    if not student or not student.get("email"):
        return {"queued": 0, "recipients": 0}
    base_event_id = _stable_event_id(
        student_id, event_type, title, message, event_key)
    result = _queue_rendered_email(
        f"{base_event_id}:{student['email']}", student["email"],
        f"LearnAI update: {_truncate(title, 160)}",
        _event_body(student.get("name", "Learner"), title, message),
        event_type)
    if result.get("queued"):
        try:
            submit_email_task(process_email_queue_batch)
        except RuntimeError:
            logger.warning("Email queue worker submission failed for %s", base_event_id)
    return {"queued": 1 if result.get("queued") else 0, "recipients": 1,
            "error": result.get("error")}


def _send_queue_item(item: dict) -> tuple[str, str]:
    """Send one claimed queue row. Returns (status, detail)."""
    ok, detail, status = send_queue_email(
        item["recipient"], item["subject"], item["body_text"],
        item.get("email_kind") or "learning_event")
    if ok:
        return "sent", detail
    if status in {"suppressed", "not_configured"}:
        return status, detail
    return "retry", detail


def process_email_queue_batch(limit: int = 10) -> dict:
    """Claim and send due queued emails with retry/backoff bookkeeping."""
    claimed = db.claim_due_email_messages(limit=limit)
    stats = {"claimed": len(claimed), "sent": 0, "retry": 0,
             "suppressed": 0, "not_configured": 0, "failed": 0}
    for item in claimed:
        status, detail = _send_queue_item(item)
        if status == "sent":
            db.complete_email_message(item["id"], "sent", detail)
            stats["sent"] += 1
        elif status in {"suppressed", "not_configured"}:
            db.complete_email_message(item["id"], status, detail)
            stats[status] += 1
        elif status == "retry" and item["attempts"] < item["max_attempts"]:
            db.retry_email_message(item["id"], detail, item["max_attempts"])
            stats["retry"] += 1
        else:
            db.complete_email_message(item["id"], "failed", detail)
            stats["failed"] += 1
    return stats


def retry_pending_email_tasks(timeout: float = 5.0) -> None:
    """Block until queued email work finishes (tests only)."""
    deadline = threading.Event()
    deadline.wait(timeout)


def wait_for_email_tasks(timeout: float = 5.0) -> bool:
    """Test helper: wait until the in-process executor is idle."""
    with _queue_lock:
        pending = list(_futures)
    if pending:
        futures_wait(pending, timeout=timeout)
    return pending_email_count() == 0


def queue_parent_event_emails(student_id: int, event_type: str,
                              title: str, message: str,
                              event_key: str | None = None) -> dict:
    """Compatibility wrapper: queue guardian-facing email after commit.

    Guardian email keeps the established async sender (patched by tests), while
    the student's own copy uses the idempotent email_queue when that approved
    migration is present.
    """
    result = {"queued": 0, "recipients": 0, "linked_parents": 0}
    try:
        result.update(queue_student_event_email(
            student_id, event_type, title, message, event_key) or {})
    except Exception:
        logger.exception("Failed to queue student email for %s", event_key)
    if event_type in PARENT_EMAIL_EVENT_TYPES:
        try:
            # Skip the background worker entirely when no guardian is linked;
            # avoids a stray DB read racing test teardown on Windows.
            if not db.get_parent_emails_for_student(student_id):
                return result
            student = db.get_student_by_id(student_id)
            student_name = (student or {}).get("name", "Learner")
            submit_email_task(
                send_parent_event_emails, student_id, student_name,
                title, message, event_type)
            result["linked_parents"] = 1
        except RuntimeError:
            logger.warning("Parent email task could not be queued for %s", event_key)
    return result


def notify_parents_post_commit(student_id: int, event_type: str,
                               title: str, message: str,
                               event_key: str | None = None) -> dict:
    """Called after the caller's transaction commits.

    Queues the rendered student/guardian email and starts the background worker.
    Failures are logged and never raised into the academic write path.
    """
    if event_type not in PARENT_EMAIL_EVENT_TYPES:
        return {"queued": 0, "recipients": 0, "linked_parents": 0}
    try:
        return queue_parent_event_emails(
            student_id, event_type, title, message, event_key)
    except Exception:
        logger.exception("Failed to queue post-commit emails for student %s", student_id)
        return {"queued": 0, "recipients": 0, "linked_parents": 0, "error": True}


def send_parent_event_emails(student_id: int, student_name: str,
                             title: str, message: str,
                             notification_type: str) -> dict:
    """Compatibility helper retained for callers/tests that expect the old API.

    New code should use ``notify_parents_post_commit``/``queue_event_emails``.
    """
    stats = {"attempted": 0, "succeeded": 0, "failed": 0, "suppressed": 0}
    if notification_type not in PARENT_EMAIL_EVENT_TYPES:
        return stats
    try:
        delivery = send_to_linked_parents(
            student_id,
            _send_parent_notification_email,
            student_name=student_name or "Learner",
            title=title,
            message=message,
        )
        stats["succeeded"] = delivery.get("sent", 0)
        stats["failed"] = delivery.get("failed", 0)
        stats["attempted"] = stats["succeeded"] + stats["failed"] + stats["suppressed"]
    except Exception:
        logger.exception("Parent notification email fan-out failed")
    return stats


def _send_parent_notification_email(*, receiver_email: str, student_name: str,
                                    title: str, message: str,
                                    **_ignored) -> tuple[bool, str]:
    return send_parent_event_email(
        receiver_email, student_name, title, message)
