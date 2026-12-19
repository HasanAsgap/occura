import copy
import unittest

from occura import expand, verify
from occura.__main__ import main

SPEC = {"dtstart": "2026-03-06T02:30", "tz": "America/New_York",
        "rrule": "FREQ=DAILY;COUNT=5", "exdates": ["2026-03-07T02:30"]}


class VerifyTrace(unittest.TestCase):
    def test_faithful_trace_passes(self):
        self.assertEqual(verify(SPEC, expand(SPEC)), [])

    def test_tampered_utc_caught(self):
        result = expand(SPEC)
        result["occurrences"][0]["utc"] = "2026-03-06T08:30:00Z"
        self.assertTrue(any("occurrences" in p
                            for p in verify(SPEC, result)))

    def test_dropped_occurrence_caught(self):
        result = expand(SPEC)
        del result["occurrences"][1]
        self.assertTrue(verify(SPEC, result))

    def test_unsorted_caught(self):
        result = expand(SPEC)
        result["occurrences"].reverse()
        self.assertTrue(any("sorted" in p for p in verify(SPEC, result)))

    def test_stale_spec_caught(self):
        other = {**SPEC, "rrule": "FREQ=DAILY;COUNT=4"}
        self.assertTrue(verify(other, expand(SPEC)))

    def test_cli_verify_ok(self):
        code = main(["--dtstart", "2026-01-01T09:00", "--tz", "UTC",
                     "--rrule", "FREQ=DAILY;COUNT=3", "--verify"])
        self.assertEqual(code, 0)


if __name__ == "__main__":
    unittest.main()
