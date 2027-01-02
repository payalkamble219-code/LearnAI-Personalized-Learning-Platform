"""Safe startup validation for public deployment configuration."""
from urllib.parse import urlparse

from utils.config import get_config_value


def validate_deployment_config() -> list[str]:
    """Validate PostgreSQL and session settings without opening any database."""
    warnings = []
    backend = get_config_value("LEARNAI_DB_BACKEND", "sqlite").strip().lower()
    if backend != "postgres":
        return warnings

    database_url = get_config_value("DATABASE_URL", "").strip()
    if not database_url:
        raise RuntimeError(
            "PostgreSQL deployment requires DATABASE_URL in environment or Streamlit secrets."
        )
    parsed = urlparse(database_url)
    if parsed.scheme not in ("postgres", "postgresql") or not parsed.netloc:
        raise RuntimeError("DATABASE_URL is not a valid PostgreSQL connection URL.")

    secret = get_config_value("LEARNAI_SESSION_SECRET", "").strip()
    if len(secret) < 32:
        raise RuntimeError(
            "PostgreSQL deployments require LEARNAI_SESSION_SECRET with at least "
            "32 characters."
        )
    return warnings
