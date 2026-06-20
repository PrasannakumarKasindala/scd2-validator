# ADR-001: Validate in a query engine (DuckDB), not row-by-row in Python

- **Status:** Accepted
- **Date:** 2025-01
- **Deciders:** Engineering

## Context

Every SCD2 invariant is a statement about *groups ordered in time*: within a
natural key, ordered by `valid_from`, do the `[valid_from, valid_to)` windows
overlap, gap, or double up on "current"? There were three ways to compute that:

1. **Pull rows into Python** and walk each key's sorted history with a loop.
2. **pandas**: group-by + shifted columns in a dataframe.
3. **A SQL engine**: `LEAD()`/`LAG()` window functions over the whole table.

## Decision

**Run the checks as SQL in DuckDB.** DuckDB is embedded (no server), reads
Parquet/CSV natively, and executes the window functions over columnar data.

## Consequences

### Why not the Python loop (option 1)

It forces the entire table through the interpreter and holds each key's rows in
memory. On a 5-million-row dimension that is the difference between a 5-second
run and a multi-minute one, and it puts the correctness of the overlap logic in
hand-written pointer-walking code instead of a `LEAD()` the database has tested
for decades. The benchmark bears this out: DuckDB validates 5.3M rows in ~5s at
~1.1M rows/sec, single process, bounded memory.

### Why not pandas (option 2)

pandas would work but drags in a heavy dependency, materializes intermediate
frames, and still can't do the one thing that matters most here (below). DuckDB
reads the Parquet directly with no pandas/pyarrow in the dependency tree.

### The decisive reason: the checks are portable to the warehouse

Because the invariants are *already SQL*, `scd2-validate emit-sql` prints the
exact same queries against a live Snowflake/Postgres/Redshift table. A team can
run the validation where the data already lives — no extract, no data leaving
the warehouse, no separate compute. A Python/pandas implementation would trap
the logic inside the tool; the SQL implementation lets the tool be a *local
CI gate* and a *warehouse query generator* from one source of truth. That dual
use is the product, and it falls out of choosing the engine over the loop.

### The cost we accept

- **A real dependency.** DuckDB is one well-known, embedded, zero-config
  package — a very different cost from a client/server database. We judged that
  worth it; the local core is still `pip install` and go.
- **SQL, not Python, is where bugs hide.** Mitigated by pinning every invariant
  with an isolated unit-test fixture (`tests/test_checks.py`), so a regression
  in the generated SQL fails a specific, named test.

## The pivot we did not make

We considered writing a warehouse-native mode first (connect to Snowflake, run
the checks there). We deferred it: the file/DuckDB mode is what makes the tool
runnable in CI and in this repo with zero infrastructure, and `emit-sql` already
delivers the warehouse path without shipping database drivers. Native warehouse
execution is an additive backend behind the same check definitions when it earns
its keep.
