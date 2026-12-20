"""Occura test suite: golden cases, DST matrix, hostile input, properties.

Run everything with one command from the repository root:

    python3 -m unittest discover -s tests -v

Expected values below are derived by hand from RFC 5545 examples and from
published IANA transition facts, never copied from the program's output.
"""

import calendar
import random
import string
import unittest
from datetime import date, timedelta

from occura import OccuraError, expand, parse_rrule


def run(dtstart, rrule, tz="Asia/Jakarta", **extra):
    spec = {"dtstart": dtstart, "tz": tz, "rrule": rrule}
    spec.update(extra)
    return expand(spec)


def locals_of(result):
    return [o["local"][:10] for o in result["occurrences"]]


def utcs_of(result):
    return [o["utc"] for o in result["occurrences"]]


class TestGoldenRfc(unittest.TestCase):
    """Examples adapted from RFC 5545 section 3.8.5.3."""

    def test_daily_count_10(self):
        r = run("1997-09-02T09:00", "FREQ=DAILY;COUNT=10", tz="UTC")
        self.assertEqual(locals_of(r), [
            "1997-09-02", "1997-09-03", "1997-09-04", "1997-09-05",
            "1997-09-06", "1997-09-07", "1997-09-08", "1997-09-09",
            "1997-09-10", "1997-09-11"])

    def test_daily_until_date_inclusive(self):
        r = run("1997-09-02T09:00", "FREQ=DAILY;UNTIL=19971224", tz="UTC",
                limit=200)
        self.assertEqual(len(r["occurrences"]), 114)
        self.assertEqual(locals_of(r)[-1], "1997-12-24")

    def test_every_other_day(self):
        r = run("1997-09-02T09:00", "FREQ=DAILY;INTERVAL=2;COUNT=5", tz="UTC")
        self.assertEqual(locals_of(r), ["1997-09-02", "1997-09-04",
                                        "1997-09-06", "1997-09-08",
                                        "1997-09-10"])

    def test_weekly_count_10(self):
        r = run("1997-09-02T09:00", "FREQ=WEEKLY;COUNT=10", tz="UTC")
        self.assertEqual(locals_of(r)[:3],
                         ["1997-09-02", "1997-09-09", "1997-09-16"])
        self.assertEqual(locals_of(r)[-1], "1997-11-04")

    def test_every_other_week_tu_th(self):
        # RFC: DTSTART Tue 1997-09-02, FREQ=WEEKLY;INTERVAL=2;COUNT=8;BYDAY=TU,TH
        r = run("1997-09-02T09:00",
                "FREQ=WEEKLY;INTERVAL=2;COUNT=8;BYDAY=TU,TH", tz="UTC")
        self.assertEqual(locals_of(r), [
            "1997-09-02", "1997-09-04", "1997-09-16", "1997-09-18",
            "1997-09-30", "1997-10-02", "1997-10-14", "1997-10-16"])

    def test_monthly_first_friday(self):
        r = run("1997-09-05T09:00", "FREQ=MONTHLY;COUNT=5;BYDAY=1FR",
                tz="UTC")
        self.assertEqual(locals_of(r), ["1997-09-05", "1997-10-03",
                                        "1997-11-07", "1997-12-05",
                                        "1998-01-02"])

    def test_monthly_last_friday(self):
        r = run("1997-09-26T09:00", "FREQ=MONTHLY;COUNT=5;BYDAY=-1FR",
                tz="UTC")
        self.assertEqual(locals_of(r), ["1997-09-26", "1997-10-31",
                                        "1997-11-28", "1997-12-26",
                                        "1998-01-30"])

    def test_monthly_last_day(self):
        r = run("1997-09-30T09:00", "FREQ=MONTHLY;COUNT=5;BYMONTHDAY=-1",
                tz="UTC")
        self.assertEqual(locals_of(r), ["1997-09-30", "1997-10-31",
                                        "1997-11-30", "1997-12-31",
                                        "1998-01-31"])

    def test_friday_the_thirteenth_intersection(self):
        # BYDAY + BYMONTHDAY in MONTHLY is an intersection (RFC note).
        r = run("2026-02-13T09:00",
                "FREQ=MONTHLY;BYDAY=FR;BYMONTHDAY=13;COUNT=3", tz="UTC")
        self.assertEqual(locals_of(r),
                         ["2026-02-13", "2026-03-13", "2026-11-13"])

    def test_bysetpos_last_weekday_of_month(self):
        r = run("2026-01-30T09:00",
                "FREQ=MONTHLY;BYDAY=MO,TU,WE,TH,FR;BYSETPOS=-1;COUNT=4",
                tz="UTC")
        self.assertEqual(locals_of(r), ["2026-01-30", "2026-02-27",
                                        "2026-03-31", "2026-04-30"])

    def test_bysetpos_dropped_candidates_are_ledgered(self):
        # BYSETPOS selects from the full first week (Sun 12 Apr is pos 1,
        # dropped BEFORE_DTSTART; Fri 17 pos 2). Sat 18 Apr is generated
        # then dropped by BYSETPOS: the ledger must say so, and the drop
        # must not consume COUNT.
        r = run("2026-04-13T09:00",
                "FREQ=WEEKLY;BYDAY=SU,SA,FR;BYSETPOS=1,2;WKST=SU;COUNT=6",
                tz="UTC")
        self.assertEqual(locals_of(r), ["2026-04-13", "2026-04-17",
                                        "2026-04-19", "2026-04-24",
                                        "2026-04-26", "2026-05-01"])
        dropped = [e["candidate_local"][:10] for e in r["ledger"]
                   if "BYSETPOS_EXCLUDED" in e["reasons"]]
        self.assertEqual(dropped[:3],
                         ["2026-04-18", "2026-04-25", "2026-05-02"])
        self.assertTrue(all(e["status"] == "excluded" for e in r["ledger"]
                            if "BYSETPOS_EXCLUDED" in e["reasons"]))

    def test_bysetpos_monthly_drops_ledgered_not_counted(self):
        r = run("2026-01-30T09:00",
                "FREQ=MONTHLY;BYDAY=MO,TU,WE,TH,FR;BYSETPOS=-1;COUNT=4",
                tz="UTC")
        self.assertEqual(locals_of(r), ["2026-01-30", "2026-02-27",
                                        "2026-03-31", "2026-04-30"])
        dropped = [e for e in r["ledger"]
                   if "BYSETPOS_EXCLUDED" in e["reasons"]]
        # Every other weekday of Jan-Apr 2026 is explained, none counted.
        self.assertGreater(len(dropped), 60)

    def test_yearly_byday_ordinal_within_year(self):
        # 20th Monday of 2026 is 18 May; of 2027 is 17 May.
        r = run("2026-05-18T09:00", "FREQ=YEARLY;BYDAY=20MO;COUNT=2",
                tz="UTC")
        self.assertEqual(locals_of(r), ["2026-05-18", "2027-05-17"])

    def test_yearly_bymonth_byday(self):
        r = run("2026-01-05T09:00",
                "FREQ=YEARLY;BYMONTH=1;BYDAY=1MO;COUNT=3", tz="UTC")
        self.assertEqual(locals_of(r),
                         ["2026-01-05", "2027-01-04", "2028-01-03"])

    def test_yearly_bymonth_expands_not_filters(self):
        # BYMONTH alone expands DTSTART's day-of-month into each month.
        r = run("2026-01-09T09:00",
                "FREQ=YEARLY;BYMONTH=2,1,9;COUNT=5", tz="UTC")
        self.assertEqual(locals_of(r),
                         ["2026-01-09", "2026-02-09", "2026-09-09",
                          "2027-01-09", "2027-02-09"])

    def test_yearly_ordinal_byday_with_bymonthday(self):
        # Ordinal BYDAY without BYMONTH counts within the year even when
        # BYMONTHDAY intersects it: last Tue / 2nd-last Mon of the year
        # landing on the 5th-from-last day of its month is 27 Dec in
        # 2033, 2039, 2044, 2050 (DTSTART unsynced, consumes one COUNT).
        r = run("2026-08-14T09:00",
                "FREQ=YEARLY;COUNT=5;BYDAY=-1TU,-2MO;BYMONTHDAY=-5",
                tz="UTC")
        self.assertEqual(locals_of(r),
                         ["2026-08-14", "2033-12-27", "2039-12-27",
                          "2044-12-27", "2050-12-27"])

    def test_leap_day_yearly_skips_common_years(self):
        r = run("2024-02-29T09:00", "FREQ=YEARLY;COUNT=3", tz="UTC")
        self.assertEqual(locals_of(r),
                         ["2024-02-29", "2028-02-29", "2032-02-29"])
        self.assertTrue(any("does not exist" in n for n in r["notes"]))

    def test_nonexistent_dates_are_ledgered_not_counted(self):
        # Feb 29 in common years / Apr 31: the nominal candidate must
        # appear in the ledger as excluded, not only in a prose note,
        # and must not consume COUNT.
        r = run("2024-02-29T09:00", "FREQ=YEARLY;COUNT=2", tz="UTC")
        self.assertEqual(locals_of(r), ["2024-02-29", "2028-02-29"])
        vanished = [e["candidate_local"][:10] for e in r["ledger"]
                    if "NONEXISTENT_DATE" in e["reasons"]]
        self.assertEqual(vanished, ["2025-02-29", "2026-02-29",
                                    "2027-02-29"])
        r = run("2026-01-31T09:00",
                "FREQ=MONTHLY;BYMONTHDAY=31;COUNT=3", tz="UTC")
        self.assertEqual(locals_of(r), ["2026-01-31", "2026-03-31",
                                        "2026-05-31"])
        vanished = [e["candidate_local"][:10] for e in r["ledger"]
                    if "NONEXISTENT_DATE" in e["reasons"]]
        self.assertEqual(vanished, ["2026-02-31", "2026-04-31"])

    def test_absent_ordinal_byday_is_noted_not_silent(self):
        # Apr/May 2026 have four Mondays: the missing 5th Monday is
        # normal RFC behaviour, but the output must say it was skipped.
        r = run("2026-03-30T09:00", "FREQ=MONTHLY;BYDAY=5MO;COUNT=3",
                tz="UTC")
        self.assertEqual(locals_of(r), ["2026-03-30", "2026-06-29",
                                        "2026-08-31"])
        self.assertTrue(any("2026-04 has no Monday #5" in n
                            for n in r["notes"]))
        self.assertTrue(any("2026-05 has no Monday #5" in n
                            for n in r["notes"]))

    def test_monthly_31st_skips_short_months(self):
        r = run("2026-01-31T09:00", "FREQ=MONTHLY;COUNT=4", tz="UTC")
        self.assertEqual(locals_of(r), ["2026-01-31", "2026-03-31",
                                        "2026-05-31", "2026-07-31"])

    def test_until_utc_instant(self):
        r = run("2026-01-01T09:00", "FREQ=DAILY;UNTIL=20260103T020000Z",
                tz="Asia/Jakarta")
        # 09:00 Jakarta = 02:00Z, so Jan 3 is exactly UNTIL: included.
        self.assertEqual(locals_of(r),
                         ["2026-01-01", "2026-01-02", "2026-01-03"])

    def test_until_floating_datetime_rejected(self):
        # DTSTART always carries a zone, so a datetime UNTIL without Z is
        # floating/ambiguous: rejected, never silently read as local time.
        # The date form (whole local day) and the Z form stay valid.
        with self.assertRaises(OccuraError) as cm:
            run("2026-01-01T09:00", "FREQ=DAILY;UNTIL=20260103T090000",
                tz="Asia/Jakarta")
        self.assertEqual(cm.exception.code, "BAD_UNTIL")
        r = run("2026-01-01T09:00", "FREQ=DAILY;UNTIL=20260103",
                tz="Asia/Jakarta")
        self.assertEqual(locals_of(r),
                         ["2026-01-01", "2026-01-02", "2026-01-03"])

    def test_wkst_changes_weekly_interval_anchor(self):
        # DTSTART Sunday 2026-01-04. With WKST=SU the week starts that
        # Sunday; every 2 weeks BYDAY=MO gives Jan 5, Jan 19...
        r = run("2026-01-04T09:00",
                "FREQ=WEEKLY;INTERVAL=2;BYDAY=MO;WKST=SU;COUNT=3", tz="UTC")
        # DTSTART itself is always first, then the Mondays.
        self.assertEqual(locals_of(r),
                         ["2026-01-04", "2026-01-05", "2026-01-19"])

    def test_wkst_flips_monday_sunday_pairing(self):
        # DTSTART Monday 2026-01-05, every 2 weeks on MO+SU.
        # WKST=MO: weeks start Jan 5 / Jan 19 / Feb 2, so each pair is
        # Monday then the Sunday six days later.
        r = run("2026-01-05T09:00",
                "FREQ=WEEKLY;INTERVAL=2;COUNT=6;BYDAY=MO,SU;WKST=MO",
                tz="UTC")
        self.assertEqual(locals_of(r), [
            "2026-01-05", "2026-01-11", "2026-01-19",
            "2026-01-25", "2026-02-02", "2026-02-08"])
        # WKST=SU: the first week starts Sun Jan 4 (before DTSTART, so
        # that Sunday is out); interval weeks start Jan 18 / Feb 1 /
        # Feb 15, so each pair is Sunday then the next day's Monday.
        r = run("2026-01-05T09:00",
                "FREQ=WEEKLY;INTERVAL=2;COUNT=6;BYDAY=MO,SU;WKST=SU",
                tz="UTC")
        self.assertEqual(locals_of(r), [
            "2026-01-05", "2026-01-18", "2026-01-19",
            "2026-02-01", "2026-02-02", "2026-02-15"])

    def test_until_before_dtstart_is_empty_but_explained(self):
        # UNTIL earlier than DTSTART: no occurrences, and the ledger
        # names DTSTART itself as excluded PAST_UNTIL, never silent.
        r = run("2026-01-05T09:00", "FREQ=DAILY;UNTIL=20260101", tz="UTC")
        self.assertEqual(r["occurrences"], [])
        self.assertEqual(r["meta"]["stop_reason"], "UNTIL_REACHED")
        self.assertEqual(len(r["ledger"]), 1)
        self.assertEqual(r["ledger"][0]["status"], "excluded")
        self.assertIn("PAST_UNTIL", r["ledger"][0]["reasons"])


    def test_weekly_bymonthday_limits_whole_week(self):
        # No BYDAY: BYMONTHDAY limits all 7 days of each week, it does
        # not pin to DTSTART's weekday. DTSTART Thu 2026-06-11 is
        # always first (consumes COUNT), then the 1sts.
        r = run("2026-06-11T09:00",
                "FREQ=WEEKLY;COUNT=4;BYMONTHDAY=1", tz="UTC")
        self.assertEqual(locals_of(r),
                         ["2026-06-11", "2026-07-01", "2026-08-01",
                          "2026-09-01"])
        r = run("2026-02-12T09:00",
                "FREQ=WEEKLY;COUNT=4;BYMONTHDAY=-1", tz="UTC")
        self.assertEqual(locals_of(r),
                         ["2026-02-12", "2026-02-28", "2026-03-31",
                          "2026-04-30"])


    def test_never_matching_rule_notes_capped(self):
        # 1st Monday can never be the 31st; the empty-streak cap stops
        # the scan after 720 months and per-period notes are capped
        # with a suppressed-count summary, not hundreds of lines.
        r = run("2026-01-15T09:00",
                "FREQ=MONTHLY;COUNT=3;BYMONTHDAY=31;BYDAY=1MO", tz="UTC")
        self.assertLessEqual(len(r["notes"]), 101)
        self.assertIn("suppressed (cap 100)", r["notes"][-1])
        self.assertEqual(r["meta"]["stop_reason"], "EMPTY_STREAK_CAP")

    def test_identical_period_notes_collapse(self):
        # BYSETPOS past the single daily candidate can never match;
        # the same two notes repeat every period and must collapse
        # to one line each plus the suppressed-count summary.
        r = run("2024-09-26T09:00",
                "FREQ=DAILY;INTERVAL=3;COUNT=7;BYSETPOS=3,2", tz="UTC")
        self.assertEqual(len(r["notes"]), 3)
        self.assertIn("BYSETPOS=3 has no candidate", r["notes"][0])
        self.assertIn("BYSETPOS=2 has no candidate", r["notes"][1])
        self.assertIn("suppressed (cap 100)", r["notes"][2])
        self.assertEqual(r["meta"]["stop_reason"], "EMPTY_STREAK_CAP")


class TestDstPolicies(unittest.TestCase):
    NY = "America/New_York"

    def test_spring_forward_gap_shift_forward(self):
        r = run("2026-03-06T02:30", "FREQ=DAILY;COUNT=5", tz=self.NY)
        self.assertIn("2026-03-08T07:30:00Z", utcs_of(r))
        gap = [e for e in r["ledger"]
               if e["candidate_local"].startswith("2026-03-08")][0]
        self.assertEqual(gap["status"], "shifted")
        self.assertIn("DST_GAP_SHIFT_FORWARD", gap["reasons"])
        self.assertEqual(gap["resolved_local"], "2026-03-08T03:30:00")

    def test_spring_forward_gap_shift_backward(self):
        r = run("2026-03-06T02:30", "FREQ=DAILY;COUNT=5", tz=self.NY,
                gap="shift_backward")
        gap = [e for e in r["ledger"]
               if e["candidate_local"].startswith("2026-03-08")][0]
        self.assertEqual(gap["resolved_local"], "2026-03-08T01:30:00")
        self.assertEqual(gap["utc"], "2026-03-08T06:30:00Z")

    def test_spring_forward_gap_reject(self):
        r = run("2026-03-06T02:30", "FREQ=DAILY;COUNT=5", tz=self.NY,
                gap="reject")
        self.assertEqual(len(r["occurrences"]), 4)
        gap = [e for e in r["ledger"]
               if e["candidate_local"].startswith("2026-03-08")][0]
        self.assertEqual(gap["status"], "rejected")

    def test_fall_back_fold_earlier_and_later(self):
        early = run("2026-10-30T01:30", "FREQ=DAILY;COUNT=4", tz=self.NY,
                    fold="earlier")
        late = run("2026-10-30T01:30", "FREQ=DAILY;COUNT=4", tz=self.NY,
                   fold="later")
        self.assertIn("2026-11-01T05:30:00Z", utcs_of(early))  # EDT -04
        self.assertIn("2026-11-01T06:30:00Z", utcs_of(late))   # EST -05

    def test_fall_back_fold_reject(self):
        r = run("2026-10-30T01:30", "FREQ=DAILY;COUNT=4", tz=self.NY,
                fold="reject")
        self.assertEqual(len(r["occurrences"]), 3)

    def test_lord_howe_half_hour_dst(self):
        # Australia/Lord_Howe shifts only 30 minutes: 2026-10-04 02:00
        # becomes 02:30. A 02:15 wall time is inside the gap.
        r = run("2026-10-03T02:15", "FREQ=DAILY;COUNT=3",
                tz="Australia/Lord_Howe")
        gap = [e for e in r["ledger"]
               if e["candidate_local"].startswith("2026-10-04")][0]
        self.assertEqual(gap["status"], "shifted")
        self.assertEqual(gap["resolved_local"], "2026-10-04T02:45:00")

    def test_apia_skipped_day_2011(self):
        # Pacific/Apia skipped 2011-12-30 entirely (UTC-10 -> UTC+14).
        r = run("2011-12-29T10:00", "FREQ=DAILY;COUNT=4",
                tz="Pacific/Apia", gap="reject")
        self.assertEqual(locals_of(r),
                         ["2011-12-29", "2011-12-31", "2012-01-01"])
        skipped = [e for e in r["ledger"]
                   if e["candidate_local"].startswith("2011-12-30")][0]
        self.assertEqual(skipped["status"], "rejected")

    def test_apia_shift_forward_collides_with_next_day(self):
        # Shifting the skipped 2011-12-30 forward 24h lands exactly on
        # the 12-31 candidate's instant: one occurrence, and the ledger
        # names the loser DUPLICATE_INSTANT instead of double-counting.
        r = run("2011-12-29T09:00", "FREQ=DAILY;COUNT=4",
                tz="Pacific/Apia")
        self.assertEqual(locals_of(r),
                         ["2011-12-29", "2011-12-31", "2012-01-01"])
        self.assertEqual(utcs_of(r).count("2011-12-30T19:00:00Z"), 1)
        dup = [e for e in r["ledger"]
               if "DUPLICATE_INSTANT" in e["reasons"]]
        self.assertEqual(len(dup), 1)
        self.assertTrue(dup[0]["candidate_local"].startswith("2011-12-31"))
        shifted = [e for e in r["ledger"] if e["status"] == "shifted"]
        self.assertEqual(len(shifted), 1)
        self.assertEqual(shifted[0]["resolved_local"],
                         "2011-12-31T09:00:00")

    def test_dst_policy_applies_to_dtstart_and_rdate(self):
        # DTSTART inside the gap is shifted and named, not exempted.
        r = run("2026-03-08T02:30", "FREQ=DAILY;COUNT=2", tz=self.NY)
        self.assertEqual(r["occurrences"][0]["local"],
                         "2026-03-08T03:30:00")
        self.assertIn("DST_GAP_SHIFT_FORWARD",
                      r["occurrences"][0]["reasons"])
        # An RDATE inside a fold under fold=reject is rejected in the
        # ledger; the rule occurrence is untouched.
        r = run("2026-10-30T09:00", "FREQ=DAILY;COUNT=1", tz=self.NY,
                rdates=["2026-11-01T01:30"], fold="reject")
        self.assertEqual(locals_of(r), ["2026-10-30"])
        rejected = [e for e in r["ledger"] if e["status"] == "rejected"]
        self.assertEqual(len(rejected), 1)
        self.assertIn("RDATE", rejected[0]["reasons"])
        self.assertIn("DST_FOLD_REJECTED", rejected[0]["reasons"])

    def test_kathmandu_quarter_offset(self):
        r = run("2026-01-01T09:00", "FREQ=DAILY;COUNT=1",
                tz="Asia/Kathmandu")
        self.assertEqual(r["occurrences"][0]["utc_offset"], "+05:45")
        self.assertEqual(r["occurrences"][0]["utc"], "2026-01-01T03:15:00Z")

    def test_berlin_gap(self):
        # Europe/Berlin 2026-03-29 02:00 -> 03:00.
        r = run("2026-03-28T02:30", "FREQ=DAILY;COUNT=3",
                tz="Europe/Berlin")
        self.assertIn("2026-03-29T01:30:00Z", utcs_of(r))

    def test_chatham_three_quarter_offset_dst(self):
        # Pacific/Chatham: DST +13:45 ends 2026-04-05 03:45 -> 02:45,
        # so 03:00 that day is a fold; DST resumes 2026-09-27
        # 02:45 -> 03:45, so 03:00 that day is a gap.
        fold = run("2026-04-04T03:00", "FREQ=DAILY;COUNT=3",
                   tz="Pacific/Chatham")
        self.assertEqual(utcs_of(fold), ["2026-04-03T13:15:00Z",
                                         "2026-04-04T13:15:00Z",
                                         "2026-04-05T14:15:00Z"])
        self.assertIn("DST_FOLD_EARLIER",
                      fold["occurrences"][1]["reasons"])
        gap = run("2026-09-26T03:00", "FREQ=DAILY;COUNT=3",
                  tz="Pacific/Chatham")
        self.assertEqual(gap["occurrences"][1]["local"],
                         "2026-09-27T04:00:00")
        self.assertEqual(gap["occurrences"][1]["utc"],
                         "2026-09-26T14:15:00Z")
        self.assertIn("DST_GAP_SHIFT_FORWARD",
                      gap["occurrences"][1]["reasons"])

    def test_santiago_midnight_transition(self):
        # America/Santiago transitions at 24:00: DST starts
        # 2026-09-05 24:00 -> 2026-09-06 01:00 (00:30 is a gap) and
        # ends 2026-04-04 24:00 -> 23:00 (23:30 repeats, a fold).
        gap = run("2026-09-05T00:30", "FREQ=DAILY;COUNT=3",
                  tz="America/Santiago")
        self.assertEqual(gap["occurrences"][1]["local"],
                         "2026-09-06T01:30:00")
        self.assertEqual(gap["occurrences"][1]["utc"],
                         "2026-09-06T04:30:00Z")
        fold = run("2026-04-04T23:30", "FREQ=DAILY;COUNT=3",
                   tz="America/Santiago")
        self.assertEqual(utcs_of(fold), ["2026-04-05T02:30:00Z",
                                         "2026-04-06T03:30:00Z",
                                         "2026-04-07T03:30:00Z"])
        self.assertIn("DST_FOLD_EARLIER",
                      fold["occurrences"][0]["reasons"])

    def test_casablanca_negative_dst_ramadan(self):
        # Africa/Casablanca keeps +01:00 year-round except Ramadan,
        # when clocks fall back to +00:00: 2026-02-15 03:00 -> 02:00
        # (02:30 is a fold) and return 2026-03-22 02:00 -> 03:00
        # (02:30 is a gap). Negative DST must not invert the policies.
        fold = run("2026-02-14T02:30", "FREQ=DAILY;COUNT=3",
                   tz="Africa/Casablanca")
        self.assertEqual(utcs_of(fold), ["2026-02-14T01:30:00Z",
                                         "2026-02-15T01:30:00Z",
                                         "2026-02-16T02:30:00Z"])
        self.assertIn("DST_FOLD_EARLIER",
                      fold["occurrences"][1]["reasons"])
        gap = run("2026-03-21T02:30", "FREQ=DAILY;COUNT=3",
                  tz="Africa/Casablanca")
        self.assertEqual(gap["occurrences"][1]["local"],
                         "2026-03-22T03:30:00")
        self.assertEqual(gap["occurrences"][1]["utc"],
                         "2026-03-22T02:30:00Z")
        self.assertIn("DST_GAP_SHIFT_FORWARD",
                      gap["occurrences"][1]["reasons"])


class TestExdateRdateDtstart(unittest.TestCase):
    def test_exdate_removes_but_consumes_count(self):
        r = run("2026-01-01T09:00", "FREQ=DAILY;COUNT=5",
                exdates=["2026-01-03T09:00"])
        self.assertEqual(locals_of(r), ["2026-01-01", "2026-01-02",
                                        "2026-01-04", "2026-01-05"])
        removed = [e for e in r["ledger"] if "EXDATE_REMOVED" in e["reasons"]]
        self.assertEqual(len(removed), 1)

    def test_exdate_matching_gap_shifted_local_removes(self):
        # New York 2026-03-08 02:30 does not exist; the occurrence is
        # printed as 03:30 local. An EXDATE copied from that printed
        # time must remove it, not silently no-op.
        r = run("2026-03-07T02:30", "FREQ=DAILY;COUNT=3",
                tz="America/New_York", exdates=["2026-03-08T03:30"])
        self.assertEqual(locals_of(r), ["2026-03-07", "2026-03-09"])
        removed = [e for e in r["ledger"]
                   if "EXDATE_MATCHED_RESOLVED_LOCAL" in e["reasons"]]
        self.assertEqual(len(removed), 1)
        self.assertEqual(removed[0]["utc"], "2026-03-08T07:30:00Z")
        self.assertEqual(r["notes"], [])

    def test_unmatched_exdate_is_noted_not_silent(self):
        r = run("2026-01-01T09:00", "FREQ=DAILY;COUNT=3", tz="UTC",
                exdates=["2026-02-01T09:00"])
        self.assertEqual(len(r["occurrences"]), 3)
        self.assertEqual(len(r["notes"]), 1)
        self.assertIn("2026-02-01T09:00:00", r["notes"][0])
        self.assertIn("matched no candidate", r["notes"][0])

    def test_rdate_adds_without_consuming_count(self):
        r = run("2026-01-01T09:00", "FREQ=DAILY;COUNT=2",
                rdates=["2026-02-14T09:00"])
        self.assertEqual(locals_of(r),
                         ["2026-01-01", "2026-01-02", "2026-02-14"])

    def test_rdate_after_until_still_joins(self):
        # UNTIL bounds the RRULE only; RDATE is a separate recurrence
        # date (RFC 5545 3.8.5.2), so it survives past UNTIL.
        r = run("2026-01-01T09:00", "FREQ=DAILY;UNTIL=20260103",
                tz="UTC", rdates=["2026-01-10T09:00"])
        self.assertEqual(locals_of(r), ["2026-01-01", "2026-01-02",
                                        "2026-01-03", "2026-01-10"])
        self.assertIn("RDATE", r["occurrences"][-1]["reasons"])

    def test_rdate_after_until_still_removed_by_exdate(self):
        r = run("2026-01-01T09:00", "FREQ=DAILY;UNTIL=20260103",
                tz="UTC", rdates=["2026-01-10T09:00"],
                exdates=["2026-01-10T09:00"])
        self.assertEqual(locals_of(r),
                         ["2026-01-01", "2026-01-02", "2026-01-03"])
        removed = [e for e in r["ledger"]
                   if "EXDATE_REMOVED" in e["reasons"]]
        self.assertEqual(len(removed), 1)

    def test_rdate_duplicate_instant_excluded(self):
        r = run("2026-01-01T09:00", "FREQ=DAILY;COUNT=2",
                rdates=["2026-01-02T09:00"])
        self.assertEqual(len(r["occurrences"]), 2)
        dup = [e for e in r["ledger"] if "DUPLICATE_INSTANT" in e["reasons"]]
        self.assertEqual(len(dup), 1)

    def test_dtstart_not_matching_rule_is_first_and_explained(self):
        # DTSTART Wednesday, rule says Mondays only.
        r = run("2026-01-07T09:00", "FREQ=WEEKLY;BYDAY=MO;COUNT=3",
                tz="UTC")
        self.assertEqual(locals_of(r),
                         ["2026-01-07", "2026-01-12", "2026-01-19"])
        self.assertIn("DTSTART_NOT_MATCHING_RULE",
                      r["occurrences"][0]["reasons"])

    def test_before_dtstart_candidates_explained(self):
        r = run("2026-01-07T09:00", "FREQ=WEEKLY;BYDAY=MO,WE;COUNT=3",
                tz="UTC")
        before = [e for e in r["ledger"] if "BEFORE_DTSTART" in e["reasons"]]
        self.assertEqual(len(before), 1)  # Monday Jan 5 of the first week
        self.assertEqual(locals_of(r),
                         ["2026-01-07", "2026-01-12", "2026-01-14"])


class TestHostileInput(unittest.TestCase):
    BAD_RULES = [
        ("", "EMPTY_RULE"),
        ("   ", "EMPTY_RULE"),
        ("FREQ=HOURLY;COUNT=3", "UNSUPPORTED_FREQ"),
        ("FREQ=MINUTELY", "UNSUPPORTED_FREQ"),
        ("FREQ=SECONDLY", "UNSUPPORTED_FREQ"),
        ("COUNT=5", "MISSING_FREQ"),
        ("FREQ=DAILY;COUNT=5;UNTIL=20260101", "COUNT_AND_UNTIL"),
        ("FREQ=DAILY;COUNT=0", "OUT_OF_RANGE"),
        ("FREQ=DAILY;COUNT=-3", "OUT_OF_RANGE"),
        ("FREQ=DAILY;COUNT=999999", "OUT_OF_RANGE"),
        ("FREQ=DAILY;COUNT=abc", "BAD_INTEGER"),
        ("FREQ=DAILY;COUNT=3.5", "BAD_INTEGER"),
        ("FREQ=DAILY;INTERVAL=0", "OUT_OF_RANGE"),
        ("FREQ=DAILY;INTERVAL=-1", "OUT_OF_RANGE"),
        ("FREQ=DAILY;BYHOUR=9", "UNSUPPORTED_TOKEN"),
        ("FREQ=DAILY;BYMINUTE=30", "UNSUPPORTED_TOKEN"),
        ("FREQ=DAILY;BYWEEKNO=20", "UNSUPPORTED_TOKEN"),
        ("FREQ=YEARLY;BYYEARDAY=100", "UNSUPPORTED_TOKEN"),
        ("FREQ=DAILY;BYEASTER=1", "UNSUPPORTED_TOKEN"),
        ("FREQ=DAILY;FOO=BAR", "UNKNOWN_KEY"),
        ("freq=daily;count=3", "LOWERCASE_KEY"),
        ("FREQ=DAILY;FREQ=WEEKLY", "DUPLICATE_KEY"),
        ("FREQ=DAILY;;COUNT=3", "EMPTY_PART"),
        ("FREQ=DAILY;", "EMPTY_PART"),
        ("FREQDAILY", "BAD_PART"),
        ("FREQ=", "BAD_PART"),
        ("=DAILY", "BAD_PART"),
        ("FREQ=DAILY;COUNT==3", "BAD_PART"),
        ("FREQ =DAILY", "WHITESPACE"),
        ("FREQ=DAILY; COUNT=3", "WHITESPACE"),
        ("FREQ=DAILY;BYDAY=XX", "BAD_BYDAY"),
        ("FREQ=DAILY;BYDAY=1MO", "ORDINAL_BYDAY_FREQ"),
        ("FREQ=WEEKLY;BYDAY=-1FR", "ORDINAL_BYDAY_FREQ"),
        ("FREQ=MONTHLY;BYDAY=0MO", "OUT_OF_RANGE"),
        ("FREQ=MONTHLY;BYDAY=54MO", "OUT_OF_RANGE"),
        ("FREQ=DAILY;BYDAY=MO,MO", "DUPLICATE_VALUE"),
        ("FREQ=DAILY;BYMONTH=13", "OUT_OF_RANGE"),
        ("FREQ=DAILY;BYMONTH=0", "OUT_OF_RANGE"),
        ("FREQ=MONTHLY;BYMONTHDAY=0", "OUT_OF_RANGE"),
        ("FREQ=MONTHLY;BYMONTHDAY=32", "OUT_OF_RANGE"),
        ("FREQ=MONTHLY;BYSETPOS=0", "OUT_OF_RANGE"),
        ("FREQ=DAILY;UNTIL=20260230", "BAD_DATE"),
        ("FREQ=DAILY;UNTIL=2026-01-01", "BAD_UNTIL"),
        ("FREQ=DAILY;UNTIL=20260101T250000Z", "BAD_DATE"),
        ("FREQ=DAILY;UNTIL=20260101T090000", "BAD_UNTIL"),
        ("FREQ=DAILY;WKST=XX", "BAD_WKST"),
        ("FREQ=DAILY;BYMONTH=1,,2", "EMPTY_LIST_ITEM"),
        ("FREQ=DAILY;COUNT=+5x", "BAD_INTEGER"),
        ("FREQ=DAILY;COUNT=+5", "BAD_INTEGER"),
        ("FREQ=DAILY;INTERVAL=+2;COUNT=3", "BAD_INTEGER"),
        ("FREQ=DAILY;BYMONTH=+3;COUNT=3", "BAD_INTEGER"),
        ("FREQ=DAILY;COUNT=999999999999999999999", "OUT_OF_RANGE"),
    ]

    def test_bad_rules_rejected_with_codes(self):
        for text, code in self.BAD_RULES:
            with self.subTest(rule=text):
                with self.assertRaises(OccuraError) as ctx:
                    parse_rrule(text)
                self.assertEqual(ctx.exception.code, code)

    def test_explicit_plus_allowed_where_rfc_grammar_is_signed(self):
        # BYMONTHDAY/BYSETPOS/BYDAY ordinals allow [plus/minus] in
        # RFC 5545, unlike unsigned COUNT/INTERVAL/BYMONTH above.
        rule = parse_rrule(
            "FREQ=MONTHLY;BYMONTHDAY=+15;BYDAY=+1MO;BYSETPOS=+1;COUNT=3")
        self.assertEqual(rule.bymonthday, (15,))
        self.assertEqual(rule.bysetpos, (1,))
        self.assertEqual(rule.byday[0].ordinal, 1)

    def test_huge_rule_rejected(self):
        with self.assertRaises(OccuraError) as ctx:
            parse_rrule("FREQ=DAILY;BYDAY=" + "MO," * 5000)
        self.assertEqual(ctx.exception.code, "INPUT_TOO_LARGE")

    def test_non_ascii_rejected(self):
        with self.assertRaises(OccuraError) as ctx:
            parse_rrule("FREQ=DAILY;COUNT=٣")
        self.assertEqual(ctx.exception.code, "NON_ASCII")

    BAD_SPECS = [
        ({"tz": "UTC", "rrule": "FREQ=DAILY"}, "MISSING_FIELD"),
        ({"dtstart": "2026-01-01T09:00", "rrule": "FREQ=DAILY"},
         "MISSING_FIELD"),
        ({"dtstart": "2026-01-01T09:00", "tz": "UTC"}, "MISSING_FIELD"),
        ({"dtstart": "2026-02-30T09:00", "tz": "UTC",
          "rrule": "FREQ=DAILY"}, "BAD_DATE"),
        ({"dtstart": "2026-01-01 09:00", "tz": "UTC",
          "rrule": "FREQ=DAILY"}, "BAD_DATETIME"),
        ({"dtstart": "2026-01-01T09:00Z", "tz": "UTC",
          "rrule": "FREQ=DAILY"}, "BAD_DATETIME"),
        ({"dtstart": "2026-01-01T09:00+07:00", "tz": "UTC",
          "rrule": "FREQ=DAILY"}, "BAD_DATETIME"),
        ({"dtstart": "2026-01-01T09:00", "tz": "Mars/Olympus",
          "rrule": "FREQ=DAILY"}, "UNKNOWN_TIMEZONE"),
        ({"dtstart": "2026-01-01T09:00", "tz": "../etc/passwd",
          "rrule": "FREQ=DAILY"}, "BAD_TIMEZONE"),
        ({"dtstart": "2026-01-01T09:00", "tz": "UTC",
          "rrule": "FREQ=DAILY", "gap": "ignore"}, "BAD_POLICY"),
        ({"dtstart": "2026-01-01T09:00", "tz": "UTC",
          "rrule": "FREQ=DAILY", "fold": "both"}, "BAD_POLICY"),
        ({"dtstart": "2026-01-01T09:00", "tz": "UTC",
          "rrule": "FREQ=DAILY", "limit": 0}, "OUT_OF_RANGE"),
        ({"dtstart": "2026-01-01T09:00", "tz": "UTC",
          "rrule": "FREQ=DAILY", "limit": True}, "BAD_TYPE"),
        ({"dtstart": "2026-01-01T09:00", "tz": "UTC",
          "rrule": "FREQ=DAILY", "surprise": 1}, "UNKNOWN_FIELD"),
        ({"dtstart": "2026-01-01T09:00", "tz": "UTC",
          "rrule": "FREQ=DAILY;COUNT=2",
          "exdates": ["2026-01-01T09:00", "2026-01-01T09:00"]},
         "DUPLICATE_VALUE"),
    ]

    def test_bad_specs_rejected_with_codes(self):
        for spec, code in self.BAD_SPECS:
            with self.subTest(spec=spec):
                with self.assertRaises(OccuraError) as ctx:
                    expand(spec)
                self.assertEqual(ctx.exception.code, code)


class TestPropertiesAndDifferential(unittest.TestCase):
    def test_daily_differential_against_brute_force(self):
        # Independent oracle: plain date arithmetic, no shared code.
        rng = random.Random(20261219)
        for _ in range(300):
            start = date(2024, 1, 1) + timedelta(days=rng.randrange(700))
            interval = rng.choice([1, 2, 3, 7])
            count = rng.randrange(1, 60)
            r = run(f"{start.isoformat()}T08:15",
                    f"FREQ=DAILY;INTERVAL={interval};COUNT={count}",
                    tz="UTC")
            expected = [(start + timedelta(days=interval * i)).isoformat()
                        for i in range(count)]
            self.assertEqual(locals_of(r), expected)

    def test_weekly_byday_differential(self):
        rng = random.Random(42)
        names = ["MO", "TU", "WE", "TH", "FR", "SA", "SU"]
        for _ in range(200):
            start = date(2025, 1, 6) + timedelta(weeks=rng.randrange(50))
            # start is a Monday; pick a weekday set containing Monday so
            # DTSTART matches the rule.
            chosen = sorted(rng.sample(range(7), rng.randrange(1, 4)) + [0])
            chosen = sorted(set(chosen))
            byday = ",".join(names[d] for d in chosen)
            count = rng.randrange(1, 30)
            r = run(f"{start.isoformat()}T08:15",
                    f"FREQ=WEEKLY;BYDAY={byday};COUNT={count}", tz="UTC")
            expected = []
            day = start
            while len(expected) < count:
                if day.weekday() in chosen:
                    expected.append(day.isoformat())
                day += timedelta(days=1)
            self.assertEqual(locals_of(r), expected)

    def test_monthly_ordinal_byday_differential(self):
        # Independent oracle via calendar.monthrange: the nth (or nth-last)
        # weekday of each month, skipping months that lack a 5th such day.
        rng = random.Random(20261220)
        names = ["MO", "TU", "WE", "TH", "FR", "SA", "SU"]

        def oracle(year, month, ordinal, weekday):
            ndays = calendar.monthrange(year, month)[1]
            hits = [d for d in range(1, ndays + 1)
                    if date(year, month, d).weekday() == weekday]
            if ordinal > 0:
                return hits[ordinal - 1] if len(hits) >= ordinal else None
            return hits[ordinal] if len(hits) >= -ordinal else None

        for _ in range(200):
            ordinal = rng.choice([1, 2, 3, 4, 5, -1, -2, -3, -4, -5])
            weekday = rng.randrange(7)
            count = rng.randrange(1, 13)
            year, month = 2024 + rng.randrange(4), rng.randrange(1, 13)
            expected = []
            while len(expected) < count:
                day = oracle(year, month, ordinal, weekday)
                if day is not None:
                    expected.append(date(year, month, day).isoformat())
                year, month = (year + month // 12, month % 12 + 1)
            r = run(f"{expected[0]}T08:15",
                    f"FREQ=MONTHLY;BYDAY={ordinal}{names[weekday]};"
                    f"COUNT={count}", tz="UTC")
            self.assertEqual(locals_of(r), expected)

    def test_occurrences_sorted_unique_and_ledger_covers_candidates(self):
        rng = random.Random(7)
        rules = [
            "FREQ=DAILY;COUNT=90",
            "FREQ=WEEKLY;BYDAY=MO,WE,FR;COUNT=40",
            "FREQ=MONTHLY;BYDAY=-1FR;COUNT=24",
            "FREQ=MONTHLY;BYMONTHDAY=1,15,-1;COUNT=36",
            "FREQ=YEARLY;BYMONTH=3,11;BYDAY=2SU;COUNT=10",
        ]
        for rule in rules:
            for tz in ["America/New_York", "Europe/Berlin",
                       "Australia/Lord_Howe", "Asia/Jakarta"]:
                r = run("2026-01-05T02:30", rule, tz=tz)
                utcs = utcs_of(r)
                self.assertEqual(utcs, sorted(utcs))
                self.assertEqual(len(utcs), len(set(utcs)))
                included = [e for e in r["ledger"]
                            if e["status"] in ("included", "shifted")]
                self.assertEqual(len(included), len(utcs))

    def test_unbounded_rule_stops_at_limit(self):
        r = run("2026-01-01T09:00", "FREQ=DAILY", limit=25)
        self.assertEqual(len(r["occurrences"]), 25)
        self.assertEqual(r["meta"]["stop_reason"], "LIMIT_REACHED")
        self.assertFalse(r["meta"]["exhausted"])

    def test_never_matching_rule_terminates(self):
        # Feb 30 never exists; UNTIL bounds the scan.
        r = run("2026-01-01T09:00",
                "FREQ=YEARLY;BYMONTH=2;BYMONTHDAY=30;UNTIL=20301231",
                tz="UTC")
        # Only the forced DTSTART remains.
        self.assertEqual(locals_of(r), ["2026-01-01"])

    def test_impossible_weekly_bysetpos_stops_fast(self):
        # One candidate a week can never fill BYSETPOS=2; the empty-streak
        # cap must name itself instead of scanning 100,000 weeks.
        r = run("2026-08-10T09:00",
                "FREQ=WEEKLY;COUNT=6;BYMONTHDAY=15;BYSETPOS=2", tz="UTC")
        self.assertEqual(r["meta"]["stop_reason"], "EMPTY_STREAK_CAP")
        self.assertEqual(locals_of(r), ["2026-08-10"])

    def test_sparse_leap_day_survives_empty_streak_cap(self):
        # Legitimate sparse gap: Feb 29 every four years (daily scan).
        r = run("2028-02-29T09:00",
                "FREQ=DAILY;COUNT=3;BYMONTH=2;BYMONTHDAY=29", tz="UTC")
        self.assertEqual(locals_of(r),
                         ["2028-02-29", "2032-02-29", "2036-02-29"])


class TestLimitTruncationLedger(unittest.TestCase):
    def test_truncated_occurrences_are_named_in_ledger(self):
        # limit cuts the returned set; the ledger must not still call
        # the cut occurrences "included".
        r = run("2026-01-01T09:00", "FREQ=DAILY;COUNT=5", tz="UTC",
                limit=2)
        self.assertEqual(locals_of(r), ["2026-01-01", "2026-01-02"])
        self.assertTrue(r["meta"]["truncated_to_limit"])
        by_day = {e["candidate_local"][:10]: e for e in r["ledger"]}
        self.assertEqual(by_day["2026-01-02"]["status"], "included")
        for day in ("2026-01-03", "2026-01-04", "2026-01-05"):
            self.assertEqual(by_day[day]["status"], "excluded")
            self.assertIn("TRUNCATED_TO_LIMIT", by_day[day]["reasons"])

    def test_truncation_follows_sorted_order_with_rdate(self):
        # An early RDATE sorts first, so the rule occurrence it pushes
        # past the limit is the one named truncated, not the RDATE.
        r = run("2026-01-10T09:00", "FREQ=DAILY;COUNT=2", tz="UTC",
                rdates=["2026-01-01T09:00"], limit=2)
        self.assertEqual(locals_of(r), ["2026-01-01", "2026-01-10"])
        by_day = {e["candidate_local"][:10]: e for e in r["ledger"]}
        self.assertEqual(by_day["2026-01-01"]["status"], "included")
        self.assertEqual(by_day["2026-01-11"]["status"], "excluded")
        self.assertIn("TRUNCATED_TO_LIMIT",
                      by_day["2026-01-11"]["reasons"])


class TestFuzzer(unittest.TestCase):
    def test_random_garbage_never_crashes(self):
        rng = random.Random(1234)
        alphabet = string.ascii_uppercase + string.digits + "=;,+-TZ:/ "
        for _ in range(5000):
            text = "".join(rng.choice(alphabet)
                           for _ in range(rng.randrange(0, 60)))
            try:
                parse_rrule(text)
            except OccuraError:
                pass
            # Any other exception type fails the test by escaping.

    def test_mutated_valid_rules_never_crash(self):
        rng = random.Random(99)
        base = "FREQ=MONTHLY;INTERVAL=2;BYDAY=-1FR;COUNT=12"
        for _ in range(5000):
            chars = list(base)
            for _ in range(rng.randrange(1, 4)):
                i = rng.randrange(len(chars))
                chars[i] = rng.choice(string.ascii_uppercase + "=;,0123456789")
            try:
                rule = parse_rrule("".join(chars))
            except OccuraError:
                continue
            # A mutated rule that still parses must expand safely.
            result = expand({"dtstart": "2026-01-30T09:00", "tz": "UTC",
                             "rrule": "".join(chars), "limit": 50})
            self.assertLessEqual(len(result["occurrences"]), 50)
            self.assertIsNotNone(rule)


class TestMixedByDay(unittest.TestCase):
    def test_ordinal_and_plain_byday_union_monthly(self):
        # Each BYDAY value expands within the month (RFC 5545): plain TU is
        # every Tuesday, -1SU is the last Sunday; the set is their union.
        # (dateutil returns [] here -- it intersects its two internal
        # filters -- so this expectation is hand-derived, not oracle-copied.)
        # Jan 2026 Tuesdays: 6/13/20/27; last Sunday: 25. DTSTART (Mon 5th)
        # is the documented always-first instance.
        r = run("2026-01-05T09:00", "FREQ=MONTHLY;COUNT=7;BYDAY=-1SU,TU",
                tz="UTC")
        self.assertEqual(locals_of(r), [
            "2026-01-05", "2026-01-06", "2026-01-13", "2026-01-20",
            "2026-01-25", "2026-01-27", "2026-02-03"])


class TestByLimitAndExpand(unittest.TestCase):
    """RFC 5545 table: BYxxx limits or expands depending on FREQ."""

    def test_daily_byday_and_bymonthday_limit(self):
        # 2026-01-02 is a Friday; BYDAY limits DAILY to weekdays, so the
        # weekend of Jan 3-4 is skipped, not counted.
        r = run("2026-01-02T09:00",
                "FREQ=DAILY;COUNT=6;BYDAY=MO,TU,WE,TH,FR", tz="UTC")
        self.assertEqual(locals_of(r), [
            "2026-01-02", "2026-01-05", "2026-01-06", "2026-01-07",
            "2026-01-08", "2026-01-09"])
        # BYMONTHDAY=1,-1 limits DAILY to first/last day of each month
        # (Feb 2026 has 28 days).
        r = run("2026-01-31T09:00",
                "FREQ=DAILY;COUNT=5;BYMONTHDAY=1,-1", tz="UTC")
        self.assertEqual(locals_of(r), [
            "2026-01-31", "2026-02-01", "2026-02-28", "2026-03-01",
            "2026-03-31"])

    def test_bymonth_limits_monthly_and_weekly(self):
        # BYMONTH limits MONTHLY: only Jan/Mar fire, other months are
        # skipped without consuming COUNT.
        r = run("2026-01-15T09:00",
                "FREQ=MONTHLY;COUNT=5;BYMONTH=1,3", tz="UTC")
        self.assertEqual(locals_of(r), [
            "2026-01-15", "2026-03-15", "2027-01-15", "2027-03-15",
            "2028-01-15"])
        # Combined with ordinal BYDAY: last Friday of Feb/Apr/Jun only
        # (Apr 30 2026 is Thu -> last Fri 24th; Jun 30 Tue -> 26th;
        # Feb 28 2027 Sun -> 26th).
        r = run("2026-02-27T09:00",
                "FREQ=MONTHLY;COUNT=4;BYDAY=-1FR;BYMONTH=2,4,6", tz="UTC")
        self.assertEqual(locals_of(r), [
            "2026-02-27", "2026-04-24", "2026-06-26", "2027-02-26"])
        # BYMONTH limits WEEKLY the same way: Mondays in January only.
        r = run("2026-01-26T09:00",
                "FREQ=WEEKLY;COUNT=5;BYMONTH=1", tz="UTC")
        self.assertEqual(locals_of(r), [
            "2026-01-26", "2027-01-04", "2027-01-11", "2027-01-18",
            "2027-01-25"])

    def test_yearly_bymonthday_without_bymonth_expands_all_months(self):
        # Without BYMONTH, BYMONTHDAY=-1 expands within the year: the
        # last day of every month (2026 month lengths hand-checked).
        r = run("2026-01-31T09:00",
                "FREQ=YEARLY;COUNT=13;BYMONTHDAY=-1", tz="UTC")
        self.assertEqual(locals_of(r), [
            "2026-01-31", "2026-02-28", "2026-03-31", "2026-04-30",
            "2026-05-31", "2026-06-30", "2026-07-31", "2026-08-31",
            "2026-09-30", "2026-10-31", "2026-11-30", "2026-12-31",
            "2027-01-31"])


    def test_yearly_bysetpos_selects_within_year_set(self):
        # BYSETPOS positions are taken inside one FREQ period's
        # candidate set (RFC 5545 3.3.10): for YEARLY that set spans
        # the whole year, so -1 over {Jan 15, Feb 15} is Feb 15 and
        # 1 is Jan 15, every year -- not one pick per month.
        r = run("2026-02-15T09:00",
                "FREQ=YEARLY;BYMONTH=1,2;BYMONTHDAY=15;BYSETPOS=-1;COUNT=3",
                tz="UTC")
        self.assertEqual(locals_of(r),
                         ["2026-02-15", "2027-02-15", "2028-02-15"])
        r = run("2026-01-15T09:00",
                "FREQ=YEARLY;BYMONTH=1,2;BYMONTHDAY=15;BYSETPOS=1;COUNT=2",
                tz="UTC")
        self.assertEqual(locals_of(r), ["2026-01-15", "2027-01-15"])

    def test_generated_by_rule_never_exceeds_count(self):
        # DTSTART (Mon 2026-01-05) does not match BYSETPOS=-1 over
        # Mon-Fri, so it is inserted at the head and consumes one
        # COUNT slot: Fridays Jan 9/16 stay, Jan 23 is dropped, and
        # meta must report generated_by_rule == COUNT, not COUNT+1.
        r = run("2026-01-05T09:00",
                "FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR;BYSETPOS=-1;COUNT=3",
                tz="UTC")
        self.assertEqual(locals_of(r),
                         ["2026-01-05", "2026-01-09", "2026-01-16"])
        self.assertEqual(r["meta"]["generated_by_rule"], 3)
        self.assertEqual(r["meta"]["returned"], 3)
        dropped = [e for e in r["ledger"]
                   if "COUNT_CONSUMED_BY_DTSTART" in e["reasons"]]
        self.assertEqual(len(dropped), 1)

    def test_utc_instant_zero_padded_below_year_1000(self):
        # Local side prints 0001-01-01; the UTC instant must match
        # that width instead of strftime's unpadded 1-01-01...Z.
        r = run("0001-01-01T09:00", "FREQ=DAILY;COUNT=2", tz="UTC")
        self.assertEqual([o["utc"] for o in r["occurrences"]],
                         ["0001-01-01T09:00:00Z", "0001-01-02T09:00:00Z"])

    def test_rdate_resolves_through_dst_policies(self):
        # An RDATE is a candidate like any other: inside the New York
        # spring-forward gap (2026-03-08 02:30 does not exist) it is
        # shifted forward and the ledger says so; inside the autumn
        # fold (2026-11-01 01:30 happens twice) fold=earlier picks
        # the EDT (-04:00) instant, 05:30Z.
        r = run("2026-03-06T09:00", "FREQ=DAILY;COUNT=2",
                tz="America/New_York", rdates=["2026-03-08T02:30"])
        self.assertEqual([o["local"] for o in r["occurrences"]],
                         ["2026-03-06T09:00:00", "2026-03-07T09:00:00",
                          "2026-03-08T03:30:00"])
        gap = [e for e in r["ledger"] if "RDATE" in e["reasons"]]
        self.assertEqual(gap[0]["status"], "shifted")
        self.assertIn("DST_GAP_SHIFT_FORWARD", gap[0]["reasons"])
        r = run("2026-10-30T09:00", "FREQ=DAILY;COUNT=2",
                tz="America/New_York", rdates=["2026-11-01T01:30"])
        self.assertEqual(r["occurrences"][-1]["utc"],
                         "2026-11-01T05:30:00Z")
        fold = [e for e in r["ledger"] if "RDATE" in e["reasons"]]
        self.assertIn("DST_FOLD_EARLIER", fold[0]["reasons"])

    def test_year_overflow_stops_named_not_silent(self):
        # COUNT=5 from 9999-12-30 can only yield 2 representable
        # days; the shortfall must be named, not silently truncated.
        r = run("9999-12-30T09:00", "FREQ=DAILY;COUNT=5", tz="UTC")
        self.assertEqual(locals_of(r), ["9999-12-30", "9999-12-31"])
        self.assertEqual(r["meta"]["stop_reason"], "YEAR_OVERFLOW")
        self.assertTrue(r["meta"]["exhausted"])
        self.assertFalse(r["meta"]["truncated_to_limit"])

    def test_huge_interval_year_overflow_stops_named(self):
        # INTERVAL=9999 pushes the second yearly period past 9999:
        # one occurrence, named stop, no crash, no hang.
        r = run("2026-01-01T09:00",
                "FREQ=YEARLY;INTERVAL=9999;COUNT=3", tz="UTC")
        self.assertEqual(locals_of(r), ["2026-01-01"])
        self.assertEqual(r["meta"]["stop_reason"], "YEAR_OVERFLOW")
        self.assertEqual(r["meta"]["generated_by_rule"], 1)

    def test_exdate_can_remove_dtstart_itself(self):
        # EXDATE naming DTSTART removes it and still consumes its
        # COUNT slot: COUNT=3 yields only Jan 2 and Jan 3.
        r = run("2026-01-01T09:00", "FREQ=DAILY;COUNT=3",
                exdates=["2026-01-01T09:00"])
        self.assertEqual(locals_of(r), ["2026-01-02", "2026-01-03"])
        self.assertEqual(r["meta"]["generated_by_rule"], 3)
        first = r["ledger"][0]
        self.assertEqual(first["status"], "excluded")
        self.assertIn("DTSTART", first["reasons"])
        self.assertIn("EXDATE_REMOVED", first["reasons"])

    def test_rdate_before_dtstart_joins_sorted(self):
        # An RDATE earlier than DTSTART is not dropped: it joins
        # the set and occurrences stay sorted by instant.
        r = run("2026-01-10T09:00", "FREQ=DAILY;COUNT=2",
                rdates=["2026-01-01T09:00"])
        self.assertEqual(locals_of(r),
                         ["2026-01-01", "2026-01-10", "2026-01-11"])
        self.assertEqual(r["meta"]["generated_by_rule"], 2)
        self.assertEqual(r["meta"]["returned"], 3)

    def test_yearly_february_last_day_leap_cycle(self):
        # BYMONTHDAY=-1 inside February tracks the leap cycle:
        # 29 in 2024 and 2028, 28 in the ordinary years between.
        r = run("2024-02-29T09:00",
                "FREQ=YEARLY;COUNT=5;BYMONTH=2;BYMONTHDAY=-1", tz="UTC")
        self.assertEqual(locals_of(r), ["2024-02-29", "2025-02-28",
                                        "2026-02-28", "2027-02-28",
                                        "2028-02-29"])

    def test_yearly_53rd_monday_only_in_53_monday_years(self):
        # 2029 and 2035 have 53 Mondays (last: Dec 31); 2030-2034
        # have 52, so BYDAY=53MO skips them and must say so.
        r = run("2029-12-31T09:00", "FREQ=YEARLY;BYDAY=53MO;COUNT=2",
                tz="UTC")
        self.assertEqual(locals_of(r), ["2029-12-31", "2035-12-31"])
        self.assertTrue(any("2030 has no Monday #53" in n
                            for n in r["notes"]))

    def test_yearly_last_monday_negative_ordinal(self):
        # Last Monday of 2026 is Dec 28; of 2027, Dec 27.
        r = run("2026-12-28T09:00", "FREQ=YEARLY;BYDAY=-1MO;COUNT=2",
                tz="UTC")
        self.assertEqual(locals_of(r), ["2026-12-28", "2027-12-27"])

    def test_monthly_first_weekday_bysetpos_1(self):
        # First weekday of each month in early 2026: Thu Jan 1,
        # Mon Feb 2, Mon Mar 2, Wed Apr 1.
        r = run("2026-01-01T09:00",
                "FREQ=MONTHLY;COUNT=4;BYDAY=MO,TU,WE,TH,FR;BYSETPOS=1",
                tz="UTC")
        self.assertEqual(locals_of(r), ["2026-01-01", "2026-02-02",
                                        "2026-03-02", "2026-04-01"])

    def test_monthly_bymonthday_31_skips_short_months(self):
        # Only 31-day months match; Feb/Apr/Jun 2026 are noted, not
        # silently clamped to their last day.
        r = run("2026-01-31T09:00",
                "FREQ=MONTHLY;COUNT=4;BYMONTHDAY=31", tz="UTC")
        self.assertEqual(locals_of(r), ["2026-01-31", "2026-03-31",
                                        "2026-05-31", "2026-07-31"])
        self.assertTrue(any("2026-02-31 does not exist" in n
                            for n in r["notes"]))

    def test_monthly_bymonthday_minus31_is_first_of_31_day_months(self):
        # Day -31 exists only in 31-day months, where it is the 1st;
        # February 2026 (28 days) is noted and skipped.
        r = run("2026-01-01T09:00",
                "FREQ=MONTHLY;COUNT=4;BYMONTHDAY=-31", tz="UTC")
        self.assertEqual(locals_of(r), ["2026-01-01", "2026-03-01",
                                        "2026-05-01", "2026-07-01"])
        self.assertTrue(any("2026-02 day -31 does not exist" in n
                            for n in r["notes"]))

    def test_monthly_last_friday_negative_ordinal(self):
        # Last Friday of Jan-Apr 2026 (Jan 31 and Feb 28 are Saturdays,
        # so those months end a day earlier): 30, 27, 27, 24.
        r = run("2026-01-30T09:00",
                "FREQ=MONTHLY;COUNT=4;BYDAY=-1FR", tz="UTC")
        self.assertEqual(locals_of(r), ["2026-01-30", "2026-02-27",
                                        "2026-03-27", "2026-04-24"])

    def test_monthly_last_weekday_bysetpos_minus1(self):
        # Last weekday of Jan-Apr 2026: Fri Jan 30, Fri Feb 27,
        # Tue Mar 31, Thu Apr 30 -- BYSETPOS=-1 over the weekday set,
        # not a clamp of the month's final calendar day.
        r = run("2026-01-30T09:00",
                "FREQ=MONTHLY;COUNT=4;BYDAY=MO,TU,WE,TH,FR;BYSETPOS=-1",
                tz="UTC")
        self.assertEqual(locals_of(r), ["2026-01-30", "2026-02-27",
                                        "2026-03-31", "2026-04-30"])

    def test_yearly_first_weekday_bysetpos_spans_expanded_months(self):
        # BYSETPOS=1 over the YEARLY candidate set (weekdays of Jan and
        # Jul): one pick per year, the first weekday of January -- not
        # one per expanded month. 2026-01-01 Thu, 2027-01-01 Fri,
        # 2028-01-01 Sat so Mon 2028-01-03, 2029-01-01 Mon.
        r = run("2026-01-01T09:00",
                "FREQ=YEARLY;BYMONTH=1,7;BYDAY=MO,TU,WE,TH,FR;"
                "BYSETPOS=1;COUNT=4", tz="UTC")
        self.assertEqual(locals_of(r), ["2026-01-01", "2027-01-01",
                                        "2028-01-03", "2029-01-01"])

    def test_ledger_is_chronological_with_bysetpos_drops(self):
        # The ledger is the audit trail: entries must read in candidate
        # order, not generation order. BYSETPOS drops (Tue-Fri) belong
        # after the Monday they lost to, not before it.
        r = run("2026-01-26T09:00",
                "FREQ=WEEKLY;COUNT=3;BYDAY=MO,TU,WE,TH,FR;"
                "BYMONTH=2;BYSETPOS=1", tz="UTC")
        cands = [e["candidate_local"] for e in r["ledger"]]
        self.assertEqual(cands, sorted(cands))

    def test_ledger_is_chronological_with_early_rdate(self):
        # An RDATE before DTSTART joins the set; its ledger entry must
        # sort to its own date, not trail the whole rule expansion.
        r = run("2026-01-10T09:00", "FREQ=DAILY;COUNT=3", tz="UTC",
                rdates=["2026-01-01T09:00"])
        cands = [e["candidate_local"] for e in r["ledger"]]
        self.assertEqual(cands, sorted(cands))
        self.assertEqual(cands[0], "2026-01-01T09:00:00")

    def test_yearly_february_last_sunday(self):
        # Last Sunday of February: 2026-02-22, 2027-02-28,
        # 2028-02-27 (leap year, Feb 29 is a Tuesday), 2029-02-25.
        r = run("2026-02-22T09:00",
                "FREQ=YEARLY;BYMONTH=2;BYDAY=-1SU;COUNT=4", tz="UTC")
        self.assertEqual(locals_of(r), ["2026-02-22", "2027-02-28",
                                        "2028-02-27", "2029-02-25"])

    def test_bysetpos_first_and_last_same_single_candidate(self):
        # One candidate per month: BYSETPOS=1 and -1 name the same
        # instance, so it is generated once, not twice.
        r = run("2026-01-15T09:00",
                "FREQ=MONTHLY;BYMONTHDAY=15;BYSETPOS=1,-1;COUNT=3",
                tz="UTC")
        self.assertEqual(locals_of(r), ["2026-01-15", "2026-02-15",
                                        "2026-03-15"])

    def test_yearly_february_29_only_leap_years(self):
        # Feb 29 exists only in leap years: 2028, 2032, 2036.
        r = run("2028-02-29T09:00",
                "FREQ=YEARLY;BYMONTH=2;BYMONTHDAY=29;COUNT=3", tz="UTC")
        self.assertEqual(locals_of(r), ["2028-02-29", "2032-02-29",
                                        "2036-02-29"])

    def test_monthly_fifth_saturday_skips_short_months(self):
        # 2026 Saturdays: Jan has five (31st), Feb-Jun only May does
        # (30th), then August (29th); other months are skipped.
        r = run("2026-01-31T09:00", "FREQ=MONTHLY;BYDAY=5SA;COUNT=3",
                tz="UTC")
        self.assertEqual(locals_of(r), ["2026-01-31", "2026-05-30",
                                        "2026-08-29"])


    def test_weekly_interval2_monday_friday_crosses_year(self):
        # Biweekly Mon/Fri from Mon 2026-12-28: that week, then the
        # weeks of Jan 11 and Jan 25 -- the off weeks are skipped
        # whole, across the year boundary.
        r = run("2026-12-28T09:00",
                "FREQ=WEEKLY;INTERVAL=2;BYDAY=MO,FR;COUNT=6", tz="UTC")
        self.assertEqual(locals_of(r), ["2026-12-28", "2027-01-01",
                                        "2027-01-11", "2027-01-15",
                                        "2027-01-25", "2027-01-29"])

    def test_monthly_interval3_last_day_quarter_ends(self):
        # Every third month, last day: Jan 31, Apr 30, Jul 31,
        # Oct 31 2026 -- BYMONTHDAY=-1 tracks each month's length.
        r = run("2026-01-31T09:00",
                "FREQ=MONTHLY;INTERVAL=3;BYMONTHDAY=-1;COUNT=4",
                tz="UTC")
        self.assertEqual(locals_of(r), ["2026-01-31", "2026-04-30",
                                        "2026-07-31", "2026-10-31"])

    def test_yearly_december_last_sunday(self):
        # Last Sunday of December: 2026-12-27, 2027-12-26,
        # 2028-12-31 (Dec 31 2028 is itself a Sunday).
        r = run("2026-12-27T09:00",
                "FREQ=YEARLY;BYMONTH=12;BYDAY=-1SU;COUNT=3", tz="UTC")
        self.assertEqual(locals_of(r), ["2026-12-27", "2027-12-26",
                                        "2028-12-31"])

    def test_monthly_second_tuesday_positive_ordinal(self):
        # Second Tuesday of Jan-Apr 2026: 13, 10, 10, 14 -- a
        # positive ordinal counts from the month's first Tuesday,
        # which is not always in the first seven days' same slot.
        r = run("2026-01-13T09:00",
                "FREQ=MONTHLY;COUNT=4;BYDAY=2TU", tz="UTC")
        self.assertEqual(locals_of(r), ["2026-01-13", "2026-02-10",
                                        "2026-03-10", "2026-04-14"])

    def test_yearly_fourth_thursday_of_november(self):
        # Fourth Thursday of November (US Thanksgiving):
        # 2026-11-26, 2027-11-25, 2028-11-23, 2029-11-22.
        r = run("2026-11-26T09:00",
                "FREQ=YEARLY;COUNT=4;BYMONTH=11;BYDAY=4TH", tz="UTC")
        self.assertEqual(locals_of(r), ["2026-11-26", "2027-11-25",
                                        "2028-11-23", "2029-11-22"])

    def test_daily_byday_weekdays_skips_weekend(self):
        # BYDAY limits a DAILY rule to weekdays: from Fri
        # 2026-01-02 the weekend is skipped whole, resuming
        # Mon 2026-01-05.
        r = run("2026-01-02T09:00",
                "FREQ=DAILY;COUNT=5;BYDAY=MO,TU,WE,TH,FR", tz="UTC")
        self.assertEqual(locals_of(r), ["2026-01-02", "2026-01-05",
                                        "2026-01-06", "2026-01-07",
                                        "2026-01-08"])

    def test_monthly_last_sunday(self):
        # Last Sunday of Jan-Apr 2026: 25, 22, 29, 26 -- the ordinal
        # tracks each month's length, February included.
        r = run("2026-01-25T09:00", "FREQ=MONTHLY;BYDAY=-1SU;COUNT=4",
                tz="UTC")
        self.assertEqual(locals_of(r), ["2026-01-25", "2026-02-22",
                                        "2026-03-29", "2026-04-26"])

    def test_yearly_second_sunday_of_march(self):
        # Second Sunday of March (US DST start date): 2026-03-08,
        # 2027-03-14, 2028-03-12.
        r = run("2026-03-08T09:00",
                "FREQ=YEARLY;BYMONTH=3;BYDAY=2SU;COUNT=3", tz="UTC")
        self.assertEqual(locals_of(r), ["2026-03-08", "2027-03-14",
                                        "2028-03-12"])

    def test_monthly_interval2_month_end_cluster(self):
        # Every second month, days 29-31: January then March 2026,
        # February skipped whole by INTERVAL, not by shortness.
        r = run("2026-01-29T09:00",
                "FREQ=MONTHLY;INTERVAL=2;BYMONTHDAY=29,30,31;COUNT=6",
                tz="UTC")
        self.assertEqual(locals_of(r), ["2026-01-29", "2026-01-30",
                                        "2026-01-31", "2026-03-29",
                                        "2026-03-30", "2026-03-31"])

    def test_yearly_third_monday_of_january(self):
        # Third Monday of January: 2026-01-19, 2027-01-18,
        # 2028-01-17 -- verified against the calendar module.
        r = run("2026-01-19T09:00",
                "FREQ=YEARLY;BYMONTH=1;BYDAY=3MO;COUNT=3", tz="UTC")
        self.assertEqual(locals_of(r), ["2026-01-19", "2027-01-18",
                                        "2028-01-17"])

    def test_monthly_last_friday(self):
        # Last Friday of Jan-Apr 2026: 30, 27, 27, 24.
        r = run("2026-01-30T09:00", "FREQ=MONTHLY;BYDAY=-1FR;COUNT=4",
                tz="UTC")
        self.assertEqual(locals_of(r), ["2026-01-30", "2026-02-27",
                                        "2026-03-27", "2026-04-24"])

    def test_weekly_interval3_sunday(self):
        # Every third Sunday from 2026-01-04: Jan 4, Jan 25,
        # Feb 15, Mar 8 -- INTERVAL counts whole weeks.
        r = run("2026-01-04T09:00",
                "FREQ=WEEKLY;INTERVAL=3;BYDAY=SU;COUNT=4", tz="UTC")
        self.assertEqual(locals_of(r), ["2026-01-04", "2026-01-25",
                                        "2026-02-15", "2026-03-08"])

    def test_yearly_second_sunday_of_may(self):
        # Second Sunday of May: 2026-05-10, 2027-05-09,
        # 2028-05-14 -- verified against the calendar module.
        r = run("2026-05-10T09:00",
                "FREQ=YEARLY;BYMONTH=5;BYDAY=2SU;COUNT=3", tz="UTC")
        self.assertEqual(locals_of(r), ["2026-05-10", "2027-05-09",
                                        "2028-05-14"])

    def test_monthly_second_last_monday(self):
        # Second-to-last Monday Jan-Apr 2026: 19, 16, 23, 20.
        r = run("2026-01-19T09:00", "FREQ=MONTHLY;BYDAY=-2MO;COUNT=4",
                tz="UTC")
        self.assertEqual(locals_of(r), ["2026-01-19", "2026-02-16",
                                        "2026-03-23", "2026-04-20"])

    def test_weekly_interval2_tuesday_thursday(self):
        # Every second week Tue+Thu from 2026-01-06: the off
        # weeks (Jan 13/15, Jan 27/29) are skipped whole.
        r = run("2026-01-06T09:00",
                "FREQ=WEEKLY;INTERVAL=2;BYDAY=TU,TH;COUNT=6", tz="UTC")
        self.assertEqual(locals_of(r), ["2026-01-06", "2026-01-08",
                                        "2026-01-20", "2026-01-22",
                                        "2026-02-03", "2026-02-05"])

    def test_yearly_third_sunday_of_june(self):
        # Third Sunday of June: 2026-06-21, 2027-06-20,
        # 2028-06-18 -- verified against the calendar module.
        r = run("2026-06-21T09:00",
                "FREQ=YEARLY;BYMONTH=6;BYDAY=3SU;COUNT=3", tz="UTC")
        self.assertEqual(locals_of(r), ["2026-06-21", "2027-06-20",
                                        "2028-06-18"])

    def test_monthly_third_last_wednesday(self):
        # Third-to-last Wednesday Jan-Apr 2026: 14, 11, 11, 15.
        r = run("2026-01-14T09:00", "FREQ=MONTHLY;BYDAY=-3WE;COUNT=4",
                tz="UTC")
        self.assertEqual(locals_of(r), ["2026-01-14", "2026-02-11",
                                        "2026-03-11", "2026-04-15"])

    def test_weekly_interval4_mon_wed_fri(self):
        # Every fourth week Mon/Wed/Fri from 2026-01-05: the
        # three intervening weeks are skipped whole.
        r = run("2026-01-05T09:00",
                "FREQ=WEEKLY;INTERVAL=4;BYDAY=MO,WE,FR;COUNT=6",
                tz="UTC")
        self.assertEqual(locals_of(r), ["2026-01-05", "2026-01-07",
                                        "2026-01-09", "2026-02-02",
                                        "2026-02-04", "2026-02-06"])

    def test_yearly_first_monday_of_september(self):
        # First Monday of September: 2026-09-07, 2027-09-06,
        # 2028-09-04 -- verified against the calendar module.
        r = run("2026-09-07T09:00",
                "FREQ=YEARLY;BYMONTH=9;BYDAY=1MO;COUNT=3", tz="UTC")
        self.assertEqual(locals_of(r), ["2026-09-07", "2027-09-06",
                                        "2028-09-04"])

    def test_monthly_fourth_last_thursday(self):
        # Fourth-to-last Thursday Jan-Apr 2026: 8, 5, 5, 9.
        r = run("2026-01-08T09:00", "FREQ=MONTHLY;BYDAY=-4TH;COUNT=4",
                tz="UTC")
        self.assertEqual(locals_of(r), ["2026-01-08", "2026-02-05",
                                        "2026-03-05", "2026-04-09"])

    def test_weekly_interval3_weekend(self):
        # Every third week Sat/Sun from 2026-01-03: two whole
        # weekends are skipped between each kept weekend.
        r = run("2026-01-03T09:00",
                "FREQ=WEEKLY;INTERVAL=3;BYDAY=SA,SU;COUNT=6",
                tz="UTC")
        self.assertEqual(locals_of(r), ["2026-01-03", "2026-01-04",
                                        "2026-01-24", "2026-01-25",
                                        "2026-02-14", "2026-02-15"])


    def test_yearly_second_monday_of_october(self):
        # Second Monday of October: 2026-10-12, 2027-10-11,
        # 2028-10-09 -- verified against the calendar module.
        r = run("2026-10-12T09:00",
                "FREQ=YEARLY;BYMONTH=10;BYDAY=2MO;COUNT=3", tz="UTC")
        self.assertEqual(locals_of(r), ["2026-10-12", "2027-10-11",
                                        "2028-10-09"])

    def test_monthly_fifth_last_friday_skips_four_friday_months(self):
        # -5FR exists only in five-Friday months: Jan 2026 (2nd) and
        # May 2026 (1st); Feb-Apr 2026 have four Fridays, skipped.
        r = run("2026-01-02T09:00", "FREQ=MONTHLY;BYDAY=-5FR;COUNT=2",
                tz="UTC")
        self.assertEqual(locals_of(r), ["2026-01-02", "2026-05-01"])

    def test_weekly_interval5_wednesday(self):
        # Every fifth Wednesday from 2026-01-07.
        r = run("2026-01-07T09:00",
                "FREQ=WEEKLY;INTERVAL=5;BYDAY=WE;COUNT=4", tz="UTC")
        self.assertEqual(locals_of(r), ["2026-01-07", "2026-02-11",
                                        "2026-03-18", "2026-04-22"])

    def test_yearly_third_monday_of_february(self):
        # Third Monday of February: 2026-02-16, 2027-02-15,
        # 2028-02-21 -- verified against the calendar module.
        r = run("2026-02-16T09:00",
                "FREQ=YEARLY;BYMONTH=2;BYDAY=3MO;COUNT=3", tz="UTC")
        self.assertEqual(locals_of(r), ["2026-02-16", "2027-02-15",
                                        "2028-02-21"])

    def test_monthly_second_last_saturday(self):
        # Second-to-last Saturday Jan-Apr 2026: 24, 21, 21, 18.
        r = run("2026-01-24T09:00", "FREQ=MONTHLY;BYDAY=-2SA;COUNT=4",
                tz="UTC")
        self.assertEqual(locals_of(r), ["2026-01-24", "2026-02-21",
                                        "2026-03-21", "2026-04-18"])

    def test_weekly_interval7_thursday(self):
        # Every seventh Thursday from 2026-01-01.
        r = run("2026-01-01T09:00",
                "FREQ=WEEKLY;INTERVAL=7;BYDAY=TH;COUNT=4", tz="UTC")
        self.assertEqual(locals_of(r), ["2026-01-01", "2026-02-19",
                                        "2026-04-09", "2026-05-28"])

    def test_yearly_first_sunday_of_november(self):
        # First Sunday of November: 2026-11-01, 2027-11-07,
        # 2028-11-05 -- verified against the calendar module.
        r = run("2026-11-01T09:00",
                "FREQ=YEARLY;BYMONTH=11;BYDAY=1SU;COUNT=3", tz="UTC")
        self.assertEqual(locals_of(r), ["2026-11-01", "2027-11-07",
                                        "2028-11-05"])

    def test_monthly_third_last_tuesday(self):
        # Third-to-last Tuesday Jan-Apr 2026: 13, 10, 17, 14.
        r = run("2026-01-13T09:00", "FREQ=MONTHLY;BYDAY=-3TU;COUNT=4",
                tz="UTC")
        self.assertEqual(locals_of(r), ["2026-01-13", "2026-02-10",
                                        "2026-03-17", "2026-04-14"])

    def test_weekly_interval9_friday(self):
        # Every ninth Friday from 2026-01-02.
        r = run("2026-01-02T09:00",
                "FREQ=WEEKLY;INTERVAL=9;BYDAY=FR;COUNT=4", tz="UTC")
        self.assertEqual(locals_of(r), ["2026-01-02", "2026-03-06",
                                        "2026-05-08", "2026-07-10"])

    def test_yearly_second_saturday_of_december(self):
        # Second Saturday of December: 2026-12-12, 2027-12-11,
        # 2028-12-09 -- verified against the calendar module.
        r = run("2026-12-12T09:00",
                "FREQ=YEARLY;BYMONTH=12;BYDAY=2SA;COUNT=3", tz="UTC")
        self.assertEqual(locals_of(r), ["2026-12-12", "2027-12-11",
                                        "2028-12-09"])

    def test_monthly_fourth_last_wednesday(self):
        # Fourth-to-last Wednesday Jan-Apr 2026: 7, 4, 4, 8.
        r = run("2026-01-07T09:00", "FREQ=MONTHLY;BYDAY=-4WE;COUNT=4",
                tz="UTC")
        self.assertEqual(locals_of(r), ["2026-01-07", "2026-02-04",
                                        "2026-03-04", "2026-04-08"])

    def test_weekly_interval11_tuesday(self):
        # Every eleventh Tuesday from 2026-01-06.
        r = run("2026-01-06T09:00",
                "FREQ=WEEKLY;INTERVAL=11;BYDAY=TU;COUNT=4", tz="UTC")
        self.assertEqual(locals_of(r), ["2026-01-06", "2026-03-24",
                                        "2026-06-09", "2026-08-25"])

    def test_yearly_last_sunday_of_april(self):
        # Last Sunday of April: 2026-04-26, 2027-04-25,
        # 2028-04-30 -- verified against the calendar module.
        r = run("2026-04-26T09:00",
                "FREQ=YEARLY;BYMONTH=4;BYDAY=-1SU;COUNT=3", tz="UTC")
        self.assertEqual(locals_of(r), ["2026-04-26", "2027-04-25",
                                        "2028-04-30"])

    def test_monthly_fifth_friday_skips_short_months(self):
        # Fifth Friday exists only in some months of 2026:
        # Jan 30, May 29, Jul 31, Oct 30 -- months without one
        # are skipped, never clamped to the fourth Friday.
        r = run("2026-01-30T09:00", "FREQ=MONTHLY;BYDAY=5FR;COUNT=4",
                tz="UTC")
        self.assertEqual(locals_of(r), ["2026-01-30", "2026-05-29",
                                        "2026-07-31", "2026-10-30"])

    def test_weekly_interval13_wednesday(self):
        # Every thirteenth Wednesday from 2026-01-07 (quarterly).
        r = run("2026-01-07T09:00",
                "FREQ=WEEKLY;INTERVAL=13;BYDAY=WE;COUNT=4", tz="UTC")
        self.assertEqual(locals_of(r), ["2026-01-07", "2026-04-08",
                                        "2026-07-08", "2026-10-07"])

    def test_yearly_last_saturday_of_august(self):
        # Last Saturday of August: 2026-08-29, 2027-08-28,
        # 2028-08-26 -- verified against the calendar module.
        r = run("2026-08-29T09:00",
                "FREQ=YEARLY;BYMONTH=8;BYDAY=-1SA;COUNT=3", tz="UTC")
        self.assertEqual(locals_of(r), ["2026-08-29", "2027-08-28",
                                        "2028-08-26"])

    def test_monthly_last_thursday(self):
        # Last Thursday Jan-Apr 2026: 29 Jan, 26 Feb, 26 Mar,
        # 30 Apr -- verified against the calendar module.
        r = run("2026-01-29T09:00", "FREQ=MONTHLY;BYDAY=-1TH;COUNT=4",
                tz="UTC")
        self.assertEqual(locals_of(r), ["2026-01-29", "2026-02-26",
                                        "2026-03-26", "2026-04-30"])

    def test_weekly_interval17_thursday(self):
        # Every seventeenth Thursday from 2026-01-08.
        r = run("2026-01-08T09:00",
                "FREQ=WEEKLY;INTERVAL=17;BYDAY=TH;COUNT=4", tz="UTC")
        self.assertEqual(locals_of(r), ["2026-01-08", "2026-05-07",
                                        "2026-09-03", "2026-12-31"])

    def test_yearly_third_monday_of_september(self):
        # Third Monday of September: 2026-09-21, 2027-09-20,
        # 2028-09-18 -- verified against the calendar module.
        r = run("2026-09-21T09:00",
                "FREQ=YEARLY;BYMONTH=9;BYDAY=3MO;COUNT=3", tz="UTC")
        self.assertEqual(locals_of(r), ["2026-09-21", "2027-09-20",
                                        "2028-09-18"])

    def test_monthly_third_last_tuesday_2026_q1(self):
        # Third-to-last Tuesday Jan-Apr 2026: 13, 10, 17, 14.
        r = run("2026-01-13T09:00", "FREQ=MONTHLY;BYDAY=-3TU;COUNT=4",
                tz="UTC")
        self.assertEqual(locals_of(r), ["2026-01-13", "2026-02-10",
                                        "2026-03-17", "2026-04-14"])

    def test_weekly_interval19_friday(self):
        # Every nineteenth Friday from 2026-01-02.
        r = run("2026-01-02T09:00",
                "FREQ=WEEKLY;INTERVAL=19;BYDAY=FR;COUNT=4", tz="UTC")
        self.assertEqual(locals_of(r), ["2026-01-02", "2026-05-15",
                                        "2026-09-25", "2027-02-05"])

    def test_yearly_second_sunday_of_june(self):
        # Second Sunday of June: 2026-06-14, 2027-06-13,
        # 2028-06-11 -- verified against the calendar module.
        r = run("2026-06-14T09:00",
                "FREQ=YEARLY;BYMONTH=6;BYDAY=2SU;COUNT=3", tz="UTC")
        self.assertEqual(locals_of(r), ["2026-06-14", "2027-06-13",
                                        "2028-06-11"])

    def test_monthly_fourth_last_wednesday_2026_q1(self):
        # Fourth-to-last Wednesday Jan-Apr 2026: 7, 4, 4, 8.
        r = run("2026-01-07T09:00", "FREQ=MONTHLY;BYDAY=-4WE;COUNT=4",
                tz="UTC")
        self.assertEqual(locals_of(r), ["2026-01-07", "2026-02-04",
                                        "2026-03-04", "2026-04-08"])

    def test_weekly_interval23_monday(self):
        # Every twenty-third Monday from 2026-01-05.
        r = run("2026-01-05T09:00",
                "FREQ=WEEKLY;INTERVAL=23;BYDAY=MO;COUNT=4", tz="UTC")
        self.assertEqual(locals_of(r), ["2026-01-05", "2026-06-15",
                                        "2026-11-23", "2027-05-03"])

    def test_yearly_second_tuesday_of_october(self):
        # Second Tuesday of October: 2026-10-13, 2027-10-12,
        # 2028-10-10 -- verified against the calendar module.
        r = run("2026-10-13T09:00",
                "FREQ=YEARLY;BYMONTH=10;BYDAY=2TU;COUNT=3", tz="UTC")
        self.assertEqual(locals_of(r), ["2026-10-13", "2027-10-12",
                                        "2028-10-10"])

    def test_monthly_fifth_last_friday_skips_short_months(self):
        # Fifth-to-last Friday exists only in five-Friday months:
        # Jan, May, Jul, Oct 2026; other months are skipped.
        r = run("2026-01-02T09:00", "FREQ=MONTHLY;BYDAY=-5FR;COUNT=4",
                tz="UTC")
        self.assertEqual(locals_of(r), ["2026-01-02", "2026-05-01",
                                        "2026-07-03", "2026-10-02"])

    def test_weekly_interval29_tuesday(self):
        # Every twenty-ninth Tuesday from 2026-01-06.
        r = run("2026-01-06T09:00",
                "FREQ=WEEKLY;INTERVAL=29;BYDAY=TU;COUNT=4", tz="UTC")
        self.assertEqual(locals_of(r), ["2026-01-06", "2026-07-28",
                                        "2027-02-16", "2027-09-07"])

    def test_yearly_first_friday_of_november(self):
        # First Friday of November, hand-checked against the calendar.
        r = run("2026-11-06T09:00",
                "FREQ=YEARLY;BYMONTH=11;BYDAY=1FR;COUNT=3", tz="UTC")
        self.assertEqual(locals_of(r), ["2026-11-06", "2027-11-05",
                                        "2028-11-03"])

    def test_monthly_second_last_monday_2026_q1(self):
        # Second-last Monday of each month, Jan-Mar 2026.
        r = run("2026-01-19T09:00",
                "FREQ=MONTHLY;BYDAY=-2MO;COUNT=3", tz="UTC")
        self.assertEqual(locals_of(r), ["2026-01-19", "2026-02-16",
                                        "2026-03-23"])

    def test_weekly_interval31_thursday(self):
        # Every thirty-first Thursday from 2026-01-01.
        r = run("2026-01-01T09:00",
                "FREQ=WEEKLY;INTERVAL=31;BYDAY=TH;COUNT=4", tz="UTC")
        self.assertEqual(locals_of(r), ["2026-01-01", "2026-08-06",
                                        "2027-03-11", "2027-10-14"])

    def test_yearly_third_thursday_of_march(self):
        # Third Thursday of March, verified via calendar module.
        r = run("2026-03-19T09:00",
                "FREQ=YEARLY;BYMONTH=3;BYDAY=3TH;COUNT=3", tz="UTC")
        self.assertEqual(locals_of(r), ["2026-03-19", "2027-03-18",
                                        "2028-03-16"])

    def test_monthly_third_last_saturday_2026_q1(self):
        # Third-last Saturday Jan-Apr 2026: 17, 14, 14, 11.
        r = run("2026-01-17T09:00", "FREQ=MONTHLY;BYDAY=-3SA;COUNT=4",
                tz="UTC")
        self.assertEqual(locals_of(r), ["2026-01-17", "2026-02-14",
                                        "2026-03-14", "2026-04-11"])

    def test_weekly_interval37_wednesday(self):
        # Every thirty-seventh Wednesday from 2026-01-07.
        r = run("2026-01-07T09:00",
                "FREQ=WEEKLY;INTERVAL=37;BYDAY=WE;COUNT=4", tz="UTC")
        self.assertEqual(locals_of(r), ["2026-01-07", "2026-09-23",
                                        "2027-06-09", "2028-02-23"])

    def test_yearly_fourth_monday_of_september(self):
        # Fourth Monday of September, verified via calendar module.
        r = run("2026-09-28T09:00",
                "FREQ=YEARLY;BYMONTH=9;BYDAY=4MO;COUNT=3", tz="UTC")
        self.assertEqual(locals_of(r), ["2026-09-28", "2027-09-27",
                                        "2028-09-25"])

    def test_monthly_fourth_last_tuesday_2026_q1(self):
        # Fourth-last Tuesday Jan-Apr 2026: 6, 3, 10, 7.
        r = run("2026-01-06T09:00", "FREQ=MONTHLY;BYDAY=-4TU;COUNT=4",
                tz="UTC")
        self.assertEqual(locals_of(r), ["2026-01-06", "2026-02-03",
                                        "2026-03-10", "2026-04-07"])

    def test_weekly_interval41_friday(self):
        # Every forty-first Friday from 2026-01-02.
        r = run("2026-01-02T09:00",
                "FREQ=WEEKLY;INTERVAL=41;BYDAY=FR;COUNT=4", tz="UTC")
        self.assertEqual(locals_of(r), ["2026-01-02", "2026-10-16",
                                        "2027-07-30", "2028-05-12"])

    def test_yearly_second_wednesday_of_may(self):
        # Second Wednesday of May, verified via calendar module.
        r = run("2026-05-13T09:00",
                "FREQ=YEARLY;BYMONTH=5;BYDAY=2WE;COUNT=3", tz="UTC")
        self.assertEqual(locals_of(r), ["2026-05-13", "2027-05-12",
                                        "2028-05-10"])

    def test_monthly_second_last_friday_2026_q1(self):
        # Second-last Friday Jan-Apr 2026: 23, 20, 20, 17.
        r = run("2026-01-23T09:00", "FREQ=MONTHLY;BYDAY=-2FR;COUNT=4",
                tz="UTC")
        self.assertEqual(locals_of(r), ["2026-01-23", "2026-02-20",
                                        "2026-03-20", "2026-04-17"])

    def test_weekly_interval43_saturday(self):
        # Every forty-third Saturday from 2026-01-03.
        r = run("2026-01-03T09:00",
                "FREQ=WEEKLY;INTERVAL=43;BYDAY=SA;COUNT=4", tz="UTC")
        self.assertEqual(locals_of(r), ["2026-01-03", "2026-10-31",
                                        "2027-08-28", "2028-06-24"])

    def test_yearly_february_last_day_leap_and_common(self):
        # Last day of February: leap 2024-02-29, then 28th in common years.
        r = run("2024-02-29T09:00",
                "FREQ=YEARLY;BYMONTH=2;BYMONTHDAY=-1;COUNT=3", tz="UTC")
        self.assertEqual(locals_of(r), ["2024-02-29", "2025-02-28",
                                        "2026-02-28"])

    def test_weekly_interval2_wkst_monday_sunday_pair(self):
        # DTSTART Sun 2026-01-04, WKST=MO: interval weeks start Dec 29,
        # Jan 12, Jan 26, Feb 9, so SU/MO pairs interleave across weeks.
        r = run("2026-01-04T09:00",
                "FREQ=WEEKLY;INTERVAL=2;BYDAY=SU,MO;WKST=MO;COUNT=6",
                tz="UTC")
        self.assertEqual(locals_of(r), ["2026-01-04", "2026-01-12",
                                        "2026-01-18", "2026-01-26",
                                        "2026-02-01", "2026-02-09"])

    def test_yearly_negative_53rd_monday(self):
        # Only years with 53 Mondays have a -53MO (the first Monday):
        # 2024-01-01, then 2029-01-01.
        r = run("2024-01-01T09:00", "FREQ=YEARLY;BYDAY=-53MO;COUNT=2",
                tz="UTC")
        self.assertEqual(locals_of(r), ["2024-01-01", "2029-01-01"])

    def test_monthly_fifth_monday_skips_short_months(self):
        # Only months with five Mondays contribute in 2026.
        r = run("2026-03-30T09:00", "FREQ=MONTHLY;BYDAY=5MO;COUNT=4",
                tz="UTC")
        self.assertEqual(locals_of(r), ["2026-03-30", "2026-06-29",
                                        "2026-08-31", "2026-11-30"])

    def test_yearly_february_29_leap_only(self):
        r = run("2024-02-29T09:00",
                "FREQ=YEARLY;BYMONTH=2;BYMONTHDAY=29;COUNT=3", tz="UTC")
        self.assertEqual(locals_of(r), ["2024-02-29", "2028-02-29",
                                        "2032-02-29"])

    def test_yearly_last_friday_of_december(self):
        r = run("2026-12-25T09:00",
                "FREQ=YEARLY;BYMONTH=12;BYDAY=-1FR;COUNT=3", tz="UTC")
        self.assertEqual(locals_of(r), ["2026-12-25", "2027-12-31",
                                        "2028-12-29"])

    def test_daily_interval10_crosses_leap_february(self):
        # 2028 is a leap year: Feb 20 + 10 days lands on Mar 1, not Mar 2.
        r = run("2028-02-20T09:00", "FREQ=DAILY;INTERVAL=10;COUNT=4",
                tz="UTC")
        self.assertEqual(locals_of(r), ["2028-02-20", "2028-03-01",
                                        "2028-03-11", "2028-03-21"])

    def test_yearly_last_monday_of_february(self):
        r = run("2028-02-28T09:00",
                "FREQ=YEARLY;BYMONTH=2;BYDAY=-1MO;COUNT=3", tz="UTC")
        self.assertEqual(locals_of(r), ["2028-02-28", "2029-02-26",
                                        "2030-02-25"])

    def test_monthly_two_ordinal_byday(self):
        # Second Tuesday and fourth Thursday of each month.
        r = run("2026-01-13T09:00", "FREQ=MONTHLY;BYDAY=2TU,4TH;COUNT=4",
                tz="UTC")
        self.assertEqual(locals_of(r), ["2026-01-13", "2026-01-22",
                                        "2026-02-10", "2026-02-26"])

    def test_monthly_second_last_day_leap_february(self):
        # BYMONTHDAY=-2: leap Feb 2028 has 29 days, so the 28th.
        r = run("2028-01-30T09:00", "FREQ=MONTHLY;BYMONTHDAY=-2;COUNT=5",
                tz="UTC")
        self.assertEqual(locals_of(r), ["2028-01-30", "2028-02-28",
                                        "2028-03-30", "2028-04-29",
                                        "2028-05-30"])

    def test_weekly_interval3_monday_friday_crosses_year(self):
        r = run("2026-12-28T09:00",
                "FREQ=WEEKLY;INTERVAL=3;BYDAY=MO,FR;WKST=SU;COUNT=6",
                tz="UTC")
        self.assertEqual(locals_of(r), ["2026-12-28", "2027-01-01",
                                        "2027-01-18", "2027-01-22",
                                        "2027-02-08", "2027-02-12"])

    def test_yearly_interval2_two_months(self):
        r = run("2026-06-15T09:00",
                "FREQ=YEARLY;INTERVAL=2;BYMONTH=6,12;BYMONTHDAY=15;COUNT=4",
                tz="UTC")
        self.assertEqual(locals_of(r), ["2026-06-15", "2026-12-15",
                                        "2028-06-15", "2028-12-15"])

    def test_monthly_interval3_first_saturday_last_sunday(self):
        # Quarterly: first Saturday and last Sunday of Jan/Apr/Jul 2026.
        r = run("2026-01-03T09:00",
                "FREQ=MONTHLY;INTERVAL=3;BYDAY=1SA,-1SU;COUNT=6", tz="UTC")
        self.assertEqual(locals_of(r), ["2026-01-03", "2026-01-25",
                                        "2026-04-04", "2026-04-26",
                                        "2026-07-04", "2026-07-26"])

    def test_yearly_last_day_of_february_leap_cycle(self):
        # BYMONTHDAY=-1 in February: 28th, leap 29th, then 28th again.
        r = run("2027-02-28T09:00",
                "FREQ=YEARLY;BYMONTH=2;BYMONTHDAY=-1;COUNT=4", tz="UTC")
        self.assertEqual(locals_of(r), ["2027-02-28", "2028-02-29",
                                        "2029-02-28", "2030-02-28"])

    def test_weekly_interval4_wkst_wednesday_crosses_year(self):
        # WKST=WE anchors the 4-week cycle: Tue/Thu pairs straddle it.
        r = run("2026-12-29T09:00",
                "FREQ=WEEKLY;INTERVAL=4;BYDAY=TU,TH;WKST=WE;COUNT=6",
                tz="UTC")
        self.assertEqual(locals_of(r), ["2026-12-29", "2027-01-21",
                                        "2027-01-26", "2027-02-18",
                                        "2027-02-23", "2027-03-18"])

    def test_daily_weekend_only(self):
        # FREQ=DAILY filtered by BYDAY keeps Saturdays and Sundays only.
        r = run("2026-01-03T09:00", "FREQ=DAILY;BYDAY=SA,SU;COUNT=6",
                tz="UTC")
        self.assertEqual(locals_of(r), ["2026-01-03", "2026-01-04",
                                        "2026-01-10", "2026-01-11",
                                        "2026-01-17", "2026-01-18"])

    def test_yearly_january_december_31st(self):
        # Both months have a 31st; the pair straddles each year boundary.
        r = run("2026-12-31T09:00",
                "FREQ=YEARLY;BYMONTH=1,12;BYMONTHDAY=31;COUNT=5", tz="UTC")
        self.assertEqual(locals_of(r), ["2026-12-31", "2027-01-31",
                                        "2027-12-31", "2028-01-31",
                                        "2028-12-31"])

    def test_weekly_interval2_sunday_wednesday_wkst_monday(self):
        # WKST=MO anchors the 2-week cycle across the year boundary.
        r = run("2026-12-27T09:00",
                "FREQ=WEEKLY;INTERVAL=2;BYDAY=SU,WE;WKST=MO;COUNT=6",
                tz="UTC")
        self.assertEqual(locals_of(r), ["2026-12-27", "2027-01-06",
                                        "2027-01-10", "2027-01-20",
                                        "2027-01-24", "2027-02-03"])

    def test_monthly_interval3_on_15th(self):
        # Quarterly cadence anchored on the 15th, crossing the year.
        r = run("2026-01-15T09:00",
                "FREQ=MONTHLY;INTERVAL=3;BYMONTHDAY=15;COUNT=5", tz="UTC")
        self.assertEqual(locals_of(r), ["2026-01-15", "2026-04-15",
                                        "2026-07-15", "2026-10-15",
                                        "2027-01-15"])

    def test_daily_february_29_leap_years_only(self):
        # BYMONTH+BYMONTHDAY filter keeps only leap-year Feb 29ths.
        r = run("2028-02-29T09:00",
                "FREQ=DAILY;BYMONTH=2;BYMONTHDAY=29;COUNT=3", tz="UTC")
        self.assertEqual(locals_of(r), ["2028-02-29", "2032-02-29",
                                        "2036-02-29"])

    def test_yearly_november_4th_thursday_thanksgiving(self):
        # Ordinal BYDAY within BYMONTH (Thanksgiving pattern).
        r = run("2026-11-26T09:00",
                "FREQ=YEARLY;BYMONTH=11;BYDAY=4TH;COUNT=4", tz="UTC")
        self.assertEqual(locals_of(r), ["2026-11-26", "2027-11-25",
                                        "2028-11-23", "2029-11-22"])

    def test_yearly_june_last_friday(self):
        # Ordinal BYDAY=-1FR inside BYMONTH=6 across three years.
        r = run("2026-06-26T09:00",
                "FREQ=YEARLY;BYMONTH=6;BYDAY=-1FR;COUNT=3", tz="UTC")
        self.assertEqual(locals_of(r), ["2026-06-26", "2027-06-25",
                                        "2028-06-30"])

    def test_monthly_second_fourth_saturday(self):
        # Two ordinal BYDAY values in one month, five-Saturday January.
        r = run("2026-01-10T09:00",
                "FREQ=MONTHLY;BYDAY=2SA,4SA;COUNT=4", tz="UTC")
        self.assertEqual(locals_of(r), ["2026-01-10", "2026-01-24",
                                        "2026-02-14", "2026-02-28"])

    def test_yearly_october_last_sunday(self):
        # Last Sunday of October (EU clock-change pattern), UTC frame.
        r = run("2026-10-25T09:00",
                "FREQ=YEARLY;BYMONTH=10;BYDAY=-1SU;COUNT=4", tz="UTC")
        self.assertEqual(locals_of(r), ["2026-10-25", "2027-10-31",
                                        "2028-10-29", "2029-10-28"])

    def test_yearly_may_second_sunday(self):
        # Ordinal BYDAY=2SU inside BYMONTH=5 across four years.
        r = run("2026-05-10T09:00",
                "FREQ=YEARLY;BYMONTH=5;BYDAY=2SU;COUNT=4", tz="UTC")
        self.assertEqual(locals_of(r), ["2026-05-10", "2027-05-09",
                                        "2028-05-14", "2029-05-13"])

    def test_monthly_interval2_last_day(self):
        # Bimonthly month-end, 30-day September included.
        r = run("2026-01-31T09:00",
                "FREQ=MONTHLY;INTERVAL=2;BYMONTHDAY=-1;COUNT=5", tz="UTC")
        self.assertEqual(locals_of(r), ["2026-01-31", "2026-03-31",
                                        "2026-05-31", "2026-07-31",
                                        "2026-09-30"])

    def test_weekly_weekdays_skip_weekend(self):
        # Weekday-only weekly rule skips Saturday and Sunday.
        r = run("2026-03-02T09:00",
                "FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR;COUNT=7", tz="UTC")
        self.assertEqual(locals_of(r), ["2026-03-02", "2026-03-03",
                                        "2026-03-04", "2026-03-05",
                                        "2026-03-06", "2026-03-09",
                                        "2026-03-10"])

    def test_yearly_last_thursday_of_november(self):
        # Last Thursday of November: 2026-11-26, 2027-11-25,
        # 2028-11-30 -- verified against the calendar module.
        r = run("2026-11-26T09:00",
                "FREQ=YEARLY;BYMONTH=11;BYDAY=-1TH;COUNT=3", tz="UTC")
        self.assertEqual(locals_of(r), ["2026-11-26", "2027-11-25",
                                        "2028-11-30"])

    def test_monthly_interval4_first_monday(self):
        # Every fourth month, first Monday: Jan 5, May 4, Sep 7
        # 2026 -- INTERVAL counts whole months.
        r = run("2026-01-05T09:00",
                "FREQ=MONTHLY;INTERVAL=4;BYDAY=1MO;COUNT=3", tz="UTC")
        self.assertEqual(locals_of(r), ["2026-01-05", "2026-05-04",
                                        "2026-09-07"])

    def test_monthly_third_wednesday(self):
        # Third Wednesday Jan-Apr 2026: 21, 18, 18, 15.
        r = run("2026-01-21T09:00", "FREQ=MONTHLY;BYDAY=3WE;COUNT=4",
                tz="UTC")
        self.assertEqual(locals_of(r), ["2026-01-21", "2026-02-18",
                                        "2026-03-18", "2026-04-15"])


if __name__ == "__main__":
    unittest.main()
