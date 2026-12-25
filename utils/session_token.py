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

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_SECRET_PATH = os.path.join(_ROOT, "session_secret.key")
_TOKEN_TTL_SECONDS = 30 * 24 * 60 * 60  # 30 days


def _secret() -> bytes:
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
    payload = {"v": 1, "role": role, "exp": int(time.time()) + int(ttl)}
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
    if payload.get("v") != 1 or int(payload.get("exp", 0)) < time.time():
        return None
    role = payload.get("role") or ("student" if isinstance(payload.get("uid"), int) else None)
    if role == "student" and isinstance(payload.get("uid"), int):
        return {"role": "student", "id": payload["uid"], "sid": None, "sess": None}
    if role == "teacher" and isinstance(payload.get("tid"), int):
        return {"role": "teacher", "id": payload["tid"], "sid": None, "sess": None}
    if role == "parent" and isinstance(payload.get("pid"), int):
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
    if payload.get("v") != 1 or not isinstance(payload.get("uid"), int):
        return None
    if int(payload.get("exp", 0)) < time.time():
        return None
    return payload["uid"]
