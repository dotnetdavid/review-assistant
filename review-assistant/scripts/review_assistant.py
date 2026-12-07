"""Initialize an RA home, log receipts, and save planning artifacts."""

import argparse
from datetime import datetime
import json
from pathlib import Path
import re
import stat
import sys
from uuid import uuid4

from file_store import _windows_transaction_lock, read_file, replace_file
from journal import add_home_argument, digest, finish_pending, initialize, journal_home, pending
from journal import read_config, retain_and_finish


JOURNAL_FIELDS = {
    "worked_on": "Worked on", "outcome": "Outcome", "mood": "Mood / energy",
}
RECEIPT_LISTS = {
    "decision": "Decisions", "action": "Actions / tasks", "commitment": "Commitments",
    "open_loop": "Open loops", "signal": "Signals",
}
DAILY_ARTIFACT = re.compile(r"daily/\d{4}-\d{2}-\d{2}-(plan|review)\.md")
WEEKLY_ARTIFACT = re.compile(r"weekly/[a-zA-Z0-9][a-zA-Z0-9_-]*\.md")
OTHER_ARTIFACTS = {"backlog/backlog.md", "backlog/journal.md", "patterns.md"}


def one_line(value, fallback=""):
    return " ".join((value or "").splitlines()).strip() or fallback


def project_file(home, project):
    slug = re.sub(r"[^a-z0-9]+", "-", project.lower()).strip("-") or "unknown"
    if len(slug) > 80 or re.fullmatch(r"(con|prn|aux|nul|com[1-9]|lpt[1-9])", slug):
        slug = slug[:64] + "-" + digest(project.encode("utf-8"))[:12]
    project_key = project.casefold()
    suffix = digest(project_key.encode("utf-8"))[:12]
    vacant = None
    for name in (slug, f"{slug[:64]}-{suffix}"):
        relative = f"projects/{name}.md"
        existing = read_file(home / relative)
        if existing is None:
            vacant = vacant or relative
            continue
        heading = existing.partition(b"\n")[0].rstrip(b"\r").decode("utf-8", errors="replace")
        if heading.casefold() == f"# {project_key}":
            return relative
    if vacant is not None:
        return vacant
    raise ValueError("both project view filenames already belong to other projects")


def receipt(home, args, now, identity):
    project = one_line(args.project, "Unspecified")
    title = one_line(args.task_title, one_line(args.worked_on, "Work session"))
    stamp = now.strftime("%Y-%m-%d %H:%M:%S %z")
    lines = [f"## {stamp} - {project}: {title}", f"Project: {project}"]
    for name, label in {
        "task_id": "Task ID", "workspace": "Workspace", "branch": "Branch",
        "mode": "Mode", **JOURNAL_FIELDS,
    }.items():
        if value := one_line(getattr(args, name)):
            lines.append(f"{label}: {value}")
    for name, label in RECEIPT_LISTS.items():
        values = [text for value in getattr(args, name) if (text := one_line(value))]
        if values:
            lines.append(f"{label}:")
            lines.extend(f"- {value}" for value in values)
    if note := one_line(args.review_note):
        lines.append(f"Review-partner note: {note}")
    if len(lines) == 2:
        raise ValueError("include at least one fact to capture")
    text = ("\n".join(lines) + "\n\n").encode("utf-8")
    raw = text + f"<!-- review-assistant:entry source_event_id={identity} -->\n".encode("ascii")
    projections = [
        (f"daily/{now.date().isoformat()}.md", text, b""),
        (project_file(home, project), text, f"# {project}\n\n".encode("utf-8")),
    ]
    return raw, projections


def connector(args):
    if args.pg_service:
        if args.pg_database or args.pg_user or args.pg_wsl_distribution:
            raise ValueError("container options cannot be used with --pg-service")
        return {"service": args.pg_service}
    if args.pg_container:
        value = {"container": args.pg_container, "database": args.pg_database, "user": args.pg_user}
        if args.pg_wsl_distribution:
            value["wsl_distribution"] = args.pg_wsl_distribution
        return value
    if args.pg_database or args.pg_user or args.pg_wsl_distribution:
        raise ValueError("container options require --pg-container")
    return None


def write_artifact(home, args):
    relative = args.path
    if (relative not in OTHER_ARTIFACTS and not DAILY_ARTIFACT.fullmatch(relative)
            and not WEEKLY_ARTIFACT.fullmatch(relative)):
        raise ValueError("only daily plans, reviews, weekly artifacts, and backlog records can use write")
    if args.operation == "replace" and (
        relative == "backlog/journal.md" or relative.endswith("-plan.md") and relative.startswith("daily/")
    ):
        raise ValueError("this file accepts append-only updates")
    path = home / relative
    source = Path(args.content_file).expanduser().absolute()
    info = source.lstat()
    if not stat.S_ISREG(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
        raise ValueError("content must be a regular file")
    content = source.read_bytes()
    if not content:
        raise ValueError("content must contain UTF-8 text")
    content.decode("utf-8")
    original = read_file(path)
    if args.operation == "create":
        if original is not None or args.expected_sha256 is not None:
            raise ValueError("create requires a new file and no expected digest")
        final = content
    else:
        if original is None or not args.expected_sha256 or digest(original) != args.expected_sha256.lower():
            raise ValueError("expected_sha256 mismatch; reread the file before retrying")
        if args.operation == "append":
            separator = b"\n" if original and not original.endswith(b"\n") else b""
            final = original + separator + content
        else:
            final = content
    replace_file(path, final, original)
    return {"path": relative, "sha256": digest(final), "readback": "verified"}


def parser():
    cli = argparse.ArgumentParser(description=__doc__)
    add_home_argument(cli)
    commands = cli.add_subparsers(dest="command", required=True)
    init = commands.add_parser("init", help="Create a journal in a new folder")
    init.add_argument("--backend", choices=("filesystem", "postgres"), default="filesystem")
    transport = init.add_mutually_exclusive_group()
    transport.add_argument("--pg-service", help="Name of a local libpq service profile")
    transport.add_argument("--pg-container", help="Name of an existing PostgreSQL Docker container")
    init.add_argument("--pg-database", help="Dedicated database for the Docker connector")
    init.add_argument("--pg-user", help="Database role for the Docker connector")
    init.add_argument("--pg-wsl-distribution", help="WSL distribution that runs Docker, if applicable")

    log = commands.add_parser("log", help="Capture a decision, outcome, note, or follow-up")
    for name in ("project", "mode", "task_id", "task_title", "workspace", "branch", *JOURNAL_FIELDS, "review_note"):
        log.add_argument("--" + name.replace("_", "-"))
    for name in RECEIPT_LISTS:
        log.add_argument("--" + name.replace("_", "-"), action="append", default=[])

    commands.add_parser("recover", help="Resume the retained receipt using its original identity")
    write = commands.add_parser("write", help="Create or update an RA planning artifact")
    write.add_argument("--path", required=True)
    write.add_argument("--operation", choices=("create", "append", "replace"), required=True)
    write.add_argument("--content-file", required=True)
    write.add_argument("--expected-sha256")
    return cli


def main():
    args = parser().parse_args()
    home = None
    try:
        home = journal_home(args.home)
        if args.command == "init":
            fields = initialize(home, args.backend, connector(args))
        else:
            read_config(home)  # Reject uninitialized homes before creating a lock file.
            with _windows_transaction_lock(home):
                config = read_config(home)
                if args.command == "write":
                    fields = write_artifact(home, args)
                else:
                    if args.command == "recover":
                        identity = finish_pending(home, config)
                    else:
                        identity = str(uuid4())
                        raw, projections = receipt(home, args, datetime.now().astimezone(), identity)
                        retain_and_finish(home, config, identity, raw, projections)
                    fields = {"backend": config["backend"], "source_event_id": identity,
                              "journal": "verified", "projections": "verified"}
        print(json.dumps({"status": 0, **fields}))
        return 0
    except (OSError, ValueError, RuntimeError, KeyError, TypeError) as error:
        print(f"RA operation failed: {error}", file=sys.stderr)
        if home is not None and pending(home):
            print("A receipt may be pending. Inspect the error and use recover on the same home.",
                  file=sys.stderr)
            return 3
        return 2


if __name__ == "__main__":
    sys.exit(main())

