import csv
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from icsq.cli import main, render_csv, render_json, render_table
from icsq.core import (
    filter_events,
    find_conflicts,
    parse_bound,
    parse_duration,
    parse_ics,
    sort_events,
    summarize,
    unfold_lines,
    unescape_text,
)

SAMPLE = """BEGIN:VCALENDAR\r
VERSION:2.0\r
PRODID:-//Example//EN\r
BEGIN:VEVENT\r
UID:evt-1@example.com\r
DTSTAMP:20261201T120000Z\r
DTSTART;TZID=America/Edmonton:20261211T090000\r
DTEND;TZID=America/Edmonton:20261211T100000\r
SUMMARY:Team standup\\, weekly\r
LOCATION:Room 204\\; Building A\r
DESCRIPTION:First line\\nSecond line\r
ORGANIZER;CN=Alex Example:mailto:alex@example.com\r
ATTENDEE;CN=Sam Example:mailto:sam@example.com\r
BEGIN:VALARM\r
TRIGGER:-PT15M\r
SUMMARY:Reminder should be ignored\r
END:VALARM\r
END:VEVENT\r
BEGIN:VEVENT\r
UID:evt-2@example.com\r
DTSTART:20261211T163000Z\r
DURATION:PT1H30M\r
SUMMARY:A very long summary that was folded acr\r
 oss two lines\r
END:VEVENT\r
BEGIN:VEVENT\r
UID:evt-3@example.com\r
DTSTART;VALUE=DATE:20261225\r
SUMMARY:Holiday\r
END:VEVENT\r
BEGIN:VEVENT\r
UID:evt-4@example.com\r
DTSTART:20261212T140000\r
DTEND:20261212T150000\r
SUMMARY:Cancelled meeting\r
STATUS:CANCELLED\r
END:VEVENT\r
BEGIN:VEVENT\r
UID:evt-5@example.com\r
DTSTART;TZID=America/Edmonton:20261211T093000\r
DTEND;TZID=America/Edmonton:20261211T103000\r
SUMMARY:Overlapping review\r
RRULE:FREQ=WEEKLY;BYDAY=FR\r
END:VEVENT\r
END:VCALENDAR\r
"""


class TestParsing(unittest.TestCase):
    def setUp(self):
        self.events = parse_ics(SAMPLE, source="sample.ics")
        self.by_uid = {e.uid: e for e in self.events}

    def test_counts_events_and_skips_valarm(self):
        self.assertEqual(len(self.events), 5)
        self.assertNotIn("Reminder should be ignored",
                         [e.summary for e in self.events])

    def test_unfolding(self):
        self.assertEqual(
            unfold_lines("SUMMARY:abc\r\n def\r\nX:1"),
            ["SUMMARY:abcdef", "X:1"],
        )
        self.assertIn("folded across two lines", self.by_uid["evt-2@example.com"].summary)

    def test_unescape_text(self):
        self.assertEqual(unescape_text(r"a\,b\;c\nd\\e"), "a,b;c\nd\\e")

    def test_escaped_fields_and_people(self):
        event = self.by_uid["evt-1@example.com"]
        self.assertEqual(event.summary, "Team standup, weekly")
        self.assertEqual(event.location, "Room 204; Building A")
        self.assertEqual(event.description, "First line\nSecond line")
        self.assertEqual(event.organizer, "Alex Example <alex@example.com>")
        self.assertEqual(event.attendees, ["Sam Example <sam@example.com>"])
        self.assertEqual(event.source, "sample.ics")

    def test_tzid_datetime(self):
        event = self.by_uid["evt-1@example.com"]
        self.assertEqual(event.start.hour, 9)
        self.assertIsNotNone(event.start.tzinfo)
        self.assertEqual(event.duration, timedelta(hours=1))

    def test_utc_and_duration(self):
        event = self.by_uid["evt-2@example.com"]
        self.assertEqual(event.start.tzinfo, timezone.utc)
        self.assertEqual(event.end, event.start + timedelta(minutes=90))

    def test_all_day_defaults_to_one_day(self):
        event = self.by_uid["evt-3@example.com"]
        self.assertTrue(event.all_day)
        self.assertEqual(event.start.date().isoformat(), "2026-12-25")
        self.assertEqual(event.duration, timedelta(days=1))

    def test_rrule_kept_not_expanded(self):
        self.assertEqual(self.by_uid["evt-5@example.com"].rrule,
                         "FREQ=WEEKLY;BYDAY=FR")

    def test_parse_duration_variants(self):
        self.assertEqual(parse_duration("P1W"), timedelta(weeks=1))
        self.assertEqual(parse_duration("P2DT3H"), timedelta(days=2, hours=3))
        self.assertEqual(parse_duration("-PT15M"), timedelta(minutes=-15))
        self.assertIsNone(parse_duration("soon"))

    def test_empty_and_garbage_input(self):
        self.assertEqual(parse_ics(""), [])
        self.assertEqual(parse_ics("not a calendar\nat all"), [])


class TestQuerying(unittest.TestCase):
    def setUp(self):
        self.events = parse_ics(SAMPLE)

    def test_cancelled_hidden_by_default(self):
        visible = filter_events(self.events)
        self.assertEqual(len(visible), 4)
        self.assertEqual(len(filter_events(self.events, include_cancelled=True)), 5)

    def test_date_range_filter(self):
        selected = filter_events(
            self.events,
            start_from=parse_bound("2026-12-11"),
            start_to=parse_bound("2026-12-11", end_of_day=True),
        )
        self.assertEqual({e.uid for e in selected},
                         {"evt-1@example.com", "evt-2@example.com", "evt-5@example.com"})

    def test_search_matches_location_and_people(self):
        self.assertEqual(len(filter_events(self.events, search="room 204")), 1)
        self.assertEqual(len(filter_events(self.events, search="sam@example")), 1)
        self.assertEqual(len(filter_events(self.events, search="nope")), 0)

    def test_sort_by_start_and_summary(self):
        ordered = sort_events(filter_events(self.events))
        self.assertEqual(ordered[0].uid, "evt-1@example.com")
        by_name = sort_events(filter_events(self.events), key="summary")
        self.assertEqual(by_name[0].summary, "A very long summary that was folded across two lines")

    def test_conflicts(self):
        pairs = find_conflicts(self.events)
        self.assertEqual(len(pairs), 1)
        self.assertEqual({pairs[0][0].uid, pairs[0][1].uid},
                         {"evt-1@example.com", "evt-5@example.com"})

    def test_no_conflict_when_back_to_back(self):
        text = (
            "BEGIN:VCALENDAR\n"
            "BEGIN:VEVENT\nUID:a\nDTSTART:20261211T090000\nDTEND:20261211T100000\nSUMMARY:A\nEND:VEVENT\n"
            "BEGIN:VEVENT\nUID:b\nDTSTART:20261211T100000\nDTEND:20261211T110000\nSUMMARY:B\nEND:VEVENT\n"
            "END:VCALENDAR\n"
        )
        self.assertEqual(find_conflicts(parse_ics(text)), [])

    def test_summarize(self):
        summary = summarize(self.events)
        self.assertEqual(summary["events"], 5)
        self.assertEqual(summary["all_day"], 1)
        self.assertEqual(summary["cancelled"], 1)
        self.assertEqual(summary["recurring"], 1)
        # 1h standup + 1.5h folded event + 1h review; holiday/cancelled excluded
        self.assertEqual(summary["busy_hours"], 3.5)
        self.assertEqual(summary["busiest_day"], "2026-12-11")
        self.assertEqual(summary["busiest_day_events"], 3)

    def test_parse_bound(self):
        self.assertEqual(parse_bound("2026-12-11"), datetime(2026, 12, 11))
        self.assertEqual(parse_bound("2026-12-11", end_of_day=True).hour, 23)
        self.assertEqual(parse_bound("2026-12-11T09:30:00"),
                         datetime(2026, 12, 11, 9, 30))


class TestRenderingAndCli(unittest.TestCase):
    def setUp(self):
        self.events = sort_events(filter_events(parse_ics(SAMPLE)))
        fd, self.path = tempfile.mkstemp(suffix=".ics")
        with os.fdopen(fd, "w") as handle:
            handle.write(SAMPLE)

    def tearDown(self):
        os.unlink(self.path)

    def test_table_render(self):
        table = render_table(self.events)
        self.assertIn("Team standup, weekly", table)
        self.assertIn("(all day)", table)
        self.assertEqual(render_table([]), "No events found.")

    def test_csv_render_round_trips(self):
        rows = list(csv.DictReader(io.StringIO(render_csv(self.events))))
        self.assertEqual(len(rows), 4)
        self.assertEqual(rows[0]["summary"], "Team standup, weekly")

    def test_json_render(self):
        data = json.loads(render_json(self.events))
        self.assertEqual(len(data), 4)
        self.assertTrue(data[-1]["all_day"])

    def _run_cli(self, argv):
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            code = main(argv)
        return code, buffer.getvalue()

    def test_cli_list_with_limit(self):
        code, out = self._run_cli(["list", self.path, "--limit", "2"])
        self.assertEqual(code, 0)
        self.assertEqual(len(out.strip().splitlines()), 2)

    def test_cli_upcoming_with_fixed_now(self):
        code, out = self._run_cli(
            ["upcoming", self.path, "--days", "2", "--now", "2026-12-11T00:00:00"])
        self.assertEqual(code, 0)
        self.assertIn("Team standup", out)
        self.assertNotIn("Holiday", out)

    def test_cli_conflicts_and_stats(self):
        code, out = self._run_cli(["conflicts", self.path])
        self.assertEqual(code, 0)
        self.assertIn("CONFLICT", out)
        code, out = self._run_cli(["stats", self.path, "--format", "json"])
        self.assertEqual(json.loads(out)["events"], 5)

    def test_cli_missing_file_returns_2(self):
        code, _ = self._run_cli(["list", "/nonexistent/nope.ics"])
        self.assertEqual(code, 2)


if __name__ == "__main__":
    unittest.main()
