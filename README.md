# icsq

Query iCalendar (`.ics`) files from the command line — list events, filter
by date range or text, export to CSV/JSON, find scheduling conflicts, and
summarize busy time. Pure Python standard library, no dependencies.

Calendar exports from Google Calendar, Outlook, and Apple Calendar are all
`.ics` files, but they are awkward to inspect without importing them
somewhere. `icsq` reads them directly, so you can grep your schedule,
convert it for a spreadsheet, or check for double-bookings in a script.

## Install

```bash
pip install .
# or just run it from the repo root:
python3 -m icsq --help
```

Requires Python 3.10+.

## Usage

```bash
# List every event (cancelled events are hidden by default)
icsq list calendar.ics

# Filter by date range and text
icsq list calendar.ics --from 2026-12-11 --to 2026-12-31 --search exam

# Export for a spreadsheet or another tool
icsq list calendar.ics --format csv > events.csv
icsq list calendar.ics --format json

# What's coming up in the next 14 days?
icsq upcoming calendar.ics --days 14

# Overlapping (double-booked) timed events
icsq conflicts calendar.ics

# Counts, busy hours, busiest day
icsq stats calendar.ics
icsq stats calendar.ics --format json

# Multiple files merge into one view; '-' reads from stdin
icsq list work.ics personal.ics
cat calendar.ics | icsq list -
```

Example output (`icsq list examples/sample.ics`):

```
2026-12-14 08:30-11:30             Algorithms final exam  @ Van Vliet Complex Pavilion
2026-12-15 17:00-18:00             Project demo call  @ Video call
2026-12-25 (all day)               Holiday
```

## What it handles

- RFC 5545 line unfolding and escaped text (`\,` `\;` `\n` `\\`)
- Property parameters such as `DTSTART;TZID=America/Edmonton:...`
- DATE (all-day), local DATE-TIME, and UTC (`...Z`) values
- `DURATION` (e.g. `PT1H30M`) when `DTEND` is absent
- Nested components such as `VALARM` (skipped, not mistaken for events)
- `STATUS:CANCELLED` events (hidden unless `--include-cancelled`)

Recurring events (`RRULE`) are shown with their rule attached but are not
expanded into individual occurrences.

## Tests

```bash
python3 -m unittest discover -s tests -v
```

## Author

Ujjwal Bhatia — [github.com/ujjwalbhatiaa](https://github.com/ujjwalbhatiaa)

## License

MIT — see [LICENSE](LICENSE).
