"""Command-line interface for icsq."""

from __future__ import annotations

import argparse
import csv
import io
import json
import sys
from datetime import datetime, timedelta

from .core import (
    filter_events,
    find_conflicts,
    parse_bound,
    parse_ics,
    sort_events,
    summarize,
)

CSV_FIELDS = [
    "uid", "summary", "start", "end", "all_day", "location",
    "description", "status", "organizer", "attendees", "rrule", "source",
]


def _read_events(paths) -> list:
    events = []
    for path in paths:
        if path == "-":
            text = sys.stdin.read()
            events.extend(parse_ics(text, source="<stdin>"))
        else:
            with open(path, encoding="utf-8-sig", errors="replace") as handle:
                events.extend(parse_ics(handle.read(), source=path))
    return events


def _format_when(event) -> str:
    if event.start is None:
        return "(no start)"
    if event.all_day:
        return event.start.date().isoformat() + " (all day)"
    start = event.start.strftime("%Y-%m-%d %H:%M")
    if event.end and event.end.date() == event.start.date():
        return f"{start}-{event.end.strftime('%H:%M')}"
    if event.end:
        return f"{start} -> {event.end.strftime('%Y-%m-%d %H:%M')}"
    return start


def render_table(events) -> str:
    if not events:
        return "No events found."
    lines = []
    for event in events:
        line = f"{_format_when(event):<34} {event.summary or '(no title)'}"
        if event.location:
            line += f"  @ {event.location}"
        if event.rrule:
            line += f"  [repeats: {event.rrule}]"
        lines.append(line)
    return "\n".join(lines)


def render_csv(events) -> str:
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=CSV_FIELDS)
    writer.writeheader()
    for event in events:
        row = event.to_dict()
        row["attendees"] = "; ".join(row["attendees"])
        writer.writerow(row)
    return buffer.getvalue().rstrip("\n")


def render_json(events) -> str:
    return json.dumps([e.to_dict() for e in events], indent=2)


RENDERERS = {"table": render_table, "csv": render_csv, "json": render_json}


def _add_common(parser):
    parser.add_argument("files", nargs="+", help=".ics files to read ('-' for stdin)")
    parser.add_argument("--search", default="", help="only events matching this text")
    parser.add_argument(
        "--include-cancelled", action="store_true",
        help="include events with STATUS:CANCELLED (hidden by default)",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="icsq",
        description="Query iCalendar (.ics) files: list, filter, export, "
                    "check conflicts, and summarize events.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_list = sub.add_parser("list", help="list events, optionally filtered")
    _add_common(p_list)
    p_list.add_argument("--from", dest="start_from", metavar="DATE",
                        help="earliest start, YYYY-MM-DD or ISO datetime")
    p_list.add_argument("--to", dest="start_to", metavar="DATE",
                        help="latest start, YYYY-MM-DD or ISO datetime")
    p_list.add_argument("--format", choices=sorted(RENDERERS), default="table")
    p_list.add_argument("--sort", choices=["start", "summary"], default="start")
    p_list.add_argument("--limit", type=int, default=0, help="max events to show")

    p_up = sub.add_parser("upcoming", help="events starting in the next N days")
    _add_common(p_up)
    p_up.add_argument("--days", type=int, default=7)
    p_up.add_argument("--now", metavar="ISO",
                      help="reference time (default: now); useful for scripting")
    p_up.add_argument("--format", choices=sorted(RENDERERS), default="table")

    p_conf = sub.add_parser("conflicts", help="overlapping timed events")
    _add_common(p_conf)

    p_stats = sub.add_parser("stats", help="counts and busy time")
    _add_common(p_stats)
    p_stats.add_argument("--format", choices=["table", "json"], default="table")

    return parser


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        events = _read_events(args.files)
    except OSError as exc:
        print(f"icsq: {exc}", file=sys.stderr)
        return 2

    try:
        if args.command == "list":
            selected = filter_events(
                events,
                start_from=parse_bound(args.start_from) if args.start_from else None,
                start_to=parse_bound(args.start_to, end_of_day=True) if args.start_to else None,
                search=args.search,
                include_cancelled=args.include_cancelled,
            )
            selected = sort_events(selected, key=args.sort)
            if args.limit > 0:
                selected = selected[: args.limit]
            print(RENDERERS[args.format](selected))

        elif args.command == "upcoming":
            now = parse_bound(args.now) if args.now else datetime.now().astimezone()
            selected = filter_events(
                events,
                start_from=now,
                start_to=now + timedelta(days=args.days),
                search=args.search,
                include_cancelled=args.include_cancelled,
            )
            print(RENDERERS[args.format](sort_events(selected)))

        elif args.command == "conflicts":
            selected = filter_events(
                events, search=args.search,
                include_cancelled=args.include_cancelled,
            )
            pairs = find_conflicts(selected)
            if not pairs:
                print("No conflicts found.")
            for first, second in pairs:
                print(f"CONFLICT: {_format_when(first)} {first.summary!r} overlaps "
                      f"{_format_when(second)} {second.summary!r}")

        elif args.command == "stats":
            selected = filter_events(
                events, search=args.search,
                include_cancelled=True,
            )
            summary = summarize(selected)
            if args.format == "json":
                print(json.dumps(summary, indent=2))
            else:
                for key, value in summary.items():
                    print(f"{key.replace('_', ' '):<20} {value}")
    except ValueError as exc:
        print(f"icsq: invalid date/time: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
