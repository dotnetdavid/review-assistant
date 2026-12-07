import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / "review-assistant" / "scripts"
CONTAINER = os.environ.get("RA_TEST_PG_CONTAINER")
DISTRO = os.environ.get("RA_TEST_PG_WSL")

sys.path.insert(0, str(SCRIPTS))
import postgres


class PostgresClientTests(unittest.TestCase):
    def test_uses_absolute_client_paths_for_each_transport(self):
        system_dir = Path(os.environ["SystemRoot"]) / "System32"
        psql = r"C:\Program Files\PostgreSQL\bin\psql.exe"
        docker = r"C:\Program Files\Docker\docker.exe"
        container = {"container": "ra-test", "database": "ra_test", "user": "ra_test"}
        cases = [
            ({"service": "ra-test"}, "RA_PSQL_EXE", psql, [psql]),
            (container, "RA_DOCKER_EXE", docker, [docker, "exec"]),
            ({**container, "wsl_distribution": "Ubuntu"}, "RA_WSL_DOCKER", "/opt/docker/bin/docker",
             [str(system_dir / "wsl.exe"), "--distribution", "Ubuntu", "--exec", "/opt/docker/bin/docker", "exec"]),
        ]
        for connection, variable, path, expected in cases:
            with self.subTest(connection=connection):
                with patch.dict(os.environ, {variable: path}), patch.object(postgres.subprocess, "run") as run:
                    run.return_value.returncode = 0
                    run.return_value.stdout = "ready\n"
                    self.assertEqual(postgres.execute({"connection": connection}, "SELECT 1;"), "ready")
                    self.assertEqual(run.call_args.args[0][:len(expected)], expected)
                    self.assertEqual(Path(run.call_args.kwargs["cwd"]), system_dir)

    def test_rejects_relative_client_path_before_starting_a_process(self):
        with patch.dict(os.environ, {"RA_PSQL_EXE": "psql.exe"}), patch.object(postgres.subprocess, "run") as run:
            with self.assertRaisesRegex(ValueError, "RA_PSQL_EXE"):
                postgres.execute({"connection": {"service": "ra-test"}}, "SELECT 1;")
            run.assert_not_called()

    def test_client_errors_identify_the_phase_without_exposing_command_details(self):
        config = {"connection": {"service": "ra-test"}, "journal_id": "00000000-0000-4000-8000-000000000001"}
        with patch.dict(os.environ, {"RA_PSQL_EXE": r"C:\PostgreSQL\psql.exe"}):
            with patch.object(postgres.subprocess, "run") as run:
                run.side_effect = FileNotFoundError("private launcher detail")
                with self.assertRaisesRegex(ValueError, "^PostgreSQL journal read failed: client could not start$"):
                    postgres.read_database(config)

                run.side_effect = subprocess.TimeoutExpired("private command detail", 35)
                with self.assertRaisesRegex(ValueError, "^PostgreSQL journal read failed: client timed out$"):
                    postgres.read_database(config)

                run.side_effect = None
                run.return_value.returncode = 2
                run.return_value.stderr = "private libpq detail"
                with self.assertRaisesRegex(ValueError, "^PostgreSQL journal read failed: check connectivity and authentication [(]client exit 2[)]$"):
                    postgres.read_database(config)


@unittest.skipUnless(CONTAINER, "a labeled disposable PostgreSQL container is required")
class PostgresIntegrationTests(unittest.TestCase):
    def setUp(self):
        marker = subprocess.run(
            [*postgres.docker_command(DISTRO), "inspect", "--format",
             '{{ index .Config.Labels "org.review-assistant.integration" }}', CONTAINER],
            check=True, capture_output=True, text=True, timeout=20, cwd=postgres.system_directory(),
        ).stdout.strip()
        self.assertEqual(marker, "disposable", "the test requires a dedicated disposable container")
        temp = tempfile.TemporaryDirectory(dir=os.environ.get("RA_TEST_ROOT"))
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name) / "postgres journal"

    def call(self, script, *args, ok=True):
        result = subprocess.run(
            [sys.executable, "-B", str(SCRIPTS / script), "--home", str(self.home), *args],
            capture_output=True, text=True, encoding="utf-8", timeout=45,
        )
        if ok:
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        else:
            self.assertNotEqual(result.returncode, 0, result.stdout)
        return result

    def test_opt_in_postgres_round_trip_with_fresh_reader(self):
        transport = ["--pg-wsl-distribution", DISTRO] if DISTRO else []
        args = ["init", "--backend", "postgres", "--pg-container", CONTAINER,
                "--pg-database", "ra_test", "--pg-user", "ra_test", *transport]
        self.assertEqual(json.loads(self.call("review_assistant.py", *args).stdout)["backend"], "postgres")
        self.call("review_assistant.py", *args)
        self.call("review_assistant.py", "init", ok=False)
        initial = json.loads(self.call("read_journal.py", "--summary").stdout)
        self.assertEqual(initial["headings"], 0)
        outcome = self.call("review_assistant.py", "log", "--project", "Example", "--task-id", "SQL-DEMO",
                            "--decision", "Preserve the header through the release")
        identity = json.loads(outcome.stdout)["source_event_id"]
        read = self.call("read_journal.py", "--match", "SQL-DEMO").stdout
        self.assertIn("Preserve the header through the release", read)
        self.assertIn(identity, read)
        self.assertFalse((self.home / "journal.md").exists())
        self.assertIn("Preserve the header", (self.home / "projects/example.md").read_text(encoding="utf-8"))
        self.assertEqual(json.loads(self.call("read_journal.py", "--summary").stdout)["headings"], 1)


if __name__ == "__main__":
    unittest.main()

