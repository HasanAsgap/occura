"""Independent trace verification for an Occura expansion result.

verify(spec, result) re-expands the spec from scratch and checks the
supplied result against it plus structural invariants, so a tampered
or stale trace is caught without trusting the producer. Returns a
list of problem strings; an empty list means the trace is faithful.
"""

from __future__ import annotations

import copy

from .core import expand


def verify(spec, result) -> list[str]:
    problems: list[str] = []
    if not isinstance(result, dict):
        return ["result is not an object"]
    expected = expand(copy.deepcopy(spec))
    occ = result.get("occurrences")
    if not isinstance(occ, list):
        return ["occurrences missing or not a list"]
    utcs = [o.get("utc") for o in occ if isinstance(o, dict)]
    if len(utcs) != len(occ):
        problems.append("occurrence entry is not an object")
    if utcs != sorted(utcs):
        problems.append("occurrences not sorted by utc")
    if len(set(utcs)) != len(utcs):
        problems.append("duplicate utc instant in occurrences")
    limit = spec.get("limit", 100) if isinstance(spec, dict) else 100
    if isinstance(limit, int) and len(occ) > limit:
        problems.append(f"returned {len(occ)} exceeds limit {limit}")
    for key in ("occurrences", "ledger", "notes", "meta"):
        if result.get(key) != expected.get(key):
            problems.append(f"{key} does not match fresh expansion")
    ledger_utc = [e["utc"] for e in result.get("ledger", [])
                  if isinstance(e, dict) and "utc" in e
                  and e.get("status") in ("included", "shifted")]
    if sorted(ledger_utc) != sorted(utcs):
        problems.append("ledger included/shifted instants != occurrences")
    return problems
