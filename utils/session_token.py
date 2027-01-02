"""Signed, expiring session tokens for browser-session restoration.

Streamlit keeps ``st.session_state`` in memory only, so a full page reload or
browser restart logs the student out even though all learning/exam data is
safe server-side. To restore the session without storing passwords, login
issues a short-lived HMAC-signed token that a tiny bridge component keeps in
``localStorage``. On the next visit the token is validated server-side and the
session is restored — no password is ever persisted client-side.

The signing secret lives in ``session_secret.key`` next to ``app.py`` (created
once, never committed — see .gitignore). Losing the file only invalidates
 outstanding tokens; users simply log in again.
"""
import base64
import hashlib
import hmac
import json
import os
import secrets
import time

from utils.config import get_config_value

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_SECRET_PATH = os.path.join(_ROOT, "session_secret.key")
_TOKEN_TTL_SECONDS = 8 * 60 * 60  # 8 hours
_MAX_TOKEN_TTL_SECONDS = 8 * 60 * 60
_SESSION_SECRET_ENV = "LEARNAI_SESSION_SECRET"


def _secret() -> bytes:
    configured = get_config_value(_SESSION_SECRET_ENV, "").strip()
    if len(configured) >= 32:
        return configured.encode("utf-8")
    if get_config_value("LEARNAI_DB_BACKEND", "sqlite").strip().lower() == "postgres":
        raise RuntimeError(
            "LEARNAI_SESSION_SECRET must be configured with at least 32 characters "
            "for PostgreSQL deployments."
        )
    try:
        with open(_SECRET_PATH, "rb") as fh:
            data = fh.read().strip()
        if len(data) >= 32:
            return data
    except OSError:
        pass
    data = secrets.token_hex(32).encode()
    try:
        with open(_SECRET_PATH, "wb") as fh:
            fh.write(data)
    except OSError:
        pass
    return data


def _b64e(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _b64d(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def issue_student_token(student_id: int, ttl: int = _TOKEN_TTL_SECONDS) -> str:
    return issue_portal_token("student", uid=int(student_id), ttl=ttl)


def issue_portal_token(role: str, ttl: int = _TOKEN_TTL_SECONDS, **fields) -> str:
    """Issue a signed restore token for any portal role.

    ``fields`` carries the role subject: ``uid`` (student), ``tid`` (teacher),
    ``pid``/``sid`` (parent + linked student) or ``sess`` (admin session dict,
    itself HMAC-signed and expiring — the token only transports it).
    """
    if role not in ("student", "teacher", "parent", "admin"):
        raise ValueError("Unsupported portal role")
    try:
        requested_ttl = int(ttl)
        ttl_seconds = (
            requested_ttl
            if requested_ttl <= 0
            else min(requested_ttl, _MAX_TOKEN_TTL_SECONDS)
        )
    except (TypeError, ValueError):
        ttl_seconds = _TOKEN_TTL_SECONDS
    now = int(time.time())
    payload = {
        "v": 1,
        "role": role,
        "aud": role,
        "iat": now,
        "jti": secrets.token_hex(16),
        "exp": now + ttl_seconds,
    }
    payload.update(fields)
    body = _b64e(json.dumps(payload, separators=(",", ":")).encode())
    sig = _b64e(hmac.new(_secret(), body.encode(), hashlib.sha256).digest())
    return f"v1.{body}.{sig}"


def validate_portal_token(token) -> dict | None:
    """Return ``{"role", "id", "sid", "sess"}`` for a valid token, else None.

    Tokens without a ``role`` claim are legacy student tokens.
    """
    if not isinstance(token, str) or token.count(".") != 2:
        return None
    _ver, body, sig = token.split(".", 2)
    if _ver != "v1":
        return None
    expected = _b64e(hmac.new(_secret(), body.encode(), hashlib.sha256).digest())
    if not hmac.compare_digest(sig, expected):
        return None
    try:
        payload = json.loads(_b64d(body))
    except (ValueError, json.JSONDecodeError):
        return None
    exp = payload.get("exp")
    if payload.get("v") != 1 or not isinstance(exp, int) or exp <= int(time.time()):
        return None
    role = payload.get("role") or ("student" if isinstance(payload.get("uid"), int) else None)
    if payload.get("aud") is not None and payload.get("aud") != role:
        return None
    if role == "student" and type(payload.get("uid")) is int and payload["uid"] > 0:
        return {"role": "student", "id": payload["uid"], "sid": None, "sess": None}
    if role == "teacher" and type(payload.get("tid")) is int and payload["tid"] > 0:
        return {"role": "teacher", "id": payload["tid"], "sid": None, "sess": None}
    if (role == "parent" and type(payload.get("pid")) is int
            and payload["pid"] > 0 and type(payload.get("sid")) is int
            and payload["sid"] > 0):
        return {"role": "parent", "id": payload["pid"],
                "sid": payload.get("sid"), "sess": None}
    if role == "admin" and isinstance(payload.get("sess"), dict):
        return {"role": "admin", "id": None, "sid": None, "sess": payload["sess"]}
    return None


def validate_student_token(token) -> int | None:
    """Return the student id for a valid, unexpired token, else None."""
    if not isinstance(token, str) or token.count(".") != 2:
        return None
    _ver, body, sig = token.split(".", 2)
    if _ver != "v1":
        return None
    expected = _b64e(hmac.new(_secret(), body.encode(), hashlib.sha256).digest())
    if not hmac.compare_digest(sig, expected):
        return None
    try:
        payload = json.loads(_b64d(body))
    except (ValueError, json.JSONDecodeError):
        return None
    if (payload.get("v") != 1 or type(payload.get("uid")) is not int
            or payload["uid"] <= 0):
        return None
    exp = payload.get("exp")
    if not isinstance(exp, int) or exp <= int(time.time()):
        return None
    if payload.get("role") not in (None, "student"):
        return None
    if payload.get("aud") not in (None, "student"):
        return None
    return payload["uid"]
