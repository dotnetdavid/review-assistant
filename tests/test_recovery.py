import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "review-assistant" / "scripts"))
import journal


class RecoveryTests(unittest.TestCase):
    def test_interrupted_initialization_can_resume_without_losing_state(self):
        with tempfile.TemporaryDirectory(dir=os.environ.get("RA_TEST_ROOT")) as temp:
            home = Path(temp) / "scratch journal"
            original_replace = journal.replace_file

            def interrupt_before_config(path, data, previous):
                if path.name == journal.CONFIG:
                    raise OSError("simulated interruption before config")
                original_replace(path, data, previous)

            with patch.object(journal, "replace_file", side_effect=interrupt_before_config):
                with self.assertRaisesRegex(OSError, "simulated interruption"):
                    journal.initialize(home, "filesystem", None)
            self.assertFalse((home / journal.CONFIG).exists())
            self.assertEqual(journal.initialize(home, "filesystem", None)["backend"], "filesystem")
            self.assertEqual(journal.journal_bytes(home, journal.read_config(home)), journal.HEADER)


    def test_interrupted_view_write_reuses_the_committed_receipt(self):
        with tempfile.TemporaryDirectory(dir=os.environ.get("RA_TEST_ROOT")) as temp:
            home = Path(temp) / "scratch journal"
            journal.initialize(home, "filesystem", None)
            config = journal.read_config(home)
            identity = str(uuid4())
            entry = b"## 2026-01-05 - Example: Retain me\n\n"
            raw = entry + f"<!-- review-assistant:entry source_event_id={identity} -->\n".encode("ascii")
            projections = [
                ("daily/2026-01-05.md", entry, b""),
                ("projects/example.md", entry, b"# Example\n\n"),
            ]
            original_replace = journal.replace_file

            def interrupt_project(path, data, previous):
                if path.name == "example.md":
                    raise OSError("simulated interruption after journal write")
                original_replace(path, data, previous)

            with patch.object(journal, "replace_file", side_effect=interrupt_project):
                with self.assertRaisesRegex(OSError, "simulated interruption"):
                    journal.retain_and_finish(home, config, identity, raw, projections)
            self.assertTrue(journal.pending(home))
            self.assertIn(raw, (home / "journal.md").read_bytes())
            self.assertEqual(journal.finish_pending(home, config), identity)
            self.assertFalse(journal.pending(home))
            self.assertEqual((home / "journal.md").read_bytes().count(raw), 1)
            self.assertEqual((home / "daily/2026-01-05.md").read_bytes().count(entry), 1)
            self.assertEqual((home / "projects/example.md").read_bytes().count(entry), 1)

    def test_live_markdown_residue_is_never_an_automatic_postgres_fallback(self):
        with tempfile.TemporaryDirectory(dir=os.environ.get("RA_TEST_ROOT")) as temp:
            home = Path(temp)
            (home / "journal.md").write_bytes(b"unrelated local text")
            with patch("journal.read_file") as fake:
                with self.assertRaisesRegex(ValueError, "offline"):
                    with patch("postgres.read_database", side_effect=ValueError("offline")):
                        journal.journal_bytes(home, {"backend": "postgres"})
            fake.assert_not_called()


if __name__ == "__main__":
    unittest.main()

