"""Occura core.

Expands a deliberately locked subset of RFC 5545 recurrence rules and
explains every decision it makes. Anything outside the subset is rejected
loudly with a stable error code instead of being silently approximated.

Locked subset
-------------
FREQ     DAILY | WEEKLY | MONTHLY | YEARLY   (required)
INTERVAL positive integer                    (default 1)
COUNT    positive integer                    (mutually exclusive with UNTIL)
UNTIL    YYYYMMDD | YYYYMMDDTHHMMSS | YYYYMMDDTHHMMSSZ
BYDAY    weekday list, optional ordinal prefix (MONTHLY/YEARLY only)
BYMONTHDAY  month-day list, negative counts from month end
BYMONTH  month list
BYSETPOS positions within one period's candidate set
WKST     week start weekday                  (default MO)

Every occurrence carries the wall-clock time of DTSTART; there is no
BYHOUR/BYMINUTE/BYSECOND in the subset. EXDATE/RDATE are local wall times
in the same IANA zone as DTSTART.

DST policy is explicit, never hidden:
  gap  (spring forward, wall time does not exist):
       reject | shift_forward | shift_backward
  fold (fall back, wall time happens twice):
       earlier | later | reject
"""

from __future__ import annotations

import calendar
import re
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

MAX_INPUT_CHARS = 4096
MAX_OCCURRENCES = 10_000
MAX_CANDIDATES = 200_000
MAX_PERIODS = 100_000
# Consecutive periods generating nothing before the scan gives up, scaled
# to roughly 60 years per frequency: far beyond the longest legitimate
# sparse gap (Feb 29 on a fixed weekday recurs within ~40 years), yet a
# never-matching rule (e.g. WEEKLY BYSETPOS=2 over one candidate a week)
# stops in milliseconds instead of scanning 100,000 periods for seconds.
MAX_EMPTY_STREAK = {"DAILY": 21_915, "WEEKLY": 3_130,
                    "MONTHLY": 720, "YEARLY": 60}
MAX_NOTES = 100
MAX_LIST_ITEMS = 366

WEEKDAYS = {"MO": 0, "TU": 1, "WE": 2, "TH": 3, "FR": 4, "SA": 5, "SU": 6}
FREQS = ("DAILY", "WEEKLY", "MONTHLY", "YEARLY")
KNOWN_KEYS = {
    "FREQ", "INTERVAL", "COUNT", "UNTIL", "BYDAY", "BYMONTHDAY",
    "BYMONTH", "BYSETPOS", "WKST",
}
# Real RFC 5545 tokens we deliberately do not support. Naming them lets the
# error say "unsupported" instead of the misleading "unknown".
UNSUPPORTED_KEYS = {
    "BYHOUR", "BYMINUTE", "BYSECOND", "BYWEEKNO", "BYYEARDAY",
    "BYEASTER", "BYMO", "BYTU", "BYWE", "BYTH", "BYFR", "BYSA", "BYSU",
}
GAP_POLICIES = ("reject", "shift_forward", "shift_backward")
FOLD_POLICIES = ("earlier", "later", "reject")


class OccuraError(ValueError):
    """Input error with a stable machine-readable code."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message

    def as_dict(self) -> dict:
        return {"error": {"code": self.code, "message": self.message}}


@dataclass(frozen=True)
class ByDay:
    weekday: int
    ordinal: int | None  # None = every such weekday in the period


@dataclass(frozen=True)
class Rule:
    freq: str
    interval: int = 1
    count: int | None = None
    until: object = None  # date (local day) | aware UTC datetime
    byday: tuple[ByDay, ...] = ()
    bymonthday: tuple[int, ...] = ()
    bymonth: tuple[int, ...] = ()
    bysetpos: tuple[int, ...] = ()
    wkst: int = 0


@dataclass
class LedgerEntry:
    candidate_local: str
    status: str  # included | excluded | shifted | rejected
    reasons: list[str] = field(default_factory=list)
    resolved_local: str | None = None
    utc: str | None = None
    offset: str | None = None

    def as_dict(self) -> dict:
        out = {
            "candidate_local": self.candidate_local,
            "status": self.status,
            "reasons": list(self.reasons),
        }
        if self.resolved_local is not None:
            out["resolved_local"] = self.resolved_local
        if self.utc is not None:
            out["utc"] = self.utc
        if self.offset is not None:
            out["utc_offset"] = self.offset
        return out


# --------------------------------------------------------------------------
# Parsing (hostile-input boundary)
# --------------------------------------------------------------------------

_INT_RE = re.compile(r"^[+-]?\d+$")
_BYDAY_RE = re.compile(r"^([+-]?\d{1,2})?(MO|TU|WE|TH|FR|SA|SU)$")


def _fail(code: str, message: str) -> None:
    raise OccuraError(code, message)


def _parse_int(text: str, key: str, lo: int, hi: int,
               allow_plus: bool = True) -> int:
    # RFC 5545 grammar: COUNT/INTERVAL/BYMONTH are unsigned (1*DIGIT),
    # while BYMONTHDAY/BYSETPOS/BYDAY ordinals allow an explicit sign.
    if not _INT_RE.match(text) or (text.startswith("+") and not allow_plus):
        _fail("BAD_INTEGER", f"{key} value {text!r} is not an integer")
    value = int(text)
    if not lo <= value <= hi:
        _fail("OUT_OF_RANGE", f"{key} value {value} outside {lo}..{hi}")
    return value


def _parse_int_list(text: str, key: str, lo: int, hi: int,
                    forbid_zero: bool = False,
                    allow_plus: bool = True) -> tuple[int, ...]:
    parts = text.split(",")
    if len(parts) > MAX_LIST_ITEMS:
        _fail("INPUT_TOO_LARGE", f"{key} has more than {MAX_LIST_ITEMS} items")
    values = []
    for part in parts:
        if part == "":
            _fail("EMPTY_LIST_ITEM", f"{key} contains an empty item")
        value = _parse_int(part, key, lo, hi, allow_plus=allow_plus)
        if forbid_zero and value == 0:
            _fail("OUT_OF_RANGE", f"{key} value 0 is not allowed")
        values.append(value)
    if len(set(values)) != len(values):
        _fail("DUPLICATE_VALUE", f"{key} contains duplicate values")
    return tuple(values)


def _parse_until(text: str):
    if re.fullmatch(r"\d{8}", text):
        try:
            return date(int(text[0:4]), int(text[4:6]), int(text[6:8]))
        except ValueError:
            _fail("BAD_DATE", f"UNTIL date {text!r} does not exist")
    # A datetime UNTIL must be UTC (trailing Z): DTSTART always carries a
    # zone in Occura, so a floating UNTIL datetime is ambiguous and is
    # rejected loudly instead of being silently read as local wall time.
    m = re.fullmatch(r"(\d{8})T(\d{6})Z", text)
    if not m:
        _fail("BAD_UNTIL", "UNTIL must be YYYYMMDD (whole local day) or "
                           "YYYYMMDDTHHMMSSZ (UTC instant)")
    d, t = m.group(1), m.group(2)
    try:
        naive = datetime(int(d[0:4]), int(d[4:6]), int(d[6:8]),
                         int(t[0:2]), int(t[2:4]), int(t[4:6]))
    except ValueError:
        _fail("BAD_DATE", f"UNTIL datetime {text!r} does not exist")
    return naive.replace(tzinfo=timezone.utc)


def parse_rrule(text) -> Rule:
    """Parse an RRULE value string into a Rule, or raise OccuraError."""
    if not isinstance(text, str):
        _fail("BAD_TYPE", "rrule must be a string")
    if len(text) > MAX_INPUT_CHARS:
        _fail("INPUT_TOO_LARGE", f"rrule longer than {MAX_INPUT_CHARS} chars")
    if text.strip() == "":
        _fail("EMPTY_RULE", "rrule is empty")
    if text != text.strip() or " " in text or "\t" in text:
        _fail("WHITESPACE", "rrule must not contain whitespace")
    if not text.isascii():
        _fail("NON_ASCII", "rrule must be plain ASCII")
    if text.upper().startswith("RRULE:"):
        text = text[6:]
        if text == "":
            _fail("EMPTY_RULE", "rrule is empty after RRULE: prefix")

    raw: dict[str, str] = {}
    for part in text.split(";"):
        if part == "":
            _fail("EMPTY_PART", "rrule contains an empty ;-separated part")
        if part.count("=") != 1:
            _fail("BAD_PART", f"rrule part {part!r} is not KEY=VALUE")
        key, value = part.split("=")
        if key == "" or value == "":
            _fail("BAD_PART", f"rrule part {part!r} has an empty key or value")
        if key != key.upper():
            _fail("LOWERCASE_KEY", f"rrule key {key!r} must be uppercase")
        if key in raw:
            _fail("DUPLICATE_KEY", f"rrule key {key} appears twice")
        if key in UNSUPPORTED_KEYS:
            _fail("UNSUPPORTED_TOKEN",
                  f"{key} is outside Occura's locked subset")
        if key not in KNOWN_KEYS:
            _fail("UNKNOWN_KEY", f"unknown rrule key {key!r}")
        raw[key] = value

    if "FREQ" not in raw:
        _fail("MISSING_FREQ", "rrule must contain FREQ")
    freq = raw["FREQ"]
    if freq not in FREQS:
        _fail("UNSUPPORTED_FREQ",
              f"FREQ={freq} is outside the subset (DAILY/WEEKLY/MONTHLY/YEARLY)")
    if "COUNT" in raw and "UNTIL" in raw:
        _fail("COUNT_AND_UNTIL", "COUNT and UNTIL must not both appear")

    interval = (_parse_int(raw["INTERVAL"], "INTERVAL", 1, 10_000,
                           allow_plus=False)
                if "INTERVAL" in raw else 1)
    count = (_parse_int(raw["COUNT"], "COUNT", 1, MAX_OCCURRENCES,
                           allow_plus=False)
             if "COUNT" in raw else None)
    until = _parse_until(raw["UNTIL"]) if "UNTIL" in raw else None
    bymonth = (_parse_int_list(raw["BYMONTH"], "BYMONTH", 1, 12,
                                allow_plus=False)
               if "BYMONTH" in raw else ())
    bymonthday = (_parse_int_list(raw["BYMONTHDAY"], "BYMONTHDAY", -31, 31,
                                  forbid_zero=True)
                  if "BYMONTHDAY" in raw else ())
    bysetpos = (_parse_int_list(raw["BYSETPOS"], "BYSETPOS", -366, 366,
                                forbid_zero=True)
                if "BYSETPOS" in raw else ())

    byday: list[ByDay] = []
    if "BYDAY" in raw:
        parts = raw["BYDAY"].split(",")
        if len(parts) > MAX_LIST_ITEMS:
            _fail("INPUT_TOO_LARGE", "BYDAY has too many items")
        seen = set()
        for part in parts:
            m = _BYDAY_RE.match(part)
            if not m:
                _fail("BAD_BYDAY", f"BYDAY item {part!r} is not [ordinal]WD")
            ordinal = int(m.group(1)) if m.group(1) else None
            if ordinal == 0 or (ordinal is not None and abs(ordinal) > 53):
                _fail("OUT_OF_RANGE", f"BYDAY ordinal {ordinal} outside -53..53")
            if ordinal is not None and freq in ("DAILY", "WEEKLY"):
                _fail("ORDINAL_BYDAY_FREQ",
                      "ordinal BYDAY (e.g. 2TU) needs FREQ=MONTHLY or YEARLY")
            item = ByDay(WEEKDAYS[m.group(2)], ordinal)
            if item in seen:
                _fail("DUPLICATE_VALUE", f"BYDAY item {part!r} is duplicated")
            seen.add(item)
            byday.append(item)

    wkst = 0
    if "WKST" in raw:
        if raw["WKST"] not in WEEKDAYS:
            _fail("BAD_WKST", f"WKST {raw['WKST']!r} is not a weekday MO..SU")
        wkst = WEEKDAYS[raw["WKST"]]

    return Rule(freq=freq, interval=interval, count=count, until=until,
                byday=tuple(byday), bymonthday=bymonthday, bymonth=bymonth,
                bysetpos=bysetpos, wkst=wkst)


def _parse_local_datetime(text, field_name: str) -> datetime:
    if not isinstance(text, str):
        _fail("BAD_TYPE", f"{field_name} must be a string")
    if len(text) > 64:
        _fail("INPUT_TOO_LARGE", f"{field_name} is too long")
    # Accept YYYY-MM-DDTHH:MM[:SS] only: no offsets, no Z, no space.
    m = re.fullmatch(
        r"(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})(?::(\d{2}))?", text)
    if not m:
        _fail("BAD_DATETIME",
              f"{field_name} must be YYYY-MM-DDTHH:MM[:SS] local wall time")
    try:
        return datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)),
                        int(m.group(4)), int(m.group(5)),
                        int(m.group(6) or 0))
    except ValueError:
        _fail("BAD_DATE", f"{field_name} {text!r} does not exist")


def _load_zone(name) -> ZoneInfo:
    if not isinstance(name, str) or name == "" or len(name) > 128:
        _fail("BAD_TIMEZONE", "tz must be an IANA zone name such as Europe/Berlin")
    if name.startswith(("/", ".")) or ".." in name or "\\" in name:
        _fail("BAD_TIMEZONE", f"tz {name!r} is not an IANA zone name")
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError, KeyError):
        _fail("UNKNOWN_TIMEZONE", f"unknown IANA time zone {name!r}")


# --------------------------------------------------------------------------
# DST resolution: classify a wall time as normal / gap / fold by round-trip.
# --------------------------------------------------------------------------

def _classify(naive: datetime, zone: ZoneInfo):
    """Return (kind, earlier_utc, later_utc).

    kind is 'normal', 'gap' or 'fold'. For normal, both instants are equal.
    For fold, earlier/later are the two real instants. For gap, they are
    the instants the two fold interpretations would map to (neither of
    which round-trips back to the requested wall time).
    """
    instants = []
    for fold in (0, 1):
        aware = naive.replace(tzinfo=zone, fold=fold)
        instants.append(aware.astimezone(timezone.utc))
    round_trips = [
        instant.astimezone(zone).replace(tzinfo=None) == naive
        for instant in instants
    ]
    if all(round_trips):
        if instants[0] == instants[1]:
            return "normal", instants[0], instants[1]
        return "fold", min(instants), max(instants)
    if not any(round_trips):
        return "gap", min(instants), max(instants)
    # One side round-trips: treat as normal with that instant.
    good = instants[0] if round_trips[0] else instants[1]
    return "normal", good, good


def _resolve(naive: datetime, zone: ZoneInfo, gap: str, fold: str):
    """Resolve one wall time. Returns (status, reasons, aware_local, utc).

    status: included | shifted | rejected. aware/utc are None if rejected.
    """
    kind, earlier, later = _classify(naive, zone)
    if kind == "normal":
        return "included", ["WALL_TIME_NORMAL"], earlier.astimezone(zone), earlier
    if kind == "fold":
        if fold == "reject":
            return "rejected", ["DST_FOLD_REJECTED"], None, None
        chosen = earlier if fold == "earlier" else later
        return ("included", [f"DST_FOLD_{fold.upper()}"],
                chosen.astimezone(zone), chosen)
    # gap
    if gap == "reject":
        return "rejected", ["DST_GAP_REJECTED"], None, None
    # The gap length is the offset jump; shifting the wall time by it lands
    # on the first valid wall time on the requested side.
    jump = later - earlier
    if gap == "shift_forward":
        shifted = naive + jump
        _, utc, _ = _classify(shifted, zone)
        return ("shifted", ["DST_GAP_SHIFT_FORWARD"],
                utc.astimezone(zone), utc)
    shifted = naive - jump
    _, _, utc = _classify(shifted, zone)
    return ("shifted", ["DST_GAP_SHIFT_BACKWARD"],
            utc.astimezone(zone), utc)


# --------------------------------------------------------------------------
# Candidate generation per period
# --------------------------------------------------------------------------

def _month_days(year: int, month: int) -> int:
    return calendar.monthrange(year, month)[1]


def _dates_from_bymonthday(year: int, month: int, monthdays, ledger_notes,
                           vanished=None):
    out = []
    last = _month_days(year, month)
    for md in monthdays:
        day = md if md > 0 else last + md + 1
        if 1 <= day <= last:
            out.append(date(year, month, day))
        else:
            ledger_notes.append(
                f"{year:04d}-{month:02d}-{md:02d} does not exist "
                f"(month has {last} days); skipped" if md > 0 else
                f"{year:04d}-{month:02d} day {md} does not exist "
                f"(month has {last} days); skipped")
            if vanished is not None:
                # Ledger completeness: the nominal candidate is recorded
                # as excluded, not left only in a prose note. A negative
                # monthday has no nominal calendar date, so name the
                # selector instead of inventing one.
                vanished.append(
                    f"{year:04d}-{month:02d}-{md:02d}" if md > 0 else
                    f"{year:04d}-{month:02d} day {md}")
    return out


_WEEKDAY_NAMES = ("Monday", "Tuesday", "Wednesday", "Thursday",
                  "Friday", "Saturday", "Sunday")


def _dates_from_byday_in_month(year: int, month: int, byday, notes=None):
    out = []
    last = _month_days(year, month)
    for item in byday:
        matches = [d for d in range(1, last + 1)
                   if date(year, month, d).weekday() == item.weekday]
        if item.ordinal is None:
            out.extend(date(year, month, d) for d in matches)
        elif 0 < item.ordinal <= len(matches):
            out.append(date(year, month, matches[item.ordinal - 1]))
        elif item.ordinal < 0 and abs(item.ordinal) <= len(matches):
            out.append(date(year, month, matches[item.ordinal]))
        elif notes is not None:
            # An ordinal that does not occur this month (5th Monday in a
            # four-Monday month) is normal RFC behaviour, not an error --
            # but it must not vanish silently either.
            notes.append(
                f"{year:04d}-{month:02d} has no "
                f"{_WEEKDAY_NAMES[item.weekday]} #{item.ordinal} "
                f"({len(matches)} in month); skipped")
    return out


def _month_candidates(year: int, month: int, rule: Rule, default_day: int,
                      notes, vanished=None) -> list[date]:
    has_md = bool(rule.bymonthday)
    has_bd = bool(rule.byday)
    if has_md and has_bd:
        # RFC 5545 Friday-the-13th rule: both present means intersection.
        md_dates = set(_dates_from_bymonthday(year, month,
                                              rule.bymonthday, notes,
                                              vanished))
        bd_dates = set(_dates_from_byday_in_month(year, month, rule.byday,
                                                  notes))
        return sorted(md_dates & bd_dates)
    if has_md:
        return sorted(set(_dates_from_bymonthday(
            year, month, rule.bymonthday, notes, vanished)))
    if has_bd:
        return sorted(set(_dates_from_byday_in_month(year, month, rule.byday,
                                                     notes)))
    if default_day <= _month_days(year, month):
        return [date(year, month, default_day)]
    notes.append(f"{year:04d}-{month:02d}-{default_day:02d} does not exist; "
                 "skipped")
    if vanished is not None:
        vanished.append(f"{year:04d}-{month:02d}-{default_day:02d}")
    return []


def _year_candidates(year: int, rule: Rule, start: date, notes,
                     vanished=None) -> list[date]:
    months = rule.bymonth or tuple(range(1, 13))
    has_md = bool(rule.bymonthday)
    has_bd = bool(rule.byday)
    ordinal_bd = [b for b in rule.byday if b.ordinal is not None]

    if not has_md and not has_bd:
        # Yearly on DTSTART's day-of-month; BYMONTH expands to each listed
        # month (RFC 5545 expansion table), it does not merely filter.
        out = []
        for month in rule.bymonth or (start.month,):
            if start.day <= _month_days(year, month):
                out.append(date(year, month, start.day))
            else:
                notes.append(
                    f"{year:04d}-{month:02d}-{start.day:02d} does "
                    "not exist (leap day in a common year); skipped")
                if vanished is not None:
                    vanished.append(
                        f"{year:04d}-{month:02d}-{start.day:02d}")
        return sorted(out)

    if ordinal_bd and not rule.bymonth:
        # Ordinal BYDAY without BYMONTH counts within the whole year.
        out = []
        plain = [b for b in rule.byday if b.ordinal is None]
        for item in ordinal_bd:
            matches = []
            day = date(year, 1, 1)
            day += timedelta(days=(item.weekday - day.weekday()) % 7)
            while day.year == year:
                matches.append(day)
                day += timedelta(days=7)
            if 0 < item.ordinal <= len(matches):
                out.append(matches[item.ordinal - 1])
            elif item.ordinal < 0 and abs(item.ordinal) <= len(matches):
                out.append(matches[item.ordinal])
            else:
                notes.append(
                    f"{year:04d} has no {_WEEKDAY_NAMES[item.weekday]} "
                    f"#{item.ordinal} ({len(matches)} in year); skipped")
        for item in plain:
            day = date(year, 1, 1)
            day += timedelta(days=(item.weekday - day.weekday()) % 7)
            while day.year == year:
                out.append(day)
                day += timedelta(days=7)
        if has_md:
            # BYDAY + BYMONTHDAY intersect, with the ordinal still counted
            # within the year (not re-counted per month).
            md_dates = set()
            for month in range(1, 13):
                md_dates.update(_dates_from_bymonthday(
                    year, month, rule.bymonthday, notes, vanished))
            out = [d for d in out if d in md_dates]
        return sorted(set(out))

    out: list[date] = []
    for month in months:
        out.extend(_month_candidates(year, month, rule, start.day, notes,
                                     vanished)
                   if (has_md or has_bd) else [])
    return sorted(set(out))


def _apply_bysetpos(candidates: list[date], bysetpos, notes,
                    dropped=None) -> list[date]:
    if not bysetpos:
        return candidates
    picked = []
    for pos in bysetpos:
        index = pos - 1 if pos > 0 else len(candidates) + pos
        if 0 <= index < len(candidates):
            picked.append(candidates[index])
        else:
            notes.append(f"BYSETPOS={pos} has no candidate in this period "
                         f"({len(candidates)} available); skipped")
    picked = sorted(set(picked))
    if dropped is not None:
        # Ledger completeness: a candidate BYSETPOS drops is still a
        # generated candidate, so the caller records why it vanished.
        dropped.extend(d for d in candidates if d not in picked)
    return picked


def _period_candidates(rule: Rule, start: datetime, index: int, notes,
                       dropped=None, vanished=None):
    """Candidate dates for period `index` (0-based), or None when the
    period start is beyond any plausible bound (year overflow)."""
    start_date = start.date()
    try:
        if rule.freq == "DAILY":
            day = start_date + timedelta(days=index * rule.interval)
            if rule.bymonth and day.month not in rule.bymonth:
                return []
            if rule.bymonthday:
                last = _month_days(day.year, day.month)
                wanted = {md if md > 0 else last + md + 1
                          for md in rule.bymonthday}
                if day.day not in wanted:
                    return []
            if rule.byday and day.weekday() not in {b.weekday
                                                   for b in rule.byday}:
                return []
            return _apply_bysetpos([day], rule.bysetpos, notes, dropped)

        if rule.freq == "WEEKLY":
            # Anchor: the WKST-starting week that contains DTSTART.
            offset = (start_date.weekday() - rule.wkst) % 7
            week_start = start_date - timedelta(days=offset)
            week_start += timedelta(weeks=index * rule.interval)
            # BYMONTHDAY limits the whole week when BYDAY is absent:
            # the DTSTART weekday is only the default when no other
            # day selector is present (else FREQ=WEEKLY;BYMONTHDAY=1
            # would miss every 1st not sharing DTSTART's weekday).
            if rule.byday:
                weekdays = {b.weekday for b in rule.byday}
            elif rule.bymonthday:
                weekdays = set(range(7))
            else:
                weekdays = {start_date.weekday()}
            days = []
            for wd in sorted(weekdays):
                day = week_start + timedelta(days=(wd - rule.wkst) % 7)
                if rule.bymonth and day.month not in rule.bymonth:
                    continue
                if rule.bymonthday:
                    last = _month_days(day.year, day.month)
                    wanted = {md if md > 0 else last + md + 1
                              for md in rule.bymonthday}
                    if day.day not in wanted:
                        continue
                days.append(day)
            return _apply_bysetpos(sorted(days), rule.bysetpos, notes, dropped)

        if rule.freq == "MONTHLY":
            total = (start.year * 12 + (start.month - 1)
                     + index * rule.interval)
            year, month = divmod(total, 12)
            month += 1
            if year > 9999:
                return None
            if rule.bymonth and month not in rule.bymonth:
                return []
            days = _month_candidates(year, month, rule, start.day, notes,
                                     vanished)
            return _apply_bysetpos(days, rule.bysetpos, notes, dropped)

        # YEARLY
        year = start.year + index * rule.interval
        if year > 9999:
            return None
        days = _year_candidates(year, rule, start_date, notes, vanished)
        return _apply_bysetpos(days, rule.bysetpos, notes, dropped)
    except (OverflowError, ValueError):
        return None


def _until_reached(rule: Rule, naive: datetime, utc: datetime | None) -> bool:
    """True when a candidate is strictly past UNTIL (UNTIL is inclusive)."""
    until = rule.until
    if until is None:
        return False
    if isinstance(until, datetime):
        # UTC UNTIL compares instants; a gap/fold-rejected candidate has no
        # instant, so it is never past UNTIL by this check alone.
        return utc is not None and utc > until
    return naive.date() > until  # date UNTIL: whole local day included


# --------------------------------------------------------------------------
# Public expansion
# --------------------------------------------------------------------------

def expand(spec) -> dict:
    """Expand one recurrence spec. Returns occurrences plus the ledger.

    spec keys: dtstart (local ISO), tz (IANA), rrule (string),
    exdates / rdates (lists of local ISO), gap, fold, limit.
    Raises OccuraError on any hostile or out-of-subset input.
    """
    if not isinstance(spec, dict):
        _fail("BAD_TYPE", "spec must be a JSON object")
    allowed = {"dtstart", "tz", "rrule", "exdates", "rdates",
               "gap", "fold", "limit"}
    unknown = set(spec) - allowed
    if unknown:
        _fail("UNKNOWN_FIELD", f"unknown spec field(s): {sorted(unknown)}")
    for required in ("dtstart", "tz", "rrule"):
        if required not in spec:
            _fail("MISSING_FIELD", f"spec must contain {required!r}")

    start = _parse_local_datetime(spec["dtstart"], "dtstart")
    zone = _load_zone(spec["tz"])
    rule = parse_rrule(spec["rrule"])

    gap = spec.get("gap", "shift_forward")
    fold = spec.get("fold", "earlier")
    if gap not in GAP_POLICIES:
        _fail("BAD_POLICY", f"gap must be one of {GAP_POLICIES}")
    if fold not in FOLD_POLICIES:
        _fail("BAD_POLICY", f"fold must be one of {FOLD_POLICIES}")

    limit = spec.get("limit", 100)
    if isinstance(limit, bool) or not isinstance(limit, int):
        _fail("BAD_TYPE", "limit must be an integer")
    if not 1 <= limit <= MAX_OCCURRENCES:
        _fail("OUT_OF_RANGE", f"limit outside 1..{MAX_OCCURRENCES}")

    def _date_list(name):
        value = spec.get(name, [])
        if not isinstance(value, list) or len(value) > MAX_LIST_ITEMS:
            _fail("BAD_TYPE", f"{name} must be a list of at most "
                              f"{MAX_LIST_ITEMS} local datetimes")
        parsed = [_parse_local_datetime(item, name) for item in value]
        if len(set(parsed)) != len(parsed):
            _fail("DUPLICATE_VALUE", f"{name} contains duplicates")
        return parsed

    exdates = set(_date_list("exdates"))
    matched_exdates: set[datetime] = set()
    rdates = _date_list("rdates")

    ledger: list[LedgerEntry] = []
    notes: list[str] = []
    occurrences: list[dict] = []
    seen_instants: set[datetime] = set()

    generated = 0          # candidates the rule produced (COUNT budget)
    scanned = 0
    exhausted = False
    stop_reason = None

    def record(naive: datetime, source_reasons: list[str],
               apply_until: bool = True) -> bool:
        """Resolve + ledger one candidate. Returns False to stop scanning
        because UNTIL was passed."""
        status, reasons, aware, utc = _resolve(naive, zone, gap, fold)
        entry = LedgerEntry(
            candidate_local=naive.isoformat(),
            status=status,
            reasons=source_reasons + reasons,
        )
        if apply_until and _until_reached(rule, naive, utc):
            if naive in exdates:
                matched_exdates.add(naive)
            entry.status = "excluded"
            entry.reasons = source_reasons + ["PAST_UNTIL"]
            ledger.append(entry)
            return False
        # An EXDATE may name either the candidate wall time or, for a
        # DST-gap candidate, the resolved local time the occurrence
        # would have carried (02:30 shifted to 03:30): a user copying
        # the printed occurrence time into EXDATE must not get a
        # silent no-op.
        resolved_naive = (aware.replace(tzinfo=None)
                          if aware is not None else None)
        exdate_hit = None
        if naive in exdates:
            exdate_hit = naive
        elif resolved_naive is not None and resolved_naive in exdates:
            exdate_hit = resolved_naive
        if exdate_hit is not None:
            matched_exdates.add(exdate_hit)
            entry.status = "excluded"
            entry.reasons = source_reasons + ["EXDATE_REMOVED"]
            if exdate_hit != naive:
                entry.reasons.append("EXDATE_MATCHED_RESOLVED_LOCAL")
                entry.resolved_local = resolved_naive.isoformat()
                if utc is not None:
                    entry.utc = _format_utc(utc)
                    entry.offset = _format_offset(aware.utcoffset())
            ledger.append(entry)
            return True
        if utc is not None and utc in seen_instants:
            entry.status = "excluded"
            entry.reasons = source_reasons + ["DUPLICATE_INSTANT"]
            entry.utc = _format_utc(utc)
            ledger.append(entry)
            return True
        if aware is not None and utc is not None:
            seen_instants.add(utc)
            entry.resolved_local = aware.replace(tzinfo=None).isoformat()
            entry.utc = _format_utc(utc)
            offset = aware.utcoffset()
            entry.offset = _format_offset(offset)
            occurrences.append({
                "local": entry.resolved_local,
                "utc": entry.utc,
                "utc_offset": entry.offset,
                "tz": spec["tz"],
                "reasons": list(entry.reasons),
            })
        ledger.append(entry)
        return True

    # DTSTART is always the first generated instance (RFC 5545 3.8.5.2),
    # even when it does not itself match the rule; the ledger says so.
    wall_time: time = start.time()
    dtstart_matched = False
    suppressed_notes = 0
    seen_notes: set[str] = set()
    empty_streak = 0
    index = 0
    while True:
        if index >= MAX_PERIODS:
            stop_reason = "PERIOD_CAP"
            break
        period_notes: list[str] = []
        period_dropped: list[date] = []
        period_vanished: list[str] = []
        candidates = _period_candidates(rule, start, index, period_notes,
                                        period_dropped, period_vanished)
        # A never-matching rule scans to the year cap; its per-period
        # notes must not grow unbounded (95k identical lines). Identical
        # notes collapse to one line; distinct notes are capped.
        for note in period_notes:
            if note in seen_notes or len(notes) >= MAX_NOTES:
                suppressed_notes += 1
            else:
                seen_notes.add(note)
                notes.append(note)
        if candidates is None:
            exhausted = True
            stop_reason = "YEAR_OVERFLOW"
            break
        stop = False
        generated_before = generated
        for day in period_dropped:
            naive = datetime.combine(day, wall_time)
            scanned += 1
            if scanned > MAX_CANDIDATES:
                stop_reason = "CANDIDATE_CAP"
                stop = True
                break
            reasons = ["BYSETPOS_EXCLUDED"]
            if naive < start:
                reasons.append("BEFORE_DTSTART")
            ledger.append(LedgerEntry(
                candidate_local=naive.isoformat(), status="excluded",
                reasons=reasons))
        for nominal in period_vanished if not stop else []:
            scanned += 1
            if scanned > MAX_CANDIDATES:
                stop_reason = "CANDIDATE_CAP"
                stop = True
                break
            reasons = ["NONEXISTENT_DATE"]
            if " day " not in nominal and nominal < start.date().isoformat():
                reasons.append("BEFORE_DTSTART")
            ledger.append(LedgerEntry(
                candidate_local=f"{nominal}T{wall_time.isoformat()}"
                if " day " not in nominal else nominal,
                status="excluded", reasons=reasons))
        for day in candidates if not stop else []:
            naive = datetime.combine(day, wall_time)
            scanned += 1
            if scanned > MAX_CANDIDATES:
                stop_reason = "CANDIDATE_CAP"
                stop = True
                break
            if naive < start:
                ledger.append(LedgerEntry(
                    candidate_local=naive.isoformat(), status="excluded",
                    reasons=["BEFORE_DTSTART"]))
                continue
            if rule.count is not None and generated >= rule.count:
                stop = True
                exhausted = True
                stop_reason = "COUNT_REACHED"
                break
            generated += 1
            if naive == start:
                dtstart_matched = True
                reasons = ["DTSTART", "RULE_MATCH"]
            else:
                reasons = ["RULE_MATCH"]
            if not record(naive, reasons):
                stop = True
                exhausted = True
                stop_reason = "UNTIL_REACHED"
                break
            if len(occurrences) >= limit and rule.count is None \
                    and rule.until is None:
                # Unbounded rule: limit is the only brake.
                stop = True
                stop_reason = "LIMIT_REACHED"
                break
        if stop:
            break
        if rule.count is not None and generated >= rule.count:
            exhausted = True
            stop_reason = "COUNT_REACHED"
            break
        if len(occurrences) >= limit and rule.count is None \
                and rule.until is None:
            stop_reason = "LIMIT_REACHED"
            break
        empty_streak = empty_streak + 1 if generated == generated_before \
            else 0
        if empty_streak >= MAX_EMPTY_STREAK[rule.freq]:
            stop_reason = "EMPTY_STREAK_CAP"
            break
        index += 1
        # Safety: a rule that can never match (e.g. Feb 30 yearly) must
        # still terminate. Period cap above bounds it; also stop when the
        # period start is far past UNTIL.
        if rule.until is not None and index > 0:
            probe_notes: list[str] = []
            probe = _period_candidates(rule, start, index, probe_notes)
            if probe is None:
                exhausted = True
                stop_reason = "YEAR_OVERFLOW"
                break

    if not dtstart_matched:
        # Insert DTSTART at the head; it consumes one COUNT slot, so if the
        # rule already generated COUNT occurrences the last one is dropped
        # and the ledger explains why.
        if rule.count is not None and generated >= rule.count and occurrences:
            dropped = occurrences.pop()
            seen_instants.discard(
                datetime.strptime(dropped["utc"], "%Y-%m-%dT%H:%M:%SZ")
                .replace(tzinfo=timezone.utc))
            for entry in reversed(ledger):
                if entry.utc == dropped["utc"] and entry.status in (
                        "included", "shifted"):
                    entry.status = "excluded"
                    entry.reasons = entry.reasons + [
                        "COUNT_CONSUMED_BY_DTSTART"]
                    break
        head_occurrences = occurrences
        occurrences = []
        saved_seen = set(seen_instants)
        seen_instants.clear()
        before = len(ledger)
        record(start, ["DTSTART", "DTSTART_NOT_MATCHING_RULE"])
        dtstart_entry = ledger.pop(before) if len(ledger) > before else None
        occurrences = occurrences + head_occurrences
        seen_instants.update(saved_seen)
        if dtstart_entry is not None:
            ledger.insert(0, dtstart_entry)
        # DTSTART takes a COUNT slot already counted above when the
        # rule filled COUNT (the dropped occurrence above); only count
        # it as newly generated when COUNT was not already reached,
        # so generated_by_rule never exceeds COUNT.
        if rule.count is None or generated < rule.count:
            generated += 1

    # RDATEs join the set after the rule; they do not consume COUNT.
    # UNTIL bounds RRULE generation only (RFC 5545 3.8.5.3), so an RDATE
    # outside the rule window still joins; EXDATE still removes it.
    for naive in sorted(rdates):
        record(naive, ["RDATE"], apply_until=False)

    # An EXDATE that removed nothing is a decision too: name it instead
    # of letting it vanish silently.
    for naive in sorted(exdates - matched_exdates):
        if len(notes) >= MAX_NOTES:
            break
        notes.append(f"EXDATE {naive.isoformat()} matched no candidate "
                     f"in the generated set; nothing was removed")

    if suppressed_notes:
        notes.append(f"{suppressed_notes} further period note(s) "
                     f"suppressed (cap {MAX_NOTES})")
    occurrences.sort(key=lambda item: item["utc"])
    truncated = False
    if len(occurrences) > limit:
        # The ledger must not call an occurrence "included" when the
        # limit cut it from the returned set: name the truncation on
        # exactly the entries whose instant was dropped.
        dropped_utcs = {item["utc"] for item in occurrences[limit:]}
        occurrences = occurrences[:limit]
        truncated = True
        for entry in ledger:
            if entry.utc in dropped_utcs and entry.status in (
                    "included", "shifted"):
                entry.status = "excluded"
                entry.reasons = entry.reasons + ["TRUNCATED_TO_LIMIT"]

    # The ledger is an audit trail, so it reads in candidate order.
    # Generation order is not candidate order: BYSETPOS drops and
    # vanished dates are recorded before their period's picks, RDATEs
    # after the whole rule, and a non-matching DTSTART is inserted at
    # the head. A stable sort keeps same-candidate entries (rule vs
    # RDATE vs EXDATE) in the order they were decided.
    ledger.sort(key=lambda entry: entry.candidate_local)
    return {
        "occurrences": occurrences,
        "ledger": [entry.as_dict() for entry in ledger],
        "notes": notes,
        "meta": {
            "tz": spec["tz"],
            "gap_policy": gap,
            "fold_policy": fold,
            "generated_by_rule": generated,
            "returned": len(occurrences),
            "exhausted": exhausted,
            "stop_reason": stop_reason,
            "truncated_to_limit": truncated,
        },
    }


def _format_utc(utc: datetime) -> str:
    # strftime %Y is not zero-padded below year 1000 on Linux, which
    # would print 1-01-01T09:00:00Z next to a 0001-01-01 local time.
    return (f"{utc.year:04d}-{utc.month:02d}-{utc.day:02d}"
            f"T{utc.hour:02d}:{utc.minute:02d}:{utc.second:02d}Z")


def _format_offset(offset: timedelta | None) -> str:
    if offset is None:
        return "+00:00"
    total = int(offset.total_seconds())
    sign = "+" if total >= 0 else "-"
    total = abs(total)
    return f"{sign}{total // 3600:02d}:{(total % 3600) // 60:02d}"
