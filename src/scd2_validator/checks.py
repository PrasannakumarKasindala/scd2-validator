"""Each SCD2 invariant, expressed as SQL over a relation called ``dim``.

Every check returns rows shaped as ``(<unit columns...>, n)`` where ``n`` is the
number of offending source rows attributable to that unit. The unit is usually
the natural key, so the engine can uniformly count *affected keys* (rows
returned) and *violating rows* (sum of ``n``), and sample a few offenders.

Temporal correctness note: the "current" row's ``valid_to`` is treated as
+infinity. We encode that directly (``valid_to IS NULL`` OR the configured
sentinel) rather than fabricating a typed max value, so the same SQL works
whether the columns are DATE, TIMESTAMP, or an integer version.
"""

from __future__ import annotations

from dataclasses import dataclass

from .config import Contract


@dataclass(frozen=True)
class Check:
    name: str
    severity: str
    unit: str          # "natural_key" or "surrogate_key"
    sql: str


def _q(col: str) -> str:
    return '"' + col.replace('"', '""') + '"'


def _nk_list(c: Contract) -> str:
    return ", ".join(_q(col) for col in c.natural_key)


def _is_open(c: Contract) -> str:
    vt = _q(c.valid_to)
    if c.open_sentinel.upper() == "NULL":
        return f"{vt} IS NULL"
    sentinel = c.open_sentinel.replace("'", "''")
    return f"CAST({vt} AS VARCHAR) = '{sentinel}'"


def build_checks(c: Contract) -> list[Check]:
    nk = _nk_list(c)
    vf, vt = _q(c.valid_from), _q(c.valid_to)
    is_open = _is_open(c)
    enabled = c.enabled()
    checks: list[Check] = []

    if "invalid_interval" in enabled:
        # A closed row whose window is empty or reversed (from >= to).
        checks.append(Check(
            "invalid_interval", enabled["invalid_interval"], "natural_key",
            f"""
            SELECT {nk}, COUNT(*) AS n
            FROM dim
            WHERE NOT ({is_open}) AND {vt} IS NOT NULL AND {vf} >= {vt}
            GROUP BY {nk}
            """,
        ))

    if "overlaps" in enabled:
        # Order each key's history; a row overlaps the next if its end (or +inf
        # for the open row) is beyond the next row's start.
        checks.append(Check(
            "overlaps", enabled["overlaps"], "natural_key",
            f"""
            WITH ordered AS (
              SELECT {nk}, {vf}, {vt},
                     LEAD({vf}) OVER (PARTITION BY {nk} ORDER BY {vf}) AS next_from
              FROM dim
            )
            SELECT {nk}, COUNT(*) AS n
            FROM ordered
            WHERE next_from IS NOT NULL
              AND ({vt} IS NULL OR {vt} > next_from)
            GROUP BY {nk}
            """,
        ))

    if "gaps" in enabled:
        checks.append(Check(
            "gaps", enabled["gaps"], "natural_key",
            f"""
            WITH ordered AS (
              SELECT {nk}, {vf}, {vt},
                     LEAD({vf}) OVER (PARTITION BY {nk} ORDER BY {vf}) AS next_from
              FROM dim
            )
            SELECT {nk}, COUNT(*) AS n
            FROM ordered
            WHERE next_from IS NOT NULL AND {vt} IS NOT NULL AND {vt} < next_from
            GROUP BY {nk}
            """,
        ))

    if "multiple_current" in enabled:
        checks.append(Check(
            "multiple_current", enabled["multiple_current"], "natural_key",
            f"""
            SELECT {nk}, COUNT(*) AS n
            FROM dim
            WHERE {is_open}
            GROUP BY {nk}
            HAVING COUNT(*) > 1
            """,
        ))

    if "current_flag_consistency" in enabled and c.current_flag:
        cf = _q(c.current_flag)
        checks.append(Check(
            "current_flag_consistency", enabled["current_flag_consistency"],
            "natural_key",
            f"""
            SELECT {nk}, COUNT(*) AS n
            FROM dim
            WHERE (COALESCE({cf}, FALSE)) <> ({is_open})
            GROUP BY {nk}
            """,
        ))

    if "duplicate_versions" in enabled:
        checks.append(Check(
            "duplicate_versions", enabled["duplicate_versions"], "natural_key",
            f"""
            SELECT {nk}, COUNT(*) AS n
            FROM dim
            GROUP BY {nk}, {vf}
            HAVING COUNT(*) > 1
            """,
        ))

    if "surrogate_uniqueness" in enabled and c.surrogate_key:
        sk = _q(c.surrogate_key)
        checks.append(Check(
            "surrogate_uniqueness", enabled["surrogate_uniqueness"],
            "surrogate_key",
            f"""
            SELECT {sk} AS unit, COUNT(*) AS n
            FROM dim
            GROUP BY {sk}
            HAVING COUNT(*) > 1
            """,
        ))

    return checks
