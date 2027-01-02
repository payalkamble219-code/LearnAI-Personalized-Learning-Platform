import os
import tempfile
import unittest
from unittest.mock import patch

from utils import deployment_checks


class DeploymentConfigTests(unittest.TestCase):
    def test_sqlite_deployment_needs_no_postgres_secrets(self):
        with patch.dict(os.environ, {"LEARNAI_DB_BACKEND": "sqlite"}, clear=False):
            self.assertEqual(deployment_checks.validate_deployment_config(), [])

    def test_postgres_requires_database_url(self):
        env = dict(os.environ)
        env["LEARNAI_DB_BACKEND"] = "postgres"
        env.pop("DATABASE_URL", None)
        with patch.dict(os.environ, env, clear=True):
            with self.assertRaisesRegex(RuntimeError, "DATABASE_URL"):
                deployment_checks.validate_deployment_config()

    def test_postgres_requires_long_session_secret(self):
        env = dict(os.environ)
        env["LEARNAI_DB_BACKEND"] = "postgres"
        env["DATABASE_URL"] = "postgresql://test-user:test-pass@host/disposable-db"
        env["LEARNAI_SESSION_SECRET"] = "short"
        with patch.dict(os.environ, env, clear=True):
            with self.assertRaisesRegex(RuntimeError, "LEARNAI_SESSION_SECRET"):
                deployment_checks.validate_deployment_config()

    def test_valid_postgres_config_passes_without_connecting(self):
        env = dict(os.environ)
        env["LEARNAI_DB_BACKEND"] = "postgres"
        env["DATABASE_URL"] = "postgresql://test-user:test-pass@host/disposable-db"
        env["LEARNAI_SESSION_SECRET"] = "x" * 32
        with patch.dict(os.environ, env, clear=True):
            self.assertEqual(deployment_checks.validate_deployment_config(), [])

    def test_mobile_responsiveness_rule_exists(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(root, "utils", "ui_theme.py"), encoding="utf-8") as fh:
            css = fh.read()
        self.assertIn("@media (max-width: 640px)", css)
        self.assertIn("overflow-x: auto", css)

    def test_deployment_files_document_required_neon_secrets(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(root, ".env.example"), encoding="utf-8") as fh:
            env_example = fh.read()
        with open(os.path.join(root, "README.md"), encoding="utf-8") as fh:
            readme = fh.read()
        for name in (
            "LEARNAI_DB_BACKEND",
            "DATABASE_URL",
            "LEARNAI_SESSION_SECRET",
        ):
            self.assertIn(name, env_example)
            self.assertIn(name, readme)
