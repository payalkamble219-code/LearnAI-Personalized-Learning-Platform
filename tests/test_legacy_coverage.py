import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import database.data as db
from database.lesson_content import LESSON_CONTENT


class LegacyCoverageTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(prefix="learnai-legacy-", ignore_cleanup_errors=True)
        self.patch_db = patch.object(db, "DB_PATH", str(Path(self.temp_dir.name) / "test.db"))
        self.patch_db.start()
        db.create_tables()

    def tearDown(self):
        self.patch_db.stop()
        self.temp_dir.cleanup()

    def test_all_legacy_module_mapping_has_central_lesson_content(self):
        slugs = {
            "python-for-ai",
            "machine-learning-core",
            "deep-learning-architectures",
            "generative-ai-llms",
            "computer-vision-pytorch",
            "mlops-production-pipelines",
        }
        self.assertTrue(slugs.issubset(set(LESSON_CONTENT)))
        for slug in slugs:
            self.assertEqual(set(LESSON_CONTENT[slug]), set(range(1, 6)))
