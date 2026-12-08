import secrets
import smtplib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart

from utils.config import get_config_value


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
        return False, "Email delivery is not configured. Set SMTP_EMAIL and SMTP_APP_PASSWORD.", False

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

    try:
        with smtplib.SMTP("smtp.gmail.com", 587, timeout=6) as server:
            server.starttls()
            server.login(sender_email, app_password)
            refused = server.sendmail(sender_email, receiver_email, message.as_string())
            if refused:
                return False, "Email delivery failed. The recipient was rejected by the mail provider.", False
        return True, "Verification email sent successfully.", False
    except (OSError, smtplib.SMTPException):
        return False, "Email delivery failed. Check the SMTP settings and try again.", False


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
        return False, "Email delivery is not configured. Set SMTP_EMAIL and SMTP_APP_PASSWORD."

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

    try:
        with smtplib.SMTP("smtp.gmail.com", 587, timeout=6) as server:
            server.starttls()
            server.login(sender_email, app_password)
            refused = server.sendmail(sender_email, receiver_email, message.as_string())
            if refused:
                return False, "Email delivery failed. The recipient was rejected by the mail provider."
        return True, "Quiz progress email sent."
    except (OSError, smtplib.SMTPException):
        return False, "Email delivery failed. Check the SMTP settings and try again."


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
        return False, "Email delivery is not configured. Set SMTP_EMAIL and SMTP_APP_PASSWORD."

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

    try:
        with smtplib.SMTP("smtp.gmail.com", 587, timeout=6) as server:
            server.starttls()
            server.login(sender_email, app_password)
            refused = server.sendmail(sender_email, receiver_email, email_message.as_string())
            if refused:
                return False, "Email delivery failed. The recipient was rejected by the mail provider."
        return True, "Notification email sent."
    except (OSError, smtplib.SMTPException):
        return False, "Email delivery failed. Check the SMTP settings and try again."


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
        return False, "Email delivery is not configured. Set SMTP_EMAIL and SMTP_APP_PASSWORD."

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

    try:
        with smtplib.SMTP("smtp.gmail.com", 587, timeout=6) as server:
            server.starttls()
            server.login(sender_email, app_password)
            refused = server.sendmail(sender_email, receiver_email, message.as_string())
            if refused:
                return False, "Email delivery failed. The recipient was rejected by the mail provider."
        return True, "Lesson completion email sent."
    except (OSError, smtplib.SMTPException):
        return False, "Email delivery failed. Check the SMTP settings and try again."