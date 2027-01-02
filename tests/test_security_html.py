import unittest
from html import escape


class SecurityHtmlTests(unittest.TestCase):
    def test_html_escape_neutralizes_parent_note_payload(self):
        payload = '<img src=x onerror="alert(1)">'
        rendered = escape(payload)
        self.assertNotIn("<img", rendered)
        self.assertIn("&lt;img", rendered)

    def test_html_escape_neutralizes_student_name_and_tutor_payload(self):
        for payload in (
            '<script>alert(1)</script>',
            '<svg onload="alert(1)">',
        ):
            rendered = escape(payload)
            self.assertNotIn("<", rendered)
            self.assertNotIn(">", rendered)

    def test_dashboard_and_parent_portal_use_escape_for_html(self):
        import os

        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        for relative in ("views/dashboard.py", "views/parent_portal.py"):
            with open(os.path.join(root, relative), encoding="utf-8") as fh:
                source = fh.read()
            self.assertIn("from html import escape as _html_escape", source)
            self.assertIn("_html_escape(", source)
