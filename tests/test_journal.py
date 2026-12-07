import hashlib
import json
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / "review-assistant" / "scripts"
SAMPLE = "Keep the report_date header through the next release"


class JournalCliTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="portable-ra-test-", dir=os.environ.get("RA_TEST_ROOT"))
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.home = self.root / "journal home"
        self.env = dict(os.environ, RA_HOME=str(self.home), PGSERVICE="missing-test-service")

    def call(self, script, *args, ok=True):
        result = subprocess.run(
            [sys.executable, "-B", str(SCRIPTS / script), *args],
            env=self.env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=20,
        )
        if ok:
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        else:
            self.assertNotEqual(result.returncode, 0, result.stdout)
        return result

    def init(self):
        return self.call("review_assistant.py", "init")

    def log(self, *extra):
        return self.call(
            "review_assistant.py", "log", "--project", "Example",
            "--task-id", "CSV-DEMO", "--task-title", "CSV encoding decision",
            "--decision", SAMPLE, "--open-loop", "Check the overnight import",
            *extra,
        )

    def test_filesystem_default_works_in_two_fresh_processes(self):
        config = json.loads(self.init().stdout)
        self.assertEqual(config["backend"], "filesystem")
        self.log()
        receipt = self.call("read_journal.py", "--match", "CSV-DEMO").stdout
        self.assertIn(SAMPLE, receipt)
        self.assertIn("Check the overnight import", receipt)
        self.assertIn("source_event_id=", receipt)
        self.assertIn(SAMPLE, (self.home / "projects" / "example.md").read_text(encoding="utf-8"))
        daily = list((self.home / "daily").glob("*.md"))
        self.assertEqual(len(daily), 1)
        self.assertIn(SAMPLE, daily[0].read_text(encoding="utf-8"))
        meta = json.loads(self.call("read_journal.py", "--match", "CSV-DEMO", "--summary").stdout)
        self.assertEqual(meta["headings"], 1)
        self.assertEqual(meta["source"], "filesystem")

    def test_task_history_includes_older_tasks_unless_recent_is_explicit(self):
        self.init()
        with (self.home / "journal.md").open("ab") as journal:
            journal.write(b"## 2026-01-01 Early task\nTask ID: EARLY\n\n")
            journal.write(b"## 2026-01-01 First occurrence\nTask ID: REPEATED\n\n")
            journal.write(b"## 2026-01-02 Later occurrence\nTask ID: REPEATED\n\n" * 25)

        history = json.loads(self.call("read_journal.py", "--task-history").stdout)
        self.assertEqual(history["earliest_by_task_id"], {"EARLY": "2026-01-01", "REPEATED": "2026-01-01"})

        recent = json.loads(self.call("read_journal.py", "--task-history", "--recent", "1").stdout)
        self.assertEqual(recent["earliest_by_task_id"], {"REPEATED": "2026-01-01"})

    def test_summary_counts_all_receipts_unless_recent_is_explicit(self):
        self.init()
        with (self.home / "journal.md").open("ab") as journal:
            journal.write(b"## 2026-01-01 Sample receipt\nTask ID: SAMPLE\n\n" * 26)

        self.assertEqual(json.loads(self.call("read_journal.py", "--summary").stdout)["headings"], 26)
        limited = self.call("read_journal.py", "--summary", "--recent", "3")
        self.assertEqual(json.loads(limited.stdout)["headings"], 3)

    def test_project_views_separate_names_that_share_a_slug(self):
        self.init()
        projects = ["API QA", "API-QA", "東京", "大阪", "API-QA"]
        for project in projects:
            self.call("review_assistant.py", "log", "--project", project, "--decision", SAMPLE)

        views = {}
        for path in (self.home / "projects").glob("*.md"):
            title, *lines = path.read_text(encoding="utf-8").splitlines()
            self.assertNotIn(title, views)
            views[title] = [line for line in lines if line.startswith("Project: ")]

        self.assertEqual(views, {
            "# API QA": ["Project: API QA"],
            "# API-QA": ["Project: API-QA"] * 2,
            "# 東京": ["Project: 東京"],
            "# 大阪": ["Project: 大阪"],
        })
        self.assertIn("# API QA", (self.home / "projects" / "api-qa.md").read_text(encoding="utf-8"))

    def test_project_view_stays_in_use_after_the_other_view_is_archived(self):
        self.init()
        for project in ("API QA", "API-QA"):
            self.call("review_assistant.py", "log", "--project", project, "--decision", SAMPLE)

        projects = self.home / "projects"
        base_view = projects / "api-qa.md"
        collision_view, = projects.glob("api-qa-*.md")
        base_view.rename(self.root / "archived-api-qa.md")

        self.call("review_assistant.py", "log", "--project", "API-QA", "--decision", SAMPLE)
        self.assertFalse(base_view.exists())
        self.assertEqual(collision_view.read_text(encoding="utf-8").count("Project: API-QA"), 2)

    def test_first_use_does_not_overwrite_existing_folder_or_silently_initialize(self):
        self.call("review_assistant.py", "log", "--decision", SAMPLE, ok=False)
        self.assertFalse(self.home.exists())
        self.home.mkdir()
        original = self.home / "journal.md"
        original.write_text("existing local notes", encoding="utf-8")
        self.call("review_assistant.py", "init", ok=False)
        self.assertEqual(original.read_text(encoding="utf-8"), "existing local notes")
        self.call("review_assistant.py", "log", "--decision", SAMPLE, ok=False)
        self.assertEqual({p.name for p in self.home.iterdir()}, {"journal.md"})

    def test_plans_and_backlog_write_without_direct_journal_replace(self):
        self.init()
        content = self.root / "content.md"
        content.write_text("A practical plan\n", encoding="utf-8")
        rest = ("--content-file", str(content))
        plan = "daily/2026-01-05-plan.md"
        self.call("review_assistant.py", "write", "--path", plan, "--operation", "create", *rest)
        before = hashlib.sha256((self.home / plan).read_bytes()).hexdigest()
        content.write_text("## Adjustments\nProtect time for the CSV check.\n", encoding="utf-8")
        self.call("review_assistant.py", "write", "--path", plan, "--operation", "append",
                  "--expected-sha256", before, *rest)
        self.assertEqual(
            (self.home / plan).read_text(encoding="utf-8"),
            "A practical plan\n## Adjustments\nProtect time for the CSV check.\n",
        )
        self.call("review_assistant.py", "write", "--path", plan, "--operation", "append",
                  "--expected-sha256", before, *rest, ok=False)
        for path in ("../outside.md", "journal.md", "projects/example.md", ".ra-config.json"):
            self.call("review_assistant.py", "write", "--path", path, "--operation", "create", *rest, ok=False)

    def test_two_overlapping_writers_keep_both_receipts(self):
        self.init()
        with ThreadPoolExecutor(max_workers=2) as writers:
            a = writers.submit(self.call, "review_assistant.py", "log", "--project", "Example",
                               "--task-id", "FIRST", "--decision", "First sample decision")
            b = writers.submit(self.call, "review_assistant.py", "log", "--project", "Example",
                               "--task-id", "SECOND", "--decision", "Second sample decision")
            a.result()
            b.result()
        raw = self.call("read_journal.py", "--all").stdout
        self.assertEqual(raw.count("First sample decision"), 1)
        self.assertEqual(raw.count("Second sample decision"), 1)
        self.assertEqual(raw.count("source_event_id="), 2)

    def test_explicit_postgres_selection_requires_a_connector(self):
        self.call("review_assistant.py", "init", "--backend", "postgres", ok=False)
        self.assertFalse((self.home / "journal.md").exists())
        self.assertFalse((self.home / ".ra-config.json").exists())

    def test_configured_backend_does_not_silently_fall_back(self):
        self.init()
        path = self.home / ".ra-config.json"
        value = json.loads(path.read_text(encoding="utf-8"))
        value["backend"] = "unknown"
        path.write_text(json.dumps(value), encoding="utf-8")
        self.call("read_journal.py", "--all", ok=False)

    def test_manually_captured_follow_up_preserves_project_and_identity(self):
        self.init()
        self.call("review_assistant.py", "log", "--project", "Personal",
                  "--task-title", "A follow-up to collect later", "--open-loop", "Book a service appointment")
        self.log()
        got = self.call("read_journal.py", "--match", "service appointment").stdout
        self.assertIn("Project: Personal", got)
        self.assertNotIn("CSV-DEMO", got)


if __name__ == "__main__":
    unittest.main()
