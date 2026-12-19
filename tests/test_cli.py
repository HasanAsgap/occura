"""CLI contract tests: exit codes, JSON shape, no tracebacks on bad input."""

import json
import os
import subprocess
import sys
import tempfile
import unittest


def cli(*args, stdin=None):
    return subprocess.run(
        [sys.executable, "-m", "occura", *args],
        input=stdin, capture_output=True, text=True, timeout=30)


class TestCli(unittest.TestCase):
    def test_text_mode(self):
        p = cli("--dtstart", "2026-01-01T09:00", "--tz", "Asia/Jakarta",
                "--rrule", "FREQ=DAILY;COUNT=3")
        self.assertEqual(p.returncode, 0)
        self.assertIn("2026-01-01T02:00:00Z", p.stdout)
        self.assertIn("returned=3", p.stdout)

    def test_json_mode_shape(self):
        p = cli("--dtstart", "2026-03-06T02:30", "--tz", "America/New_York",
                "--rrule", "FREQ=DAILY;COUNT=5", "--format", "json")
        self.assertEqual(p.returncode, 0)
        data = json.loads(p.stdout)
        self.assertEqual(len(data["occurrences"]), 5)
        self.assertEqual(len(data["ledger"]), 5)
        self.assertEqual(data["meta"]["gap_policy"], "shift_forward")

    def test_bad_input_exit_2_no_traceback(self):
        p = cli("--dtstart", "2026-01-01T09:00", "--tz", "UTC",
                "--rrule", "FREQ=HOURLY;COUNT=3")
        self.assertEqual(p.returncode, 2)
        self.assertIn("UNSUPPORTED_FREQ", p.stderr)
        self.assertNotIn("Traceback", p.stderr)

    def test_bad_input_json_error(self):
        p = cli("--dtstart", "2026-01-01T09:00", "--tz", "UTC",
                "--rrule", "FREQ=DAILY;BYHOUR=9", "--format", "json")
        self.assertEqual(p.returncode, 2)
        self.assertEqual(json.loads(p.stdout)["error"]["code"],
                         "UNSUPPORTED_TOKEN")

    def test_missing_args_exit_2(self):
        p = cli()
        self.assertEqual(p.returncode, 2)
        self.assertIn("MISSING_FIELD", p.stderr)

    def test_spec_from_stdin(self):
        spec = json.dumps({"dtstart": "2026-01-01T09:00",
                           "tz": "Europe/Berlin",
                           "rrule": "FREQ=WEEKLY;COUNT=2"})
        p = cli("--spec", "-", stdin=spec)
        self.assertEqual(p.returncode, 0)
        self.assertIn("2026-01-08", p.stdout)

    def test_spec_bad_json(self):
        p = cli("--spec", "-", stdin="{not json")
        self.assertEqual(p.returncode, 2)
        self.assertIn("BAD_JSON", p.stderr)

    def test_huge_stdin_rejected(self):
        p = cli("--spec", "-", stdin="{" + " " * 100_000 + "}")
        self.assertEqual(p.returncode, 2)
        self.assertIn("INPUT_TOO_LARGE", p.stderr)

    def test_spec_file_invalid_utf8_no_traceback(self):
        # A spec file that is not UTF-8 text is bad input, not a crash:
        # README promises exit 2 with a stable code, never a traceback.
        with tempfile.NamedTemporaryFile(
                "wb", suffix=".json", delete=False) as handle:
            handle.write(b"\xff\xfe{}")
            path = handle.name
        try:
            p = cli("--spec", path)
        finally:
            os.unlink(path)
        self.assertEqual(p.returncode, 2)
        self.assertIn("BAD_ENCODING", p.stderr)
        self.assertNotIn("Traceback", p.stderr)

    def test_missing_spec_file(self):
        p = cli("--spec", "does-not-exist.json")
        self.assertEqual(p.returncode, 2)
        self.assertNotIn("Traceback", p.stderr)


if __name__ == "__main__":
    unittest.main()
