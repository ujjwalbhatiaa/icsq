"""Core iCalendar (.ics) parsing and querying for icsq.

Dependency-free: only the Python standard library is used.

Supported, per RFC 5545 basics:
- Line unfolding (continuation lines starting with a space or tab)
- VEVENT components inside a VCALENDAR
- Property parameters, e.g. DTSTART;TZID=America/Edmonton:20261211T090000
- DATE values (20261211), local DATE-TIME values (20261211T090000),
  and UTC DATE-TIME values (20261211T170000Z)
- Escaped text in SUMMARY / LOCATION / DESCRIPTION (\\n, \\,, \\;, \\\\)
- DURATION values (e.g. PT1H30M, P1D) when DTEND is absent
- All-day events (VALUE=DATE), which default to a one-day duration

Recurring events (RRULE) are reported with their rule attached but are
not expanded into individual occurrences.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone

try:  # zoneinfo is stdlib from Python 3.9; tzdata may be absent on some systems
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover
    ZoneInfo = None  # type: ignore[assignment]


@dataclass
class Event:
    uid: str = ""
    summary: str = ""
    location: str = ""
    description: str = ""
    status: str = ""
    organizer: str = ""
    attendees: list = field(default_factory=list)
    start: datetime | None = None
    end: datetime | None = None
    all_day: bool = False
    rrule: str = ""
    source: str = ""

    @property
    def duration(self) -> timedelta | None:
        if self.start is None or self.end is None:
            return None
        return self.end - self.start

    def to_dict(self) -> dict:
        return {
            "uid": self.uid,
            "summary": self.summary,
            "start": _iso(self.start),
            "end": _iso(self.end),
            "all_day": self.all_day,
            "location": self.location,
            "description": self.description,
            "status": self.status,
            "organizer": self.organizer,
            "attendees": list(self.attendees),
            "rrule": self.rrule,
            "source": self.source,
        }


def _iso(value: datetime | None) -> str:
    return value.isoformat() if value is not None else ""


def unfold_lines(text: str) -> list:
    """Split raw .ics text into logical lines, undoing RFC 5545 folding."""
    physical = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    logical: list = []
    for line in physical:
        if line[:1] in (" ", "\t") and logical:
            logical[-1] += line[1:]
        elif line:
            logical.append(line)
    return logical


def unescape_text(value: str) -> str:
    """Undo iCalendar text escaping."""
    out = []
    i = 0
    while i < len(value):
        ch = value[i]
        if ch == "\\" and i + 1 < len(value):
            nxt = value[i + 1]
            if nxt in ("n", "N"):
                out.append("\n")
            elif nxt in (",", ";", "\\"):
                out.append(nxt)
            else:
                out.append(nxt)
            i += 2
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def _split_property(line: str):
    """Return (name, params dict, value) for one logical line, or None."""
    # The value starts at the first ':' that is not inside a quoted param.
    in_quotes = False
    for idx, ch in enumerate(line):
        if ch == '"':
            in_quotes = not in_quotes
        elif ch == ":" and not in_quotes:
            head, value = line[:idx], line[idx + 1:]
            break
    else:
        return None
    parts = head.split(";")
    name = parts[0].strip().upper()
    params = {}
    for part in parts[1:]:
        if "=" in part:
            key, val = part.split("=", 1)
            params[key.strip().upper()] = val.strip().strip('"')
    return name, params, value


_DURATION_RE = re.compile(
    r"^([+-])?P(?:(\d+)W)?(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?$"
)


def parse_duration(value: str) -> timedelta | None:
    """Parse an iCalendar DURATION such as PT1H30M or P2D."""
    match = _DURATION_RE.match(value.strip().upper())
    if not match:
        return None
    sign, weeks, days, hours, minutes, seconds = match.groups()
    delta = timedelta(
        weeks=int(weeks or 0),
        days=int(days or 0),
        hours=int(hours or 0),
        minutes=int(minutes or 0),
        seconds=int(seconds or 0),
    )
    return -delta if sign == "-" else delta


def parse_datetime_value(value: str, params: dict):
    """Parse a DTSTART/DTEND value. Returns (datetime, all_day)."""
    value = value.strip()
    if params.get("VALUE", "").upper() == "DATE" or re.fullmatch(r"\d{8}", value):
        day = datetime.strptime(value, "%Y%m%d").date()
        return datetime.combine(day, time.min), True
    utc = value.endswith(("Z", "z"))
    raw = value[:-1] if utc else value
    parsed = datetime.strptime(raw, "%Y%m%dT%H%M%S")
    if utc:
        return parsed.replace(tzinfo=timezone.utc), False
    tzid = params.get("TZID")
    if tzid and ZoneInfo is not None:
        try:
            return parsed.replace(tzinfo=ZoneInfo(tzid)), False
        except Exception:
            # Unknown zone name: keep the wall-clock time rather than failing.
            return parsed, False
    return parsed, False


def parse_ics(text: str, source: str = "") -> list:
    """Parse .ics text and return a list of Event objects (file order)."""
    events: list = []
    current: Event | None = None
    duration: timedelta | None = None
    depth = 0  # nested components inside VEVENT (e.g. VALARM) are skipped

    for line in unfold_lines(text):
        prop = _split_property(line)
        if prop is None:
            continue
        name, params, value = prop

        if name == "BEGIN":
            component = value.strip().upper()
            if component == "VEVENT" and current is None:
                current = Event(source=source)
                duration = None
                depth = 0
            elif current is not None:
                depth += 1
            continue
        if name == "END":
            component = value.strip().upper()
            if component == "VEVENT" and current is not None and depth == 0:
                if current.end is None and current.start is not None:
                    if duration is not None:
                        current.end = current.start + duration
                    elif current.all_day:
                        current.end = current.start + timedelta(days=1)
                    else:
                        current.end = current.start
                events.append(current)
                current = None
            elif current is not None and depth > 0:
                depth -= 1
            continue
        if current is None or depth > 0:
            continue

        if name == "UID":
            current.uid = value.strip()
        elif name == "SUMMARY":
            current.summary = unescape_text(value)
        elif name == "LOCATION":
            current.location = unescape_text(value)
        elif name == "DESCRIPTION":
            current.description = unescape_text(value)
        elif name == "STATUS":
            current.status = value.strip().upper()
        elif name == "ORGANIZER":
            current.organizer = _clean_address(value, params)
        elif name == "ATTENDEE":
            current.attendees.append(_clean_address(value, params))
        elif name == "RRULE":
            current.rrule = value.strip()
        elif name == "DTSTART":
            current.start, current.all_day = parse_datetime_value(value, params)
        elif name == "DTEND":
            current.end, _ = parse_datetime_value(value, params)
        elif name == "DURATION":
            duration = parse_duration(value)

    return events


def _clean_address(value: str, params: dict) -> str:
    cn = params.get("CN")
    address = value.strip()
    if address.lower().startswith("mailto:"):
        address = address[7:]
    if cn and address and cn != address:
        return f"{cn} <{address}>"
    return cn or address


def _as_aware(value: datetime) -> datetime:
    """Treat naive datetimes as local wall-clock for comparison purposes."""
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


def filter_events(
    events,
    start_from: datetime | None = None,
    start_to: datetime | None = None,
    search: str = "",
    include_cancelled: bool = False,
) -> list:
    """Filter by start-time window (inclusive) and a text search."""
    needle = search.lower()
    result = []
    for event in events:
        if not include_cancelled and event.status == "CANCELLED":
            continue
        if event.start is not None:
            start = _as_aware(event.start)
            if start_from is not None and start < _as_aware(start_from):
                continue
            if start_to is not None and start > _as_aware(start_to):
                continue
        elif start_from is not None or start_to is not None:
            continue
        if needle:
            haystack = " ".join(
                [event.summary, event.location, event.description,
                 event.organizer, " ".join(event.attendees)]
            ).lower()
            if needle not in haystack:
                continue
        result.append(event)
    return result


def sort_events(events, key: str = "start") -> list:
    if key == "summary":
        return sorted(events, key=lambda e: e.summary.lower())
    return sorted(
        events,
        key=lambda e: (_as_aware(e.start) if e.start else datetime.max.replace(tzinfo=timezone.utc)),
    )


def find_conflicts(events) -> list:
    """Return pairs of timed events whose [start, end) intervals overlap."""
    timed = [
        e for e in sort_events(events)
        if e.start is not None and e.end is not None
        and not e.all_day and e.end > e.start and e.status != "CANCELLED"
    ]
    pairs = []
    for i, first in enumerate(timed):
        for second in timed[i + 1:]:
            if _as_aware(second.start) >= _as_aware(first.end):
                break
            if _as_aware(first.start) < _as_aware(second.end):
                pairs.append((first, second))
    return pairs


def summarize(events) -> dict:
    """Aggregate counts and busy time for the stats command."""
    timed = [e for e in events if e.start is not None]
    total = timedelta()
    per_day: dict = {}
    for event in events:
        if event.duration and not event.all_day and event.status != "CANCELLED":
            total += event.duration
        if event.start is not None:
            day = event.start.date().isoformat()
            per_day[day] = per_day.get(day, 0) + 1
    busiest = max(per_day.items(), key=lambda kv: kv[1]) if per_day else None
    return {
        "events": len(events),
        "all_day": sum(1 for e in events if e.all_day),
        "cancelled": sum(1 for e in events if e.status == "CANCELLED"),
        "recurring": sum(1 for e in events if e.rrule),
        "busy_hours": round(total.total_seconds() / 3600, 2),
        "first": _iso(min((e.start for e in timed), key=_as_aware)) if timed else "",
        "last": _iso(max((e.start for e in timed), key=_as_aware)) if timed else "",
        "busiest_day": busiest[0] if busiest else "",
        "busiest_day_events": busiest[1] if busiest else 0,
    }


def parse_bound(text: str, end_of_day: bool = False) -> datetime:
    """Parse a --from/--to bound: YYYY-MM-DD or an ISO datetime."""
    text = text.strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        day = date.fromisoformat(text)
        return datetime.combine(day, time.max if end_of_day else time.min)
    parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    return parsed
