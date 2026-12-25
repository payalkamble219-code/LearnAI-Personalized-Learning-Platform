"""Streamlit wrapper for the auth session bridge component.

The component stores the signed session token (see ``utils.session_token``)
in the browser's localStorage and reports it back on each fresh session so
``app.py`` can restore ``st.session_state`` after a reload or restart.
"""
import json

import streamlit.components.v1 as components

_auth_bridge = components.declare_component(
    "auth_bridge",
    path="static/auth_bridge",
)


def auth_bridge_component(key: str, token: str = "", clear: bool = False):
    """Render the invisible bridge; returns ``{"token": str}`` or None."""
    value = _auth_bridge(
        key=key,
        args={"token": token or "", "clear": 1 if clear else 0},
        default=None,
    )
    if value is None:
        return None
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        parsed = value
        for _ in range(3):
            if not isinstance(parsed, str):
                break
            try:
                parsed = json.loads(parsed)
            except ValueError:
                return None
        return parsed if isinstance(parsed, dict) else None
    return None
