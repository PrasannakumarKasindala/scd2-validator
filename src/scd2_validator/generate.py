"""Generate a synthetic SCD2 dimension (and matching fact) with planted defects.

Built entirely in SQL for speed -- a clean version history is generated with
window functions, then a handful of targeted UPDATE/INSERT statements inject the
seven defect classes into disjoint blocks of natural keys, so the expected
violation counts are deterministic. This is generator code, so writing is fine;
the validator itself never mutates anything.
"""

from __future__ import annotations

from pathlib import Path

from .logging_setup import get_logger

log = get_logger()

SENTINEL = "9999-12-31"


def generate(
    out_dir: str,
    n_keys: int = 100_000,
    defect_rate: float = 0.06,
    facts_per_key: int = 10,
    seed: int = 7,
) -> tuple[str, str]:
    """Write ``dim_customer.parquet`` and ``fact_orders.parquet`` under ``out_dir``.

    Returns the two paths. ~6% of keys get a defect, split evenly across the
    seven classes into disjoint key ranges.
    """
    import duckdb

    root = Path(out_dir)
    root.mkdir(parents=True, exist_ok=True)
    dim_path = str(root / "dim_customer.parquet")
    fact_path = str(root / "fact_orders.parquet")

    n_defect = int(n_keys * defect_rate)
    b = max(1, n_defect // 6)   # keys per defect class

    con = duckdb.connect(":memory:")
    con.execute("SET default_null_order = 'nulls_last'")

    # Clean base: defect-target keys forced to 4 versions so injections apply.
    con.execute(f"""
        CREATE TABLE k AS
        SELECT id AS customer_id,
               CASE WHEN id <= {6 * b} THEN 4 ELSE 1 + (id % 6) END AS nver
        FROM range(1, {n_keys} + 1) t(id);

        CREATE TABLE dim AS
        WITH expanded AS (
            SELECT customer_id, nver, UNNEST(range(0, nver)) AS ver FROM k
        )
        SELECT
            customer_id,
            ver,
            nver,
            DATE '2020-01-01' + CAST(ver * 90 AS INTEGER)            AS valid_from,
            CASE WHEN ver = nver - 1 THEN DATE '{SENTINEL}'
                 ELSE DATE '2020-01-01' + CAST((ver + 1) * 90 AS INTEGER) END
                                                                    AS valid_to,
            (ver = nver - 1)                                        AS is_current
        FROM expanded;

        ALTER TABLE dim ADD COLUMN customer_sk BIGINT;
        UPDATE dim SET customer_sk = rowid + 1;
    """)

    # Inject defects into disjoint key blocks. Each block is [lo, hi].
    def block(i: int) -> tuple[int, int]:
        return i * b + 1, (i + 1) * b

    ov = block(0)
    mc = block(1)
    gp = block(2)
    ii = block(3)
    cf = block(4)
    dv = block(5)

    con.execute(f"""
        -- 1. overlaps: extend a closed row's end past the next start
        UPDATE dim SET valid_to = valid_to + 200
        WHERE customer_id BETWEEN {ov[0]} AND {ov[1]} AND ver = 1;

        -- 2. multiple_current: a second open row
        UPDATE dim SET is_current = TRUE, valid_to = DATE '{SENTINEL}'
        WHERE customer_id BETWEEN {mc[0]} AND {mc[1]} AND ver = 1;

        -- 3. gaps: pull a row's end in, leaving a hole (warn-level)
        UPDATE dim SET valid_to = valid_to - 30
        WHERE customer_id BETWEEN {gp[0]} AND {gp[1]} AND ver = 0;

        -- 4. invalid_interval: empty window (from == to)
        UPDATE dim SET valid_to = valid_from
        WHERE customer_id BETWEEN {ii[0]} AND {ii[1]} AND ver = 1;

        -- 5. current_flag_consistency: flag set on a closed row
        UPDATE dim SET is_current = TRUE
        WHERE customer_id BETWEEN {cf[0]} AND {cf[1]} AND ver = 0;

        -- 6. duplicate_versions (also duplicates the surrogate key)
        INSERT INTO dim
        SELECT * FROM dim
        WHERE customer_id BETWEEN {dv[0]} AND {dv[1]} AND ver = 0;
    """)

    con.execute(f"""
        COPY (SELECT customer_id, customer_sk, valid_from, valid_to, is_current
              FROM dim ORDER BY customer_id, valid_from)
        TO '{dim_path}' (FORMAT PARQUET);
    """)

    # Matching fact table for blast-radius measurement.
    n_facts = n_keys * facts_per_key
    con.execute(f"""
        COPY (
            SELECT 1 + (i % {n_keys}) AS customer_id,
                   DATE '2021-06-01' + CAST(i % 365 AS INTEGER) AS order_date,
                   ROUND(20 + (i % 480), 2) AS amount
            FROM range(0, {n_facts}) t(i)
        ) TO '{fact_path}' (FORMAT PARQUET);
    """)
    con.close()

    log.info("generate.done", extra={
        "dim": dim_path, "fact": fact_path, "keys": n_keys,
        "defect_keys": 6 * b, "facts": n_facts,
    })
    return dim_path, fact_path
