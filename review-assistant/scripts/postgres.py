"""Opt-in PostgreSQL transport and journal for newly provisioned RA homes."""

import json
import os
from pathlib import Path, PurePosixPath
import subprocess

from journal import MAX_RECEIPT, valid_identity, validate_receipt, verify_connection


def system_directory():
    root = Path(os.environ.get("SystemRoot", ""))
    if not root.is_absolute():
        raise ValueError("Windows SystemRoot must be an absolute path")
    return root / "System32"


def windows_client(variable):
    executable = Path(os.environ.get(variable, ""))
    if not executable.is_absolute() or executable.suffix.lower() != ".exe":
        raise ValueError(f"set {variable} to the full path of the installed Windows executable")
    return str(executable)


def docker_command(distribution):
    if not distribution:
        return [windows_client("RA_DOCKER_EXE")]
    docker = PurePosixPath(os.environ.get("RA_WSL_DOCKER", "/usr/bin/docker"))
    if not docker.is_absolute():
        raise ValueError("set RA_WSL_DOCKER to the full path of Docker inside WSL")
    return [str(system_directory() / "wsl.exe"), "--distribution", distribution, "--exec", str(docker)]


def execute(config, sql, *, phase="operation"):
    connection = config["connection"]
    verify_connection(connection)
    psql_args = ["-X", "-qAt", "-w", "-v", "ON_ERROR_STOP=1", "-f", "-"]
    if "service" in connection:
        command = [windows_client("RA_PSQL_EXE"), *psql_args,
                   "--dbname", "service=" + connection["service"]]
    else:
        command = [*docker_command(connection.get("wsl_distribution")),
                   "exec", "-i", connection["container"], "psql", *psql_args,
                   "--dbname", connection["database"], "--username", connection["user"]]
    failure = f"PostgreSQL {phase} failed"
    try:
        result = subprocess.run(
            command, input=sql, capture_output=True, encoding="utf-8", timeout=35,
            cwd=system_directory(), env=dict(os.environ, PGCONNECT_TIMEOUT="5"),
        )
    except OSError:
        raise ValueError(f"{failure}: client could not start") from None
    except subprocess.TimeoutExpired:
        raise ValueError(f"{failure}: client timed out") from None
    if result.returncode != 0:
        for message in ("use a dedicated portable RA database", "RA journal identity mismatch"):
            if message in result.stderr:
                raise ValueError(message)
        if result.returncode == 2:
            raise ValueError(f"{failure}: check connectivity and authentication (client exit 2)")
        raise ValueError(f"{failure}: check connector settings and database role (client exit {result.returncode})")
    return result.stdout.strip()


def guard(config):
    identity = valid_identity(config["journal_id"])
    return f"""DO $ra$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM ra_portable.journal_identity
        WHERE singleton AND journal_id = '{identity}'::uuid
    ) THEN
        RAISE EXCEPTION 'RA journal identity mismatch';
    END IF;
END $ra$;"""


def initialize_database(config):
    identity = valid_identity(config["journal_id"])
    execute(config, f"""BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '20s';
DO $ra$
BEGIN
    IF to_regnamespace('ra_v1') IS NOT NULL OR to_regnamespace('ra_shadow_v1') IS NOT NULL THEN
        RAISE EXCEPTION 'use a dedicated portable RA database';
    END IF;
END $ra$;
SELECT pg_advisory_xact_lock(873220123);
CREATE SCHEMA IF NOT EXISTS ra_portable;
CREATE TABLE IF NOT EXISTS ra_portable.journal_identity (
    singleton boolean PRIMARY KEY CHECK (singleton),
    journal_id uuid NOT NULL
);
INSERT INTO ra_portable.journal_identity (singleton, journal_id)
VALUES (true, '{identity}'::uuid) ON CONFLICT (singleton) DO NOTHING;
{guard(config)}
CREATE TABLE IF NOT EXISTS ra_portable.receipt (
    source_event_id uuid PRIMARY KEY,
    start_pos bigint NOT NULL UNIQUE CHECK (start_pos >= 0),
    end_pos bigint NOT NULL CHECK (end_pos > start_pos),
    raw bytea NOT NULL CHECK (
        octet_length(raw) = end_pos - start_pos AND octet_length(raw) <= {MAX_RECEIPT}
    )
);
COMMIT;
""", phase="setup")
    # Confirm identity on an independent connection after committing the schema.
    execute(config, f"BEGIN READ ONLY; SET LOCAL statement_timeout = '20s'; {guard(config)} COMMIT;",
            phase="setup readback")


def append_database(config, identity, raw):
    validate_receipt(identity, raw)
    execute(config, f"""BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '15s';
SET LOCAL synchronous_commit = on;
{guard(config)}
LOCK TABLE ra_portable.receipt IN SHARE ROW EXCLUSIVE MODE;
INSERT INTO ra_portable.receipt (source_event_id, start_pos, end_pos, raw)
SELECT '{identity}'::uuid, tail.finish, tail.finish + {len(raw)}, decode('{raw.hex()}', 'hex')
FROM (SELECT COALESCE(max(end_pos), 0) AS finish FROM ra_portable.receipt) tail
WHERE NOT EXISTS (
    SELECT 1 FROM ra_portable.receipt WHERE source_event_id = '{identity}'::uuid
)
ON CONFLICT (source_event_id) DO NOTHING;
COMMIT;
""", phase="receipt write")
    stored = execute(config, f"""BEGIN READ ONLY;
SET LOCAL statement_timeout = '20s';
{guard(config)}
SELECT encode(raw, 'hex') FROM ra_portable.receipt
WHERE source_event_id = '{identity}'::uuid;
COMMIT;
""", phase="receipt readback")
    if stored != raw.hex():
        raise ValueError("committed PostgreSQL receipt does not match the retained event")


def read_database(config):
    output = execute(config, f"""BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;
SET LOCAL statement_timeout = '20s';
{guard(config)}
SELECT COALESCE(json_agg(json_build_array(
    source_event_id, start_pos, end_pos, encode(raw, 'hex')
) ORDER BY start_pos), '[]'::json) FROM ra_portable.receipt;
COMMIT;
""", phase="journal read")
    raw = bytearray()
    for identity, start, end, encoded in json.loads(output):
        payload = bytes.fromhex(encoded)
        validate_receipt(identity, payload)
        if start != len(raw) or end - start != len(payload):
            raise ValueError("noncontiguous PostgreSQL journal ranges")
        raw.extend(payload)
    return bytes(raw)

