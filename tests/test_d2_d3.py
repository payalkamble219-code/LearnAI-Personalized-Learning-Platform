"""D2 (session restore) and D3 (marks formatting) regression tests."""
import base64
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from utils.session_token import issue_student_token, validate_student_token
from utils.formatting import fmt_marks

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class TestSessionToken(unittest.TestCase):
    """D2: signed expiring tokens behind the auth bridge."""

    def test_token_roundtrip(self):
        self.assertEqual(validate_student_token(issue_student_token(14)), 14)

    def test_token_different_users(self):
        self.assertEqual(validate_student_token(issue_student_token(1)), 1)
        self.assertEqual(validate_student_token(issue_student_token(99)), 99)

    def test_token_tampered_payload_rejected(self):
        token = issue_student_token(14)
        _v, body, sig = token.split(".")
        payload = json.loads(
            base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
        payload["uid"] = 999
        forged = base64.urlsafe_b64encode(
            json.dumps(payload).encode()).rstrip(b"=").decode()
        self.assertIsNone(validate_student_token(f"v1.{forged}.{sig}"))

    def test_token_tampered_signature_rejected(self):
        token = issue_student_token(14)
        self.assertIsNone(validate_student_token(token[:-2] + "xx"))

    def test_token_expired_rejected(self):
        self.assertIsNone(validate_student_token(
            issue_student_token(14, ttl=-10)))

    def test_long_ttl_is_capped_and_roles_are_separated(self):
        from utils.session_token import issue_portal_token, validate_portal_token
        token = issue_student_token(14, ttl=365 * 24 * 60 * 60)
        payload = json.loads(
            base64.urlsafe_b64decode(
                token.split(".")[1] + "=" * (-len(token.split(".")[1]) % 4)
            )
        )
        self.assertLessEqual(payload["exp"] - payload["iat"], 8 * 60 * 60)
        teacher = issue_portal_token("teacher", tid=22)
        self.assertEqual(validate_portal_token(teacher)["role"], "teacher")
        self.assertNotEqual(validate_portal_token(teacher)["role"], "student")

    def test_restore_bridge_uses_session_storage_not_local_storage(self):
        path = os.path.join(_ROOT, "static", "auth_bridge", "index.html")
        with open(path, encoding="utf-8") as fh:
            html = fh.read()
        self.assertIn("sessionStorage", html)
        self.assertIn("localStorage.removeItem", html)

    def test_token_malformed_rejected(self):
        for bad in ("", "abc", "v1.onlybody", "v2.x.y", None, 123, {"a": 1}):
            self.assertIsNone(validate_student_token(bad))

    def test_token_contains_no_password_or_email(self):
        token = issue_student_token(14)
        self.assertNotIn("password", token.lower())
        self.assertNotIn("@", token)

    def test_bridge_component_protocol_static(self):
        path = os.path.join(_ROOT, "static", "auth_bridge", "index.html")
        with open(path, encoding="utf-8") as fh:
            html = fh.read()
        self.assertIn("isStreamlitMessage", html)
        self.assertIn("streamlit:componentReady", html)
        self.assertIn("streamlit:setComponentValue", html)
        self.assertIn("learnai_session_token", html)

    def test_app_wires_bridge_before_auth_gate(self):
        with open(os.path.join(_ROOT, "app.py"), encoding="utf-8") as fh:
            app_py = fh.read()
        bridge_pos = app_py.index("auth_bridge_component(")
        gate_pos = app_py.index(
            'if not st.session_state["logged_in"]:', bridge_pos)
        self.assertLess(bridge_pos, gate_pos)
        self.assertIn("validate_portal_token", app_py)

    def test_login_issues_token_and_logout_clears_bridge(self):
        with open(os.path.join(_ROOT, "views", "login.py"),
                  encoding="utf-8") as fh:
            login_py = fh.read()
        self.assertGreaterEqual(login_py.count("issue_student_token"), 2)
        with open(os.path.join(_ROOT, "views", "profile.py"),
                  encoding="utf-8") as fh:
            profile_py = fh.read()
        self.assertIn("_auth_bridge_clear", profile_py)
        with open(os.path.join(_ROOT, "utils", "ui_theme.py"),
                  encoding="utf-8") as fh:
            theme_py = fh.read()
        self.assertIn("_auth_bridge_clear", theme_py)


class TestFmtMarks(unittest.TestCase):
    """D3: whole marks render without trailing '.0'; fractions preserved."""

    def test_fmt_marks(self):
        cases = [
            (10.0, "10"), (10, "10"), ("10.0", "10"),
            (7.5, "7.5"), (0.5, "0.5"), (2.25, "2.25"),
            (0, "0"), (0.0, "0"), (None, "0"), ("abc", "abc"),
        ]
        for value, expected in cases:
            with self.subTest(value=value):
                self.assertEqual(fmt_marks(value), expected)


if __name__ == "__main__":
    unittest.main()
