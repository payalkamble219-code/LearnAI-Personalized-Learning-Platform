import os
from pathlib import Path

import streamlit as st
from streamlit.errors import StreamlitSecretNotFoundError


def _load_local_env() -> None:
    env_file = Path(__file__).resolve().parent.parent / ".env"
    if not env_file.is_file():
        return

    with env_file.open(encoding="utf-8") as file:
        for line in file:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue

            name, value = line.split("=", 1)
            name = name.strip()
            value = value.strip()
            if value[:1] == value[-1:] and value[:1] in ("'", '"'):
                value = value[1:-1]
            if name and name not in os.environ:
                os.environ[name] = value


_load_local_env()


def get_config_value(name: str, default: str = "") -> str:
    """Read a setting from the environment, then Streamlit secrets."""
    value = os.environ.get(name)
    if value and value.strip():
        return value

    try:
        secret_value = st.secrets.get(name)
    except StreamlitSecretNotFoundError:
        return default

    return str(secret_value) if secret_value is not None else default
