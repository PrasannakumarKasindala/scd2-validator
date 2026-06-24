"""Run the checks against a dimension using DuckDB.

Why DuckDB and not pandas or a hand-rolled Python pass: SCD2 validation is a
set of grouped window-function queries over the whole table. Pushing that into a
columnar engine keeps memory bounded and lets the exact same SQL run in-warehouse
against Snowflake/Postgres (see ``report.emit_sql`` and ADR-001). The source is
never mutated -- we only ``SELECT``.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path

from .checks import Check, build_checks
from .config import Contract
from .logging_setup import get_logger

log = get_logger()


@dataclass
class CheckResult:
    name: str
    severity: str
    unit: str
    affected_units: int          # distinct keys/surrogates in violation
    violating_rows: int          # source rows implicated
    samples: list[str] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return self.affected_units == 0


@dataclass
class FactSpec:
    """A fact table to measure blast radius against."""
    source: str
    keys: list[str]                 # fact columns aligning to contract.natural_key
    value_per_row: float | None = None


@dataclass
class ValidationResult:
    source: str
    total_rows: int
    total_keys: int
    results: list[CheckResult] = field(default_factory=list)
    broken_keys: int = 0         # distinct natural keys failing >=1 error check
    elapsed_s: float = 0.0
    # Blast radius (populated only when a fact table is supplied).
    total_fact_rows: int | None = None
    affected_fact_rows: int | None = None

    @property
    def errors(self) -> list[CheckResult]:
        return [r for r in self.results if r.severity == "error" and not r.passed]

    @property
    def warnings(self) -> list[CheckResult]:
        return [r for r in self.results if r.severity == "warn" and not r.passed]

    @property
    def ok(self) -> bool:
        return len(self.errors) == 0

    @property
    def pct_broken(self) -> float:
        return 100.0 * self.broken_keys / self.total_keys if self.total_keys else 0.0

    @property
    def pct_fact_affected(self) -> float | None:
        if not self.total_fact_rows:
            return None
        return 100.0 * (self.affected_fact_rows or 0) / self.total_fact_rows

    @property
    def trust_score(self) -> float:
        """0-100. 100 = every key has clean history under the error checks."""
        return round(100.0 * (1 - self.broken_keys / self.total_keys), 1) \
            if self.total_keys else 100.0


def _connect():
    import duckdb
    return duckdb.connect(":memory:")


def _sql_str(s: str) -> str:
    return "'" + s.replace("'", "''") + "'"


def _load_source(con, source: str) -> None:
    """Register the source (parquet/csv/duckdb table ref) as view ``dim``.

    Read-only: we create a view over the file, never a table copy we could
    accidentally write back.
    """
    low = source.lower()
    if low.endswith((".parquet", ".csv", ".tsv")):
        if not Path(source).exists():
            raise FileNotFoundError(f"source not found: {source}")
    if low.endswith(".parquet"):
        con.execute(f"CREATE VIEW dim AS SELECT * FROM read_parquet({_sql_str(source)})")
    elif low.endswith(".csv") or low.endswith(".tsv"):
        con.execute(f"CREATE VIEW dim AS SELECT * FROM read_csv_auto({_sql_str(source)})")
    else:
        # Treat as an existing relation name in an attached database.
        con.execute(f"CREATE VIEW dim AS SELECT * FROM {source}")


def validate(
    source: str,
    contract: Contract,
    sample_size: int = 5,
    fact: FactSpec | None = None,
) -> ValidationResult:
    t0 = time.perf_counter()
    con = _connect()
    _load_source(con, source)

    total_rows = con.execute("SELECT COUNT(*) FROM dim").fetchone()[0]
    nk_cols = ", ".join('"' + c + '"' for c in contract.natural_key)
    total_keys = con.execute(
        f"SELECT COUNT(*) FROM (SELECT DISTINCT {nk_cols} FROM dim)"
    ).fetchone()[0]

    checks: list[Check] = build_checks(contract)
    results: list[CheckResult] = []
    broken_key_selects: list[str] = []

    for chk in checks:
        rows = con.execute(chk.sql).fetchall()
        affected = len(rows)
        violating = sum(r[-1] for r in rows) if rows else 0
        samples = [
            "|".join(str(v) for v in r[:-1])
            for r in rows[:sample_size]
        ]
        results.append(CheckResult(
            name=chk.name, severity=chk.severity, unit=chk.unit,
            affected_units=affected, violating_rows=violating, samples=samples,
        ))
        if chk.severity == "error" and chk.unit == "natural_key" and affected:
            broken_key_selects.append(f"({chk.sql})")

    # A key is "broken" if it fails any error-level natural-key check. Union the
    # offending-key sets into a temp table we can also join facts against.
    broken_keys = 0
    total_fact_rows: int | None = None
    affected_fact_rows: int | None = None
    if broken_key_selects:
        union = " UNION ".join(
            f"SELECT {nk_cols} FROM {s} AS _t" for s in broken_key_selects
        )
        con.execute(
            f"CREATE TEMP TABLE broken_keys AS "
            f"SELECT DISTINCT {nk_cols} FROM ({union})"
        )
        broken_keys = con.execute("SELECT COUNT(*) FROM broken_keys").fetchone()[0]

    if fact is not None:
        _load_fact(con, fact)
        total_fact_rows = con.execute("SELECT COUNT(*) FROM fact").fetchone()[0]
        if broken_keys:
            on = " AND ".join(
                f'f."{fk}" = b."{nk}"'
                for fk, nk in zip(fact.keys, contract.natural_key, strict=True)
            )
            affected_fact_rows = con.execute(
                f"SELECT COUNT(*) FROM fact f "
                f"JOIN broken_keys b ON {on}"
            ).fetchone()[0]
        else:
            affected_fact_rows = 0

    con.close()
    elapsed = time.perf_counter() - t0
    result = ValidationResult(
        source=source, total_rows=total_rows, total_keys=total_keys,
        results=results, broken_keys=broken_keys, elapsed_s=elapsed,
        total_fact_rows=total_fact_rows, affected_fact_rows=affected_fact_rows,
    )
    log.info(
        "validate.done",
        extra={
            "source": source, "rows": total_rows, "keys": total_keys,
            "broken_keys": broken_keys, "errors": len(result.errors),
            "warnings": len(result.warnings),
            "affected_fact_rows": affected_fact_rows,
            "elapsed_s": round(elapsed, 4),
        },
    )
    return result


def _load_fact(con, fact: FactSpec) -> None:
    low = fact.source.lower()
    if low.endswith(".parquet"):
        con.execute(f"CREATE VIEW fact AS SELECT * FROM read_parquet({_sql_str(fact.source)})")
    elif low.endswith(".csv") or low.endswith(".tsv"):
        con.execute(
            f"CREATE VIEW fact AS SELECT * FROM read_csv_auto({_sql_str(fact.source)})"
        )
    else:
        con.execute(f"CREATE VIEW fact AS SELECT * FROM {fact.source}")
