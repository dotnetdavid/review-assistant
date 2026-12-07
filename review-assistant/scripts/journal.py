"""Shared configuration, receipt storage, and recovery for a portable RA home."""

import hashlib
import json
import os
from pathlib import Path
import re
from uuid import UUID, uuid4

from file_store import _windows_transaction_lock, _windows_validate_path, read_file, replace_file


CONFIG = ".ra-config.json"
INITIALIZING = ".ra-init.json"
PENDING = ".ra-pending.json"
HEADER = b"# Review Assistant Journal\n\nAppend-only work log for meaningful sessions.\n\n"
JOURNAL = "journal.md"
MAX_RECEIPT = 1024 * 1024
DAILY = re.compile(r"daily/\d{4}-\d{2}-\d{2}\.md")
PROJECT = re.compile(r"projects/[a-z0-9-]+\.md")
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}")


def add_home_argument(parser):
    parser.add_argument("--home", type=Path, help="Journal directory (default: RA_HOME or ~/Review Assistant)")


def journal_home(explicit):
    if os.name != "nt":
        raise ValueError("this release uses the native Windows filesystem helper")
    home = explicit or Path(os.environ.get("RA_HOME") or Path.home() / "Review Assistant")
    return _windows_validate_path(home.expanduser().absolute(), directory=True)


def digest(data):
    return hashlib.sha256(data).hexdigest() if data is not None else None


def json_bytes(value):
    return (json.dumps(value, sort_keys=True, ensure_ascii=True) + "\n").encode("ascii")


def valid_identity(value):
    if type(value) is not str or str(UUID(value)) != value:
        raise ValueError("invalid receipt or journal identity")
    return value


def verify_connection(connection):
    if not isinstance(connection, dict):
        raise ValueError("PostgreSQL requires a service or container connector")
    keys = set(connection)
    if keys != {"service"} and keys not in (
        {"container", "database", "user"},
        {"container", "database", "user", "wsl_distribution"},
    ):
        raise ValueError("provide one service or a container, database, and user")
    for value in connection.values():
        if type(value) is not str or not NAME.fullmatch(value):
            raise ValueError("invalid PostgreSQL connector name")


def read_config(home):
    raw = read_file(home / CONFIG)
    if raw is None:
        raise ValueError("journal is uninitialized; run init for this home")
    return decode_config(raw)


def decode_config(raw):
    config = json.loads(raw)
    if (not isinstance(config, dict) or type(config.get("version")) is not int
            or config["version"] != 1):
        raise ValueError("unsupported Review Assistant configuration")
    keys = set(config)
    if config.get("backend") == "filesystem" and keys == {"version", "backend"}:
        return config
    if (config.get("backend") == "postgres"
            and keys == {"version", "backend", "journal_id", "connection"}):
        valid_identity(config["journal_id"])
        verify_connection(config["connection"])
        return config
    raise ValueError("invalid Review Assistant storage configuration")


def initialize(home, backend, connection):
    if backend == "postgres":
        verify_connection(connection)
    elif connection:
        raise ValueError("connector options require --backend postgres")

    home.mkdir(parents=True, exist_ok=True)
    if not any(os.path.lexists(home / name) for name in (CONFIG, INITIALIZING)) and any(
        child.name != ".ra.lock" for child in home.iterdir()
    ):
        raise ValueError("choose a new or empty journal home")

    with _windows_transaction_lock(home):
        staged_path = home / INITIALIZING
        staged = read_file(staged_path)
        configured = read_file(home / CONFIG)
        if configured is not None:
            config = decode_config(configured)
            check_init_options(config, backend, connection)
            journal_bytes(home, config)
            if staged == configured:
                staged_path.unlink()
            return {"backend": backend, "home": str(home)}

        if staged is None:
            if any(child.name != ".ra.lock" for child in home.iterdir()):
                raise ValueError("choose a new or empty journal home")
            config = {"version": 1, "backend": backend}
            if backend == "postgres":
                config.update(connection=connection, journal_id=str(uuid4()))
            staged = json_bytes(config)
            replace_file(staged_path, staged, None)
        else:
            config = decode_config(staged)
            check_init_options(config, backend, connection)

        for name in ("daily", "weekly", "projects", "backlog"):
            _windows_validate_path(home / name, directory=True).mkdir(exist_ok=True)
        seeds = [
            ("backlog/backlog.md", b"# Backlog\n"),
            ("backlog/journal.md", b"# Backlog journal\n"),
        ]
        if backend == "filesystem":
            seeds.append((JOURNAL, HEADER))
        for relative, initial in seeds:
            path = home / relative
            original = read_file(path)
            if original is None:
                replace_file(path, initial, None)
            elif original != initial:
                raise ValueError(f"file changed during initialization: {relative}")
        if backend == "postgres":
            from postgres import initialize_database
            initialize_database(config)
        replace_file(home / CONFIG, staged, None)
        staged_path.unlink()
    return {"backend": backend, "home": str(home)}


def check_init_options(config, backend, connection):
    if config["backend"] != backend or config.get("connection") != connection:
        raise ValueError("use a different home to initialize another storage backend")


def journal_bytes(home, config):
    if config["backend"] == "filesystem":
        raw = read_file(home / JOURNAL)
        if raw is None:
            raise ValueError("the initialized Markdown journal is missing")
        return raw
    from postgres import read_database
    return HEADER + read_database(config)


def validate_receipt(identity, raw):
    valid_identity(identity)
    marker = f"<!-- review-assistant:entry source_event_id={identity} -->\n".encode("ascii")
    if len(raw) > MAX_RECEIPT or not raw.endswith(marker) or raw.count(marker) != 1:
        raise ValueError("invalid receipt bytes")
    raw.decode("utf-8")


def plan_append(home, relative, block, initial=b""):
    original = read_file(home / relative)
    prefix = original if original is not None else initial
    separator = b"\n" if prefix and not prefix.endswith(b"\n") else b""
    delta = (initial if original is None else b"") + separator + block
    return {
        "path": relative, "before": digest(original),
        "after": digest((original or b"") + delta), "delta": delta.hex(),
    }


def pending(home):
    return os.path.lexists(home / PENDING)


def retain_and_finish(home, config, identity, raw, projections):
    if pending(home):
        raise ValueError("recover the pending receipt before logging another")
    validate_receipt(identity, raw)
    rows = [plan_append(home, *projection) for projection in projections]
    if config["backend"] == "filesystem":
        if read_file(home / JOURNAL) is None:
            raise ValueError("the initialized Markdown journal is missing")
        rows.insert(0, plan_append(home, JOURNAL, raw))
    intent = {"config": digest(json_bytes(config)), "identity": identity,
              "raw": raw.hex(), "rows": rows}
    replace_file(home / PENDING, json_bytes(intent), None)
    return finish_pending(home, config)


def finish_pending(home, config):
    stored = read_file(home / PENDING)
    if stored is None:
        raise ValueError("no pending receipt to recover")
    intent = json.loads(stored)
    if set(intent) != {"config", "identity", "raw", "rows"}:
        raise ValueError("invalid recovery intent")
    if intent["config"] != digest(json_bytes(config)):
        raise ValueError("journal configuration changed since the receipt was retained")

    identity, raw = intent["identity"], bytes.fromhex(intent["raw"])
    validate_receipt(identity, raw)
    rows = intent["rows"]
    file_backend = config["backend"] == "filesystem"
    if len(rows) != (3 if file_backend else 2):
        raise ValueError("invalid recovery plan")
    for row in rows:
        if set(row) != {"path", "before", "after", "delta"}:
            raise ValueError("invalid recovery plan")
    if (file_backend and rows[0]["path"] != JOURNAL
            or not DAILY.fullmatch(rows[-2]["path"]) or not PROJECT.fullmatch(rows[-1]["path"])):
        raise ValueError("invalid recovery target")

    replacements = []
    for row in rows:
        path = home / row["path"]
        current = read_file(path)
        if digest(current) == row["after"]:
            continue
        if digest(current) != row["before"]:
            raise ValueError(f"file changed since capture was planned: {row['path']}")
        expected = (current or b"") + bytes.fromhex(row["delta"])
        if digest(expected) != row["after"]:
            raise ValueError("recovery bytes do not match the retained digest")
        replacements.append((path, expected, current))

    if not file_backend:
        from postgres import append_database
        append_database(config, identity, raw)
    for path, expected, original in replacements:
        replace_file(path, expected, original)
    (home / PENDING).unlink()
    return identity

