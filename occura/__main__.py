"""Occura CLI: expand one recurrence, print occurrences + decision ledger.

Examples
--------
python3 -m occura --dtstart 2026-03-01T02:30 --tz America/New_York \
    --rrule FREQ=DAILY;COUNT=10
python3 -m occura --spec examples/dst-gap.json
echo '{"dtstart":"2026-01-01T09:00","tz":"Asia/Jakarta",\
"rrule":"FREQ=WEEKLY;COUNT=4"}' | python3 -m occura --spec -
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys

from .core import OccuraError, expand
from .verify import verify

MAX_STDIN_CHARS = 65_536


def _strict_limit(value: str) -> int:
    # int() alone silently accepts "+3" and "1_0"; the RRULE parser
    # rejects those spellings for COUNT/INTERVAL, so --limit does too.
    if not re.fullmatch(r"[0-9]{1,10}", value):
        raise argparse.ArgumentTypeError(
            "limit must be unsigned decimal digits")
    return int(value)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="occura",
        description="Expand a locked RFC 5545 recurrence subset and "
                    "explain every inclusion, exclusion and DST decision.")
    parser.add_argument("--dtstart", help="local wall time YYYY-MM-DDTHH:MM[:SS]")
    parser.add_argument("--tz", help="IANA time zone, e.g. Europe/Berlin")
    parser.add_argument("--rrule", help="e.g. FREQ=MONTHLY;BYDAY=-1FR;COUNT=6")
    parser.add_argument("--exdate", action="append", default=[],
                        help="local wall time to remove (repeatable)")
    parser.add_argument("--rdate", action="append", default=[],
                        help="extra local wall time to add (repeatable)")
    parser.add_argument("--gap", choices=["reject", "shift_forward",
                                          "shift_backward"],
                        default=None,
                        help="DST spring-forward policy (default shift_forward)")
    parser.add_argument("--fold", choices=["earlier", "later", "reject"],
                        default=None,
                        help="DST fall-back policy (default earlier)")
    parser.add_argument("--limit", type=_strict_limit, default=None,
                        help="max occurrences returned, 1..10000 (default 100)")
    parser.add_argument("--spec", help="JSON spec file, or - for stdin")
    parser.add_argument("--format", choices=["text", "json"], default="text")
    parser.add_argument("--ledger", action="store_true",
                        help="also print the decision ledger in text mode")
    parser.add_argument("--verify", action="store_true",
                        help="re-expand independently and verify the trace")
    return parser


def _no_duplicate_keys(pairs):
    spec = {}
    for key, value in pairs:
        if key in spec:
            raise OccuraError("DUPLICATE_KEY",
                              f"duplicate key {key!r} in spec JSON")
        spec[key] = value
    return spec


def load_spec(args) -> dict:
    if args.spec:
        # A spec file plus input flags is ambiguous: silently ignoring
        # either source would expand a different recurrence than the
        # one the caller asked for. Output flags stay allowed.
        conflicting = [name for name, value in (
            ("--dtstart", args.dtstart), ("--tz", args.tz),
            ("--rrule", args.rrule), ("--exdate", args.exdate),
            ("--rdate", args.rdate), ("--gap", args.gap),
            ("--fold", args.fold), ("--limit", args.limit),
        ) if value not in (None, [])]
        if conflicting:
            raise OccuraError(
                "CONFLICTING_INPUT",
                f"--spec cannot be combined with {', '.join(conflicting)}")
        try:
            if args.spec == "-":
                raw = sys.stdin.read(MAX_STDIN_CHARS + 1)
            else:
                with open(args.spec, "r", encoding="utf-8") as handle:
                    raw = handle.read(MAX_STDIN_CHARS + 1)
        except UnicodeDecodeError:
            raise OccuraError("BAD_ENCODING",
                              "spec is not valid UTF-8 text")
        if len(raw) > MAX_STDIN_CHARS:
            raise OccuraError("INPUT_TOO_LARGE", "spec is too large")
        try:
            spec = json.loads(raw, object_pairs_hook=_no_duplicate_keys)
        except json.JSONDecodeError as exc:
            raise OccuraError("BAD_JSON", f"spec is not valid JSON: {exc.msg}")
        if not isinstance(spec, dict):
            raise OccuraError("BAD_TYPE", "spec must be a JSON object")
        return spec
    if args.dtstart is None or args.tz is None or args.rrule is None:
        raise OccuraError(
            "MISSING_FIELD",
            "give --dtstart, --tz and --rrule, or --spec FILE")
    return {
        "dtstart": args.dtstart, "tz": args.tz, "rrule": args.rrule,
        "exdates": args.exdate, "rdates": args.rdate,
        "gap": args.gap or "shift_forward",
        "fold": args.fold or "earlier",
        "limit": 100 if args.limit is None else args.limit,
    }


def print_text(result: dict, show_ledger: bool) -> None:
    for occ in result["occurrences"]:
        print(f"{occ['local']} {occ['utc_offset']} {occ['tz']}  "
              f"= {occ['utc']}  [{', '.join(occ['reasons'])}]")
    meta = result["meta"]
    print(f"# returned={meta['returned']} generated_by_rule="
          f"{meta['generated_by_rule']} stop={meta['stop_reason']} "
          f"gap={meta['gap_policy']} fold={meta['fold_policy']}")
    for note in result["notes"]:
        print(f"# note: {note}")
    if show_ledger:
        print("# decision ledger")
        for entry in result["ledger"]:
            line = (f"# {entry['candidate_local']} {entry['status']} "
                    f"[{', '.join(entry['reasons'])}]")
            if "utc" in entry:
                line += f" -> {entry['utc']}"
            print(line)


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        spec = load_spec(args)
        result = expand(spec)
        problems = verify(spec, result) if args.verify else []
    except OccuraError as exc:
        if args.format == "json":
            print(json.dumps(exc.as_dict(), indent=2))
        else:
            print(f"error [{exc.code}]: {exc.message}", file=sys.stderr)
        return 2
    except OSError as exc:
        print(f"error [IO]: {exc.strerror or exc}", file=sys.stderr)
        return 2
    try:
        if args.format == "json":
            print(json.dumps(result, indent=2))
        else:
            print_text(result, args.ledger)
        if args.verify:
            verdict = "OK" if not problems else "; ".join(problems)
            print(f"# verify: {verdict}")
            if problems:
                return 2
    except BrokenPipeError:
        # The consumer closed the pipe (e.g. `| head -1`): that is the
        # caller's choice, not bad input. Silence the shutdown flush
        # and exit cleanly instead of dumping a traceback.
        devnull = os.open(os.devnull, os.O_WRONLY)
        os.dup2(devnull, sys.stdout.fileno())
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
