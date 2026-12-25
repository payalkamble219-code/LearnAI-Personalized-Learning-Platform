import os
import sqlite3
import tempfile
import unittest
import importlib.util
import subprocess
from unittest.mock import patch
from pathlib import Path


SCRIPT_PATH = (
    Path(__file__).resolve().parents[1]
    / "scripts"
    / "migrate_final_exam_phase1_phase2_isolated.py"
)
SPEC = importlib.util.spec_from_file_location(
    "learnai_isolated_migration",
    SCRIPT_PATH,
)
migration = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(migration)


class MigrationTargetSafetyTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(
            prefix="learnai-migration-safety-",
            ignore_cleanup_errors=True,
        )
        self.root = Path(self.temp_dir.name)
        self.live = self.root / "learning_platform.db"
        self.isolated = self.root / "backups" / "isolated.db"
        self.isolated.parent.mkdir(parents=True)

        for path in (self.live, self.isolated):
            conn = sqlite3.connect(str(path))
            conn.execute("CREATE TABLE IF NOT EXISTS safety_marker (id INTEGER)")
            conn.commit()
            conn.close()

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_exact_isolated_target_is_accepted(self):
        migration.verify_safe_target(
            self.isolated,
            self.live,
            self.isolated,
        )

    def test_live_database_is_rejected(self):
        with self.assertRaises(migration.MigrationError):
            migration.verify_safe_target(
                self.live,
                self.live,
                self.isolated,
            )

    def test_wrong_database_is_rejected(self):
        wrong = self.root / "other.db"
        conn = sqlite3.connect(str(wrong))
        conn.execute("CREATE TABLE IF NOT EXISTS safety_marker (id INTEGER)")
        conn.commit()
        conn.close()

        with self.assertRaises(migration.MigrationError):
            migration.verify_safe_target(
                wrong,
                self.live,
                self.isolated,
            )

    def test_symlink_to_live_is_rejected(self):
        alias = self.root / "isolated-symlink.db"
        try:
            alias.symlink_to(self.live)
        except (OSError, NotImplementedError):
            self.skipTest("Symlink creation is unavailable")

        with self.assertRaises(migration.MigrationError):
            migration.verify_safe_target(
                alias,
                self.live,
                self.isolated,
            )

    def test_hard_link_to_live_is_rejected(self):
        alias = self.root / "isolated-hardlink.db"
        try:
            os.link(str(self.live), str(alias))
        except (OSError, NotImplementedError):
            self.skipTest("Hard-link creation is unavailable")

        with self.assertRaises(migration.MigrationError):
            migration.verify_safe_target(
                alias,
                self.live,
                self.isolated,
            )

    def test_hard_link_at_exact_isolated_path_is_rejected(self):
        try:
            self.isolated.unlink()
            os.link(str(self.live), str(self.isolated))
        except (OSError, NotImplementedError):
            self.skipTest("Hard-link creation is unavailable")

        with self.assertRaises(migration.MigrationError):
            migration.verify_safe_target(
                self.isolated,
                self.live,
                self.isolated,
            )

    def test_junction_parent_is_rejected(self):
        if os.name != "nt":
            self.skipTest("Windows junction test requires Windows")

        real_dir = self.root / "real-backups"
        real_dir.mkdir()
        junction_dir = self.root / "junction-backups"
        result = subprocess.run(
            [
                "cmd.exe",
                "/d",
                "/c",
                "mklink",
                "/J",
                str(junction_dir),
                str(real_dir),
            ],
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            self.skipTest("Windows junction creation is unavailable")

        try:
            junction_target = junction_dir / "isolated.db"
            conn = sqlite3.connect(str(junction_target))
            conn.execute("CREATE TABLE IF NOT EXISTS safety_marker (id INTEGER)")
            conn.commit()
            conn.close()

            with self.assertRaises(migration.MigrationError):
                migration.verify_safe_target(
                    junction_target,
                    self.live,
                    junction_target,
                )
        finally:
            if junction_dir.is_symlink():
                junction_dir.rmdir()

    def test_relative_target_resolves_from_project_root(self):
        original_root = migration.PROJECT_ROOT
        try:
            migration.PROJECT_ROOT = self.root
            resolved = migration.resolve_target_argument(
                "backups/isolated.db"
            )
            self.assertEqual(resolved, self.isolated.resolve())
        finally:
            migration.PROJECT_ROOT = original_root

    def test_relative_live_target_is_rejected_from_project_root(self):
        original_root = migration.PROJECT_ROOT
        try:
            migration.PROJECT_ROOT = self.root
            target = migration.resolve_target_argument(
                "learning_platform.db"
            )
            with self.assertRaises(migration.MigrationError):
                migration.verify_safe_target(
                    target,
                    self.live,
                    self.isolated,
                )
        finally:
            migration.PROJECT_ROOT = original_root

    def test_windows_physical_identity_matches_hard_link(self):
        if os.name != "nt":
            self.skipTest("Windows physical identity API is unavailable")

        alias = self.root / "isolated-hardlink.db"
        try:
            os.link(str(self.live), str(alias))
        except (OSError, NotImplementedError):
            self.skipTest("Hard-link creation is unavailable")

        live_identity = migration.windows_physical_identity(self.live)
        alias_identity = migration.windows_physical_identity(alias)
        self.assertIsNotNone(live_identity)
        self.assertEqual(live_identity, alias_identity)

    def test_missing_physical_identity_fails_closed(self):
        with patch.object(
            migration,
            "windows_physical_identity",
            return_value=None,
        ):
            with self.assertRaises(migration.MigrationError):
                migration.verify_safe_target(
                    self.isolated,
                    self.live,
                    self.isolated,
                )


if __name__ == "__main__":
    unittest.main()
