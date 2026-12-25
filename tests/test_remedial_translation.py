import json
import unittest
from unittest.mock import patch

from utils import remedial_translation as translations


class RemedialTranslationTests(unittest.TestCase):
    def setUp(self):
        translations.clear_translation_cache()

    def tearDown(self):
        translations.clear_translation_cache()

    def test_translation_is_cached_and_preserves_code_and_urls(self):
        lesson = {
            "title": "Python loops",
            "content": {
                "sections": [{
                    "type": "example",
                    "text": (
                        "Run `print(value)` now.\n"
                        "```python\nfor item in items:\n    print(item)\n```\n"
                        "See https://example.test/lesson."
                    ),
                }],
                "check": {
                    "prompt": "What does this code display?",
                    "options": [
                        {"id": "a", "text": "The value"},
                        {"id": "b", "text": "print('unchanged')"},
                    ],
                    "correct_answer": "a",
                },
            },
        }

        def translated_response(*, contents, **_kwargs):
            source = json.loads(contents[0]["parts"][0]["text"])
            return json.dumps([f"अनुवाद: {item}" for item in source]), None

        with patch.object(
            translations, "get_config_value", return_value="test-key"
        ), patch.object(
            translations, "call_gemini", side_effect=translated_response
        ) as call:
            hindi, error = translations.translate_remedial_content(
                "lesson-17", lesson, "Hindi"
            )
            again, again_error = translations.translate_remedial_content(
                "lesson-17", lesson, "Hindi"
            )

        self.assertIsNone(error)
        self.assertIsNone(again_error)
        self.assertEqual(call.call_count, 1)
        self.assertEqual(hindi["title"], "अनुवाद: Python loops")
        rendered = hindi["content"]["sections"][0]["text"]
        self.assertIn("`print(value)`", rendered)
        self.assertIn(
            "```python\nfor item in items:\n    print(item)\n```",
            rendered,
        )
        self.assertIn("https://example.test/lesson.", rendered)
        self.assertEqual(
            hindi["content"]["check"]["options"][1]["text"],
            "print('unchanged')",
        )
        self.assertEqual(again, hindi)
        self.assertEqual(lesson["title"], "Python loops")

    def test_content_version_changes_cache_key(self):
        def translated_response(*, contents, **_kwargs):
            source = json.loads(contents[0]["parts"][0]["text"])
            return json.dumps([f"MR {item}" for item in source]), None

        with patch.object(
            translations, "get_config_value", return_value="test-key"
        ), patch.object(
            translations, "call_gemini", side_effect=translated_response
        ) as call:
            translations.translate_remedial_content(
                "lesson-18", {"title": "First"}, "Marathi"
            )
            translations.translate_remedial_content(
                "lesson-18", {"title": "Updated"}, "Marathi"
            )

        self.assertEqual(call.call_count, 2)

    def test_translation_failure_returns_source_content_and_reason(self):
        source = {"title": "Untranslated title"}
        with patch.object(
            translations, "get_config_value", return_value="test-key"
        ), patch.object(
            translations, "call_gemini", return_value=(None, "network")
        ):
            result, error = translations.translate_remedial_content(
                "lesson-19", source, "Hindi"
            )

        self.assertEqual(result, source)
        self.assertIn("network", error)

    def test_english_does_not_call_translation_service(self):
        source = {"title": "English title"}
        with patch.object(translations, "call_gemini") as call:
            result, error = translations.translate_remedial_content(
                "lesson-20", source, "English"
            )

        self.assertEqual(result, source)
        self.assertIsNone(error)
        call.assert_not_called()


if __name__ == "__main__":
    unittest.main()
