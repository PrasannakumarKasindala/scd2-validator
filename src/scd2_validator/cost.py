"""Price the blast radius of broken SCD2 history.

Pure arithmetic over the counts the engine already measured -- no data access,
no model artifact, so every number is inspectable (the same philosophy as the
rest of this portfolio). The chain of reasoning:

    broken key  ->  every fact row that as-of-joins to that key resolves to the
                    wrong dimension version (or none) -> the metric computed from
                    that fact row is misattributed.

Without a fact table we report the dimension-side exposure (keys and % broken)
and a trust score. With one, we report the actual number of fact rows whose
history resolution is corrupted, and -- if given a value per row -- the dollars
of measurement sitting on top of a broken join.
"""

from __future__ import annotations

from dataclasses import dataclass

from .engine import FactSpec, ValidationResult


@dataclass
class BlastRadius:
    broken_keys: int
    total_keys: int
    pct_keys_broken: float
    trust_score: float
    affected_fact_rows: int | None
    total_fact_rows: int | None
    pct_fact_rows: float | None
    dollars_at_risk: float | None

    @property
    def has_fact(self) -> bool:
        return self.total_fact_rows is not None


def assess(result: ValidationResult, fact: FactSpec | None = None) -> BlastRadius:
    dollars = None
    if (
        fact is not None
        and fact.value_per_row is not None
        and result.affected_fact_rows is not None
    ):
        dollars = result.affected_fact_rows * fact.value_per_row
    return BlastRadius(
        broken_keys=result.broken_keys,
        total_keys=result.total_keys,
        pct_keys_broken=round(result.pct_broken, 3),
        trust_score=result.trust_score,
        affected_fact_rows=result.affected_fact_rows,
        total_fact_rows=result.total_fact_rows,
        pct_fact_rows=(
            round(result.pct_fact_affected, 3)
            if result.pct_fact_affected is not None else None
        ),
        dollars_at_risk=dollars,
    )
