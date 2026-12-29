"""Client-key extraction for public-endpoint rate limiting.

Streamlit Cloud does not expose a trustworthy per-user identity. We hash the
forwarded client IP when present so raw IPs are never stored, and fall back
to a shared "anonymous" bucket otherwise. This is a best-effort throttle
key only — see cert_verify_* docs in database.data for limitations.
"""
import hashlib

import streamlit as st


def verification_client_key() -> str:
    """Return a stable, non-PII throttle key for the current client."""
    try:
        headers = getattr(st.context, "headers", None) or {}
        forwarded = (
            headers.get("x-forwarded-for")
            or headers.get("x-real-ip")
            or ""
        )
        ip = forwarded.split(",")[0].strip()
        if ip:
            return "ip:" + hashlib.sha256(ip.encode()).hexdigest()[:16]
    except Exception:
        pass
    return "anonymous"
