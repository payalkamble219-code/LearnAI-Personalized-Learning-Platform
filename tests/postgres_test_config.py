"""Safety guards for PostgreSQL tests.

Live PostgreSQL tests must receive an explicitly named disposable-test
environment variable. URLs targeting common production database names are
rejected before any connection is opened.
"""
from urllib.parse import urlparse


FORBIDDEN_DATABASE_NAMES = {
    "neondb",
    "production",
    "prod",
    "learnai_prod",
}


def disposable_pg_url(env, variable_name: str) -> str:
    url = (env.get(variable_name) or "").strip()
    if not url:
        return ""

    try:
        parsed = urlparse(url)
        database_name = (parsed.path or "").rstrip("/").rsplit("/", 1)[-1].lower()
    except Exception:
        raise RuntimeError(
            f"{variable_name} must contain a valid PostgreSQL connection URL"
        )

    if parsed.scheme not in ("postgres", "postgresql") or not parsed.netloc:
        raise RuntimeError(
            f"{variable_name} must contain a valid PostgreSQL connection URL"
        )

    if database_name in FORBIDDEN_DATABASE_NAMES:
        raise RuntimeError(
            f"{variable_name} points to a forbidden production database name"
        )

    return url
