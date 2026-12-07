"""Search saved Review Assistant receipts in the configured journal."""

import argparse
from datetime import date
import json
import re
import sys

from journal import add_home_argument, digest, journal_bytes, journal_home, read_config


HEADING = re.compile(rb'^## (\d{4}-\d{2}-\d{2})(?=[ \t\r\n]|$)', re.M)


TASK = re.compile(rb'^(?:[-*] +)?Task ID:[ \t]*([^\r\n]+)', re.M)


def task_id(raw):
    identities = {part.decode('utf-8').strip() for part in TASK.findall(raw)}
    if len(identities) == 1:
        identity = next(iter(identities))
        if identity.casefold() not in ('', 'unknown', 'n/a', 'none'):
            return identity
    return None


def select(raw, first, last, match, recent):
    boundaries = list(HEADING.finditer(raw))
    selected = []
    first_seen = {}
    term = match.casefold() if match else None
    for index, heading in enumerate(boundaries):
        end = boundaries[index + 1].start() if index + 1 < len(boundaries) else len(raw)
        piece = raw[heading.start():end]
        day = heading[1].decode('ascii')
        try:
            date.fromisoformat(day)
        except ValueError:
            continue  # The complete raw read retains an invalid or undated heading.
        key = task_id(piece)
        if key:
            first_seen[key] = min(day, first_seen.get(key, day))
        if (first is None or day >= first) and (last is None or day <= last):
            if term is None or term in piece.decode('utf-8').casefold():
                selected.append((piece, key))
    if recent is not None:
        selected = selected[-recent:]
    return b''.join(piece for piece, _ in selected), {key: first_seen[key] for _, key in selected if key}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    add_home_argument(parser)
    parser.add_argument("--from", dest="first", type=lambda value: date.fromisoformat(value).isoformat())
    parser.add_argument("--through", dest="last", type=lambda value: date.fromisoformat(value).isoformat())
    parser.add_argument("--match", help="Match receipt text without regard to case")
    parser.add_argument("--recent", type=int, help="Maximum number of matching receipts")
    parser.add_argument("--all", action="store_true", help="Return the whole journal")
    display = parser.add_mutually_exclusive_group()
    display.add_argument("--summary", action="store_true", help="Count all matching receipts by default and return byte fingerprints")
    display.add_argument("--task-history", action="store_true",
                         help="Return first journal date by task ID for all matching tasks by default")
    args = parser.parse_args()
    if args.all and (args.first or args.last or args.match is not None or args.recent is not None or args.task_history):
        parser.error("--all cannot be combined with filters or --task-history")
    if args.first and args.last and args.first > args.last:
        parser.error("--from must be on or before --through")
    if args.recent is not None and not 1 <= args.recent <= 10000:
        parser.error("--recent must be between 1 and 10000")
    try:
        home = journal_home(args.home)
        config = read_config(home)
        raw = journal_bytes(home, config)
        raw.decode("utf-8")
        if args.all:
            selected, seen = raw, {}
        else:
            recent = args.recent
            if recent is None and not (args.summary or args.task_history or args.first or args.last):
                recent = 25
            selected, seen = select(raw, args.first, args.last, args.match, recent)
        if args.summary:
            print(json.dumps({
                "source": config["backend"], "headings": len(HEADING.findall(selected)),
                "bytes": len(selected), "sha256": digest(selected), "journal_sha256": digest(raw),
            }))
        elif args.task_history:
            print(json.dumps({"source": config["backend"], "earliest_by_task_id": seen}))
        else:
            sys.stdout.buffer.write(selected)
        return 0
    except (OSError, ValueError, RuntimeError, TimeoutError) as error:
        print(f"RA journal read failed: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
