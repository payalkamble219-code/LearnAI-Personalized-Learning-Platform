import os
import secrets
import smtplib
import sys
import logging
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart

from utils.config import get_config_value

logger = logging.getLogger(__name__)
_SMTP_TEST_SUPPRESSION_MSG = (
    "Email delivery is disabled while automated tests are running."
)


def _smtp_suppressed_for_tests() -> bool:
    """Block real SMTP sends while automated tests are running.

    Returns True only when a test framework (unittest/pytest) is loaded in this
    process AND the SMTP transport has not been explicitly mocked. Production
    runs never have a test framework in ``sys.modules``. Set
    ``LEARNAI_ALLOW_SMTP_IN_TESTS=1`` to override (e.g. deliberate live tests).
    """
    if os.environ.get("LEARNAI_ALLOW_SMTP_IN_TESTS"):
        return False
    if "unittest" not in sys.modules and "pytest" not in sys.modules:
        return False
    try:
        import unittest.mock as _mock
    except Exception:
        return True
    smtp_attr = getattr(smtplib, "SMTP", None)
    return not isinstance(smtp_attr, _mock.NonCallableMock)


def _log_delivery(recipient: str, subject: str, kind: str,
                  status: str, attempts: int = 1, detail: str = "") -> None:
    """Best-effort persistence of an email delivery outcome."""
    try:
        import database.data as db
        db.record_email_delivery(recipient, subject, kind, status,
                                 attempts=attempts, detail=detail)
    except Exception as error:
        logger.warning(
            "Could not persist email status (kind=%s, status=%s, error_type=%s)",
            kind,
            status,
            type(error).__name__,
        )


def _smtp_send(sender_email: str, app_password: str, receiver_email: str,
               message, subject: str, kind: str):
    """Send one email via Gmail SMTP with a single retry on transient
    failures, persisting the outcome to email_delivery_log.

    Returns (success: bool, error_message_or_None: str|None).
    """
    import time
    last_error = ""
    for attempt in (1, 2):
        try:
            with smtplib.SMTP("smtp.gmail.com", 587, timeout=6) as server:
                server.starttls()
                server.login(sender_email, app_password)
                refused = server.sendmail(
                    sender_email, receiver_email, message.as_string())
            if refused:
                _log_delivery(receiver_email, subject, kind, "failed",
                              attempt, "recipient refused by mail provider")
                return False, ("Email delivery failed. The recipient was "
                               "rejected by the mail provider.")
            _log_delivery(
                receiver_email,
                subject,
                kind,
                "provider_accepted",
                attempt,
                "SMTP server accepted the message; inbox delivery is unconfirmed.",
            )
            return True, None
        except smtplib.SMTPRecipientsRefused:
            _log_delivery(receiver_email, subject, kind, "failed",
                          attempt, "recipient refused by mail provider")
            return False, ("Email delivery failed. The recipient was "
                           "rejected by the mail provider.")
        except (OSError, smtplib.SMTPException) as exc:
            last_error = str(exc)
            if attempt == 1:
                time.sleep(1)
    _log_delivery(receiver_email, subject, kind, "failed", 2, last_error)
    return False, "Email delivery failed. Check the SMTP settings and try again."


def generate_otp() -> str:
    """Generates a secure 6-digit numeric OTP."""
    return f"{secrets.randbelow(900000) + 100000}"


def send_otp_email(receiver_email: str, otp: str, purpose: str = "registration"):
    """
    Sends an OTP through Gmail SMTP using environment or Streamlit settings.
    Returns: (success: bool, status_message: str, demo_mode: bool).
    """
    sender_email = get_config_value("SMTP_EMAIL") or get_config_value("LEARNAI_SENDER_EMAIL")
    app_password = get_config_value("SMTP_APP_PASSWORD") or get_config_value("LEARNAI_APP_PASSWORD")
    app_password = app_password.replace(" ", "")

    if not sender_email or not app_password:
        _log_delivery(receiver_email, "", "otp", "not_configured")
        return False, "Email delivery is not configured. Set SMTP_EMAIL and SMTP_APP_PASSWORD.", False

    if _smtp_suppressed_for_tests():
        _log_delivery(receiver_email, "", "otp", "suppressed",
                      detail=_SMTP_TEST_SUPPRESSION_MSG)
        return False, _SMTP_TEST_SUPPRESSION_MSG, False

    if purpose == "password_reset":
        subject = "LearnAI - Password Reset Code"
        purpose_text = "reset your LearnAI password"
        page_name = "password reset form"
    else:
        subject = "LearnAI - Account Verification Code"
        purpose_text = "activate your LearnAI account"
        page_name = "registration page"

    body = f"""Hello,

You requested a code to {purpose_text}.

Your 6-digit code is:
=================================
       {otp}
=================================

This code is valid for 5 minutes. Please enter it on the {page_name}.

If you did not request this verification, please disregard this email.

Warm regards,
The LearnAI Team
"""

    message = MIMEMultipart()
    message["From"] = f"LearnAI Team <{sender_email}>"
    message["To"] = receiver_email
    message["Subject"] = subject
    message.attach(MIMEText(body, "plain"))

    ok, err = _smtp_send(sender_email, app_password, receiver_email,
                         message, subject, "otp")
    if not ok:
        return False, err, False
    return True, (
        "Verification email accepted by the provider; inbox delivery is not confirmed."
    ), False


def send_quiz_progress_email(
    receiver_email: str,
    student_name: str,
    quiz_name: str,
    score: int,
    total: int,
    percentage: float,
):
    """Sends a quiz progress update to a student's registered parent."""
    sender_email = get_config_value("SMTP_EMAIL") or get_config_value("LEARNAI_SENDER_EMAIL")
    app_password = get_config_value("SMTP_APP_PASSWORD") or get_config_value("LEARNAI_APP_PASSWORD")
    app_password = app_password.replace(" ", "")

    if not sender_email or not app_password:
        _log_delivery(receiver_email, "", "quiz_progress", "not_configured")
        return False, "Email delivery is not configured. Set SMTP_EMAIL and SMTP_APP_PASSWORD."

    if _smtp_suppressed_for_tests():
        _log_delivery(receiver_email, "", "quiz_progress", "suppressed",
                      detail=_SMTP_TEST_SUPPRESSION_MSG)
        return False, _SMTP_TEST_SUPPRESSION_MSG

    message = MIMEMultipart()
    message["From"] = f"LearnAI Team <{sender_email}>"
    message["To"] = receiver_email
    message["Subject"] = f"LearnAI quiz update: {quiz_name}"
    message.attach(MIMEText(f"""Hello,

Here is a progress update for {student_name}.

Quiz: {quiz_name}
Score: {score}/{total} ({percentage:.1f}%)

Keep encouraging {student_name} as they continue learning with LearnAI.

Warm regards,
The LearnAI Team
""", "plain"))

    ok, err = _smtp_send(sender_email, app_password, receiver_email,
                         message, f"LearnAI quiz update: {quiz_name}",
                         "quiz_progress")
    if not ok:
        return False, err
    return True, (
        "Quiz email accepted by the email provider; inbox delivery is not confirmed."
    )


def send_parent_event_email(
    receiver_email: str,
    student_name: str,
    title: str,
    message: str,
):
    """Sends a general learning-event notification to a linked guardian."""
    sender_email = get_config_value("SMTP_EMAIL") or get_config_value("LEARNAI_SENDER_EMAIL")
    app_password = get_config_value("SMTP_APP_PASSWORD") or get_config_value("LEARNAI_APP_PASSWORD")
    app_password = app_password.replace(" ", "")

    if not sender_email or not app_password:
        _log_delivery(receiver_email, "", "parent_event", "not_configured")
        return False, "Email delivery is not configured. Set SMTP_EMAIL and SMTP_APP_PASSWORD."

    if _smtp_suppressed_for_tests():
        _log_delivery(receiver_email, "", "parent_event", "suppressed",
                      detail=_SMTP_TEST_SUPPRESSION_MSG)
        return False, _SMTP_TEST_SUPPRESSION_MSG

    body_text = message or ""
    email_message = MIMEMultipart()
    email_message["From"] = f"LearnAI Team <{sender_email}>"
    email_message["To"] = receiver_email
    email_message["Subject"] = f"LearnAI update for {student_name}: {title}"
    email_message.attach(MIMEText(f"""Hello,

Here is an update for {student_name} on LearnAI.

{title}

{body_text}

You can view more details by signing in to the LearnAI Parent Portal.

Warm regards,
The LearnAI Team
""", "plain", "utf-8"))

    ok, err = _smtp_send(
        sender_email, app_password, receiver_email, email_message,
        f"LearnAI update for {student_name}: {title}", "parent_event")
    if not ok:
        return False, err
    return True, (
        "Notification accepted by the email provider; inbox delivery is not confirmed."
    )


def send_lesson_completion_email(
    receiver_email: str,
    student_name: str,
    course_name: str,
    lesson_title: str,
    progress_pct: int,
    completed_at: str,
):
    """Sends a lesson completion update using the configured LearnAI SMTP account."""
    sender_email = get_config_value("SMTP_EMAIL") or get_config_value("LEARNAI_SENDER_EMAIL")
    app_password = get_config_value("SMTP_APP_PASSWORD") or get_config_value("LEARNAI_APP_PASSWORD")
    app_password = app_password.replace(" ", "")

    if not sender_email or not app_password:
        _log_delivery(receiver_email, "", "lesson_completion", "not_configured")
        return False, "Email delivery is not configured. Set SMTP_EMAIL and SMTP_APP_PASSWORD."

    if _smtp_suppressed_for_tests():
        _log_delivery(receiver_email, "", "lesson_completion", "suppressed",
                      detail=_SMTP_TEST_SUPPRESSION_MSG)
        return False, _SMTP_TEST_SUPPRESSION_MSG

    message = MIMEMultipart()
    message["From"] = f"LearnAI Team <{sender_email}>"
    message["To"] = receiver_email
    message["Subject"] = "LearnAI Update – Your Child Completed a Lesson"
    message.attach(MIMEText(f"""Hello Parent,

Your child, {student_name}, has successfully completed the lesson "{lesson_title}" in the course "{course_name}".

Current course progress: {progress_pct}%
Completion date and time: {completed_at}

Keep encouraging your child to continue learning and improving!

Regards,
LearnAI – AI Personalized Learning Platform
""", "plain", "utf-8"))

    ok, err = _smtp_send(
        sender_email, app_password, receiver_email, message,
        "LearnAI Update – Your Child Completed a Lesson", "lesson_completion")
    if not ok:
        return False, err
    return True, (
        "Lesson update accepted by the email provider; inbox delivery is not confirmed."
    )
def send_queue_email(
    receiver_email: str,
    subject: str,
    body_text: str,
    email_kind: str = "learning_event",
):
    sender_email = get_config_value("SMTP_EMAIL") or get_config_value("LEARNAI_SENDER_EMAIL")
    app_password = get_config_value("SMTP_APP_PASSWORD") or get_config_value("LEARNAI_APP_PASSWORD")
    app_password = app_password.replace(" ", "")
    if not sender_email or not app_password:
        _log_delivery(receiver_email, "", email_kind or "learning_event", "not_configured")
        return False, "Email delivery is not configured. Set SMTP_EMAIL and SMTP_APP_PASSWORD.", "not_configured"
    if _smtp_suppressed_for_tests():
        _log_delivery(receiver_email, "", email_kind or "learning_event", "suppressed", detail=_SMTP_TEST_SUPPRESSION_MSG)
        return False, _SMTP_TEST_SUPPRESSION_MSG, "suppressed"
    message = MIMEMultipart()
    message["From"] = f"LearnAI Team <{sender_email}>"
    message["To"] = receiver_email
    message["Subject"] = subject
    message.attach(MIMEText(body_text or "", "plain", "utf-8"))
    ok, err = _smtp_send(sender_email, app_password, receiver_email, message, subject, email_kind or "learning_event")
    if not ok:
        return False, err, "retry"
    return True, "accepted", "sent"
