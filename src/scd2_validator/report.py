"""Render validation results for humans, machines, and the warehouse.

Third output type mirrors the portfolio's house style: Silt emits OPTIMIZE SQL it
won't run; here we emit the *validation* SQL so a reader can run the identical
checks in Snowflake/Postgres against the live table, no data leaving the
warehouse. scd2-validator never writes to the dimension.
"""

from __future__ import annotations

import json
import re

from .checks import build_checks
from .config import Contract
from .cost import BlastRadius
from .engine import ValidationResult

_LABEL = {
    "invalid_interval": "invalid interval (from >= to)",
    "overlaps": "overlapping versions",
    "gaps": "history gaps",
    "multiple_current": "multiple current rows",
    "current_flag_consistency": "is_current disagrees with valid_to",
    "duplicate_versions": "duplicate (key, valid_from)",
    "surrogate_uniqueness": "duplicate surrogate key",
}


def render_text(result: ValidationResult, blast: BlastRadius) -> str:
    out: list[str] = []
    a = out.append
    status = "PASS" if result.ok else "FAIL"
    a("=" * 72)
    a(f"scd2-validator :: {result.source}   [{status}]")
    a("=" * 72)
    a(f"rows: {result.total_rows:,}   keys: {result.total_keys:,}   "
      f"scanned in {result.elapsed_s:.2f}s")
    a(f"trust score: {blast.trust_score}/100   "
      f"broken keys: {blast.broken_keys:,} ({blast.pct_keys_broken:.2f}%)")
    if blast.has_fact:
        a(f"fact rows on broken history: {blast.affected_fact_rows:,} "
          f"of {blast.total_fact_rows:,} ({blast.pct_fact_rows:.2f}%)")
        if blast.dollars_at_risk is not None:
            a(f"measurement value on broken joins: ${blast.dollars_at_risk:,.2f}")
    a("")
    a(f"{'check':<38}{'sev':>6}{'keys/units':>12}{'rows':>10}")
    a("-" * 72)
    for r in result.results:
        label = _LABEL.get(r.name, r.name)
        mark = "" if r.passed else ("  ✗" if r.severity == "error" else "  !")
        a(f"{label:<38}{r.severity:>6}{r.affected_units:>12,}{r.violating_rows:>10,}{mark}")
    a("-" * 72)
    # Show a couple of offending examples for the worst error check.
    worst = max(
        (r for r in result.results if not r.passed and r.severity == "error"),
        key=lambda r: r.affected_units, default=None,
    )
    if worst and worst.samples:
        a(f"e.g. keys failing '{_LABEL.get(worst.name, worst.name)}': "
          + ", ".join(worst.samples))
    a("")
    a("scd2-validator did not modify the dimension. Run the same checks in your "
      "warehouse with:\n  scd2-validate emit-sql --contract <file> --table <name>")
    return "\n".join(out)


def render_json(result: ValidationResult, blast: BlastRadius) -> str:
    payload = {
        "source": result.source,
        "status": "pass" if result.ok else "fail",
        "rows": result.total_rows,
        "keys": result.total_keys,
        "elapsed_s": round(result.elapsed_s, 4),
        "trust_score": blast.trust_score,
        "broken_keys": blast.broken_keys,
        "pct_keys_broken": blast.pct_keys_broken,
        "affected_fact_rows": blast.affected_fact_rows,
        "total_fact_rows": blast.total_fact_rows,
        "pct_fact_rows": blast.pct_fact_rows,
        "dollars_at_risk": blast.dollars_at_risk,
        "checks": [
            {
                "check": r.name,
                "severity": r.severity,
                "unit": r.unit,
                "affected_units": r.affected_units,
                "violating_rows": r.violating_rows,
                "passed": r.passed,
                "samples": r.samples,
            }
            for r in result.results
        ],
    }
    return json.dumps(payload, indent=2)


def emit_sql(contract: Contract, table: str) -> str:
    """Emit the validation queries against a live warehouse table."""
    lines = [
        f"-- scd2-validator checks for {table}. Read-only -- run in your warehouse.",
        "-- Each query returns the offending keys. Empty result = check passes.",
    ]
    for chk in build_checks(contract):
        sql = re.sub(r"\bdim\b", table, chk.sql).strip()
        lines.append(f"\n-- [{chk.severity}] {_LABEL.get(chk.name, chk.name)}")
        lines.append(sql + ";")
    return "\n".join(lines)
