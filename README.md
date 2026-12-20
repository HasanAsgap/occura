# Occura — recurrence expansion you can audit

**Code Olympics Winter Championship 2026 · Precision lane**
Team: HASAN ASGAP (solo)

Most recurrence libraries answer *"when does it happen?"* and stay silent
about everything else: why a date vanished, what happened to the 02:30
alarm on spring-forward day, whether the duplicated 01:30 in autumn is
the first or the second one. Occura answers *"when, and why exactly
that?"* Every candidate the rule generates lands in a **decision ledger**
with a machine-readable reason: included, excluded, shifted or rejected,
and the rule that decided it.

```console
$ python3 -m occura --dtstart 2026-03-06T02:30 --tz America/New_York \
    --rrule 'FREQ=DAILY;COUNT=5' --ledger
2026-03-06T02:30:00 -05:00 America/New_York  = 2026-03-06T07:30:00Z  [DTSTART, RULE_MATCH, WALL_TIME_NORMAL]
2026-03-07T02:30:00 -05:00 America/New_York  = 2026-03-07T07:30:00Z  [RULE_MATCH, WALL_TIME_NORMAL]
2026-03-08T03:30:00 -04:00 America/New_York  = 2026-03-08T07:30:00Z  [RULE_MATCH, DST_GAP_SHIFT_FORWARD]
2026-03-09T02:30:00 -04:00 America/New_York  = 2026-03-09T06:30:00Z  [RULE_MATCH, WALL_TIME_NORMAL]
2026-03-10T02:30:00 -04:00 America/New_York  = 2026-03-10T06:30:00Z  [RULE_MATCH, WALL_TIME_NORMAL]
# returned=5 generated_by_rule=5 stop=COUNT_REACHED gap=shift_forward fold=earlier
# decision ledger
# 2026-03-08T02:30:00 shifted [RULE_MATCH, DST_GAP_SHIFT_FORWARD] -> 2026-03-08T07:30:00Z
```

On 2026-03-08 the wall time 02:30 does not exist in New York. Occura does
not guess silently: the gap policy you chose (`shift_forward` here) is
named in the output, and the ledger keeps the original candidate next to
the resolved instant.

## Run it

Python 3.9+ standard library only — nothing to install.

```console
python3 -m occura --dtstart 2026-01-30T09:00 --tz Asia/Jakarta \
    --rrule 'FREQ=MONTHLY;BYDAY=-1FR;COUNT=6' \
    --exdate 2026-03-27T09:00 --rdate 2026-04-01T09:00 --ledger
python3 -m occura --spec examples/dst-gap.json --format json
echo '{"dtstart":"2026-01-01T09:00","tz":"Europe/Berlin","rrule":"FREQ=WEEKLY;COUNT=4"}' \
  | python3 -m occura --spec -
```

Add `--verify` to re-expand independently and check the trace against
fresh expansion plus sorted/unique/limit/ledger invariants; a tampered
or stale trace fails with the exact mismatch instead of passing silently.

Exit code is `0` on success and `2` on any input error, with a stable
error code (`error [UNSUPPORTED_TOKEN]: BYHOUR is outside Occura's locked
subset`). Bad input never produces a traceback.

## Run the tests (one command)

```console
python3 -m unittest discover -s tests -v
```

190 tests: RFC 5545 golden examples, a DST matrix (New York gap/fold,
Berlin, Lord Howe's 30-minute shift, Apia's skipped day in 2011,
Kathmandu's +05:45, Chatham's +13:45, Santiago's midnight
transitions, Casablanca's negative-DST Ramadan), 45+ hostile rules and 15 hostile specs each checked
for its exact error code, differential tests against an independent
brute-force oracle (500 randomised rules), property tests (sorted,
unique, ledger covers every candidate), and a deterministic fuzzer
(10,000 mutated/garbage rules: only `OccuraError` may escape, never a
crash). Expected values are hand-derived from the RFC and published IANA
transition facts, not copied from program output.

## The locked subset (honest scope)

Occura implements a deliberately locked subset of RFC 5545 and **rejects
everything outside it loudly** instead of approximating:

| Token | Supported |
|---|---|
| `FREQ` | `DAILY`, `WEEKLY`, `MONTHLY`, `YEARLY` |
| `INTERVAL`, `COUNT`, `UNTIL` | yes (`COUNT`+`UNTIL` together is an error) |
| `BYDAY` | plain, and ordinal (`2TU`, `-1FR`) for MONTHLY/YEARLY |
| `BYMONTHDAY`, `BYMONTH`, `BYSETPOS`, `WKST` | yes |
| `EXDATE`, `RDATE` | local wall times in the same zone |
| `BYHOUR`, `BYMINUTE`, `BYSECOND`, `BYWEEKNO`, `BYYEARDAY`, `BYEASTER`, `FREQ=HOURLY`… | **rejected** with `UNSUPPORTED_TOKEN` / `UNSUPPORTED_FREQ` |

Every occurrence carries DTSTART's wall-clock time. Decisions that other
libraries hide are stated here and covered by tests:

- **DST gap** (wall time does not exist): `reject`, `shift_forward`
  (default) or `shift_backward`, by the exact offset jump — including
  30-minute (Lord Howe) and 24-hour (Apia) jumps.
- **DST fold** (wall time happens twice): `earlier` (default), `later`
  or `reject`.
- **DTSTART is always the first generated instance** (RFC 5545 §3.8.5.2),
  even when it does not match the rule; the ledger marks it
  `DTSTART_NOT_MATCHING_RULE` and it consumes one `COUNT` slot.
- **EXDATE consumes COUNT**: the rule generates `COUNT` candidates, then
  exclusions remove from that set. RDATEs join afterwards, do not
  consume COUNT, and are not bounded by `UNTIL` (which limits RRULE
  generation only); an `EXDATE` still removes an RDATE. An `EXDATE`
  may name the candidate wall time or the resolved local time of a
  gap-shifted occurrence, and one that matches nothing is named in
  the notes instead of vanishing. Duplicate instants are excluded
  and explained.
- **BYDAY + BYMONTHDAY in MONTHLY is an intersection** (the RFC's
  Friday-the-13th rule). Ordinal `BYDAY` in YEARLY without `BYMONTH`
  counts within the year, including when `BYMONTHDAY` intersects it;
  `BYMONTH` alone expands DTSTART's day-of-month into each listed month.
  Mixed ordinal and plain `BYDAY` values (e.g. `-1SU,TU`) union: each
  value expands within the period, as RFC 5545 specifies.
- **`BYSETPOS` selects from the full first period**, then instances
  before DTSTART are dropped and explained as `BEFORE_DTSTART` in the
  ledger (some libraries re-index the first partial week instead).
- **`UNTIL` is a date or a UTC instant, never floating**: `UNTIL=20260103`
  includes that whole local day; `UNTIL=20260103T020000Z` compares
  instants inclusively; a datetime without `Z` is rejected `BAD_UNTIL`
  instead of being silently read as local wall time.
- Invalid dates (31 Feb, leap day in a common year) are skipped with a
  note in the ledger output, never rolled into the next month.
- **The ledger reads in candidate order**, not generation order:
  BYSETPOS drops, vanished dates, early RDATEs and a non-matching
  DTSTART all sort to their own date in the audit trail.
- **`limit` truncation is named in the ledger**: occurrences cut by
  `limit` become `excluded` with reason `TRUNCATED_TO_LIMIT`, never
  left as `included` while absent from the returned set.
- Hard caps: input length, list sizes, `COUNT`/`limit` ≤ 10,000,
  candidate, period and consecutive-empty-period scan caps (the last
  scaled to ~60 years per frequency, beyond any legitimate sparse
  gap such as Feb 29 on a fixed weekday) — a hostile or
  never-matching rule terminates fast with a named `stop_reason`
  (`EMPTY_STREAK_CAP`) instead of scanning 100,000 periods.

### Not handled (stated, not hidden)

- Sub-daily frequencies and `BYHOUR`-style expansion (rejected, above).
- `UNTIL` with a UTC offset other than `Z`; floating times without a zone.
- Multiple RRULEs per event, `RECURRENCE-ID` overrides, VTIMEZONE parsing.
- Historical zone data is whatever the host's IANA database provides via
  `zoneinfo`; Occura does not bundle its own tzdata.

## Why this is the Precision entry

The lane rewards correctness under hostile input and tests that cover the
edge cases. Occura's wedge is that correctness is *inspectable*: the
decision ledger turns every silent library choice — gap, fold, EXDATE vs
COUNT, unsynced DTSTART, duplicate instant — into a named, testable
reason. Judges feeding empty, malformed, huge or ambiguous input get a
stable error code or a bounded, explained answer, never a crash or a
quietly wrong date.

## Layout

- `occura/core.py` — parser (hostile-input boundary), DST classifier,
  per-period candidate generation, ledger.
- `occura/__main__.py` — CLI: flags, JSON spec file/stdin, text/JSON out.
- `tests/test_occura.py`, `tests/test_cli.py` — the suite above.
- `examples/` — runnable JSON specs.
- `docs/index.html` — static demo page with worked examples.

## AI tools

Built during the 72-hour window with AI assistance (Muse) for
implementation and test generation, directed and reviewed by the team.
Every claim in this README is backed by a test in `tests/`; design
decisions (locked subset, DST policies, ledger) were made before coding
and are stated above so any part of the code can be explained from them.
