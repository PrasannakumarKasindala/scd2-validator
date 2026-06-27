# scd2-validator

**Find the broken history in your Slowly-Changing-Dimension before your dashboards report it as fact.** `scd2-validator` reads an SCD Type 2 dimension, checks the seven temporal-integrity invariants that every as-of join silently depends on, and tells you — in keys, rows, and dollars — how much of your historical reporting is sitting on corrupted history. Read-only. It never touches the table.

![python](https://img.shields.io/badge/python-3.10%2B-blue)
![engine](https://img.shields.io/badge/engine-DuckDB-yellow)
![tests](https://img.shields.io/badge/tests-19%20passing-brightgreen)
![coverage](https://img.shields.io/badge/coverage-89%25-brightgreen)
![license](https://img.shields.io/badge/license-Apache--2.0-lightgrey)

> A dimension with overlapping validity windows doesn't throw an error. It returns *two* rows for a point-in-time join, or the wrong one, and your Q3 revenue-by-segment quietly shifts. This tool makes that failure loud, countable, and priced — the same way a linter makes a syntax error loud.

## The 10-second version

- **What:** validates SCD2 history for overlaps, gaps, multiple "current" rows, bad intervals, flag drift, and duplicate versions/keys — then measures the blast radius against your fact tables.
- **How:** every invariant is a DuckDB window-function query, so it runs as a **local CI gate** on a Parquet/CSV export *and* emits the **identical SQL** to run in your warehouse. One source of truth, two places to run it.
- **Proof:** validates a **5.3-million-row dimension in ~5 seconds** (~1.1M rows/sec), single process, bounded memory. Zero external infrastructure.

## Architecture

```mermaid
flowchart LR
    C[contract.yml<br/>columns + severities] --> E
    D[(dimension<br/>parquet / csv / table)] --> E[DuckDB engine<br/>read-only view]
    E --> K[7 invariant checks<br/>window-function SQL]
    K --> B[blast radius<br/>keys - fact rows - $]
    F[(fact table<br/>optional)] --> B
    B --> R{report}
    R --> T[human table]
    R --> J[JSON for CI]
    R --> S[warehouse SQL<br/>emit-sql]
```

## Executive summary — why this matters in dollars

An SCD2 dimension is the backbone of every "what was true *at the time*" question: what plan was this customer on when they churned, which region owned this account when the deal closed. Those questions are answered by an **as-of join** between a fact table and the dimension on `natural_key` where the fact's timestamp falls in `[valid_from, valid_to)`. If a key's windows **overlap**, that join matches two dimension versions; if they **gap**, it matches none. Either way the metric is wrong, and nothing errors.

Run against a 1.5-million-key dimension (5.3M rows) with a realistic 6% defect rate, joined to a 15-million-row fact table at \$42 of measured value per row:

| Measure | Value |
|---|---|
| Broken natural keys | **75,000 of 1,500,000 (5.0%)** |
| Dimension trust score | **95.0 / 100** |
| Fact rows resolving to broken history | **750,000 of 15,000,000 (5.0%)** |
| Business measurement sitting on a broken join | **\$31,500,000** |
| Time to find all of it | **5.03 s** |

That \$31.5M isn't "money lost" — it's the amount of reporting whose historical attribution can't be trusted until the history is fixed. Putting a number on it is what turns "we should clean up the customer dim someday" into a scheduled ticket.

## Try it in two minutes

```bash
git clone https://github.com/PrasannakumarKasindala/scd2-validator
cd scd2-validator
pip install -e ".[dev]"        # Python 3.10+; installs DuckDB + PyYAML

# 1. Validate the committed example against its contract (this FAILS on purpose)
scd2-validate validate examples/dim_customer.parquet \
  --contract examples/contract.yml \
  --fact examples/fact_orders.parquet --fact-key customer_id --value-per-row 42

# 2. Generate a fresh defective dimension at any scale and validate it
scd2-validate generate /tmp/demo --keys 200000 --defect-rate 0.06
scd2-validate validate /tmp/demo/dim_customer.parquet --contract examples/contract.yml

# 3. Get the SAME checks as SQL to run in your warehouse (nothing leaves it)
scd2-validate emit-sql --contract examples/contract.yml --table analytics.dim_customer
```

Or run it as a pipeline gate with no Python at all: `docker compose up` generates a dimension and exits non-zero if its history is broken.

## The seven invariants

| Check | Severity | What a violation means downstream |
|---|---|---|
| `invalid_interval` | error | `valid_from >= valid_to`: an empty/reversed window a join can never land in. |
| `overlaps` | error | Two versions cover the same instant → as-of join returns the wrong (or duplicate) row. |
| `multiple_current` | error | More than one open row per key → "the current value" is ambiguous. |
| `current_flag_consistency` | error | `is_current` disagrees with `valid_to` → flag-based filters and window logic diverge. |
| `surrogate_uniqueness` | error | A surrogate key repeats → fact foreign keys point at two rows. |
| `duplicate_versions` | error | Same `(key, valid_from)` twice → double-counted history. |
| `gaps` | **warn** | A hole between versions → as-of join finds no row. Often intentional, so warned not failed. |

Severities are policy, set per-dimension in the contract (see [ADR-002](docs/ADR-002-config-as-contract.md)).

## How the hard check works

Overlap detection is the crux. Per key, order the versions by `valid_from` and look ahead one row; the current (open) row's end is treated as +infinity so it's never wrongly flagged:

```sql
WITH ordered AS (
  SELECT customer_id, valid_from, valid_to,
         LEAD(valid_from) OVER (PARTITION BY customer_id ORDER BY valid_from) AS next_from
  FROM dim
)
SELECT customer_id, COUNT(*) AS n
FROM ordered
WHERE next_from IS NOT NULL
  AND (valid_to IS NULL OR valid_to > next_from)   -- NULL = open = +infinity
GROUP BY customer_id;
```

The same shape (with a different predicate) finds gaps. `emit-sql` prints exactly this against your table name.

## Tech stack — and why each piece

| Choice | Why |
|---|---|
| **DuckDB** | SCD2 validation *is* grouped window functions; an embedded columnar engine runs them fast with bounded memory, and the same SQL ports to the warehouse. See [ADR-001](docs/ADR-001-validate-in-engine.md). |
| **SQL-defined checks** | Each invariant is one query, so the tool is both a local gate and a warehouse-SQL generator from a single definition. |
| **YAML contract** | Column mapping + severities live in a reviewed file, not code or a learned model. Explainable by construction. See [ADR-002](docs/ADR-002-config-as-contract.md). |
| **Zero-config core** | `duckdb` is the only required dependency; PyYAML is optional (a mini-parser covers the flat contract). No server, no pandas, no pyarrow. |
| **Structured JSON logs** | One JSON object per line to stderr; report goes to stdout, so `... --json > out.json` stays clean and pipeable. |

## The hardest problems (and the wrong turns I took)

**1. DuckDB doesn't add days the way you'd guess.** Generating test histories, I wrote the obvious `DATE '2020-01-01' + (ver * 90)` to space versions 90 days apart. It failed with `No function matches +(DATE, BIGINT)`. DuckDB has `DATE + INTEGER` (add days) but *not* `DATE + BIGINT`, and `ver` — coming out of `UNNEST(range(...))` — is a BIGINT. The fix is a one-token cast, `DATE '2020-01-01' + CAST(ver * 90 AS INTEGER)`, but finding it meant reproducing the expression in isolation rather than trusting that "date plus integer obviously works." The lesson that stuck: *type inference at the edges of an engine is where synthetic-data generators break, and the only cure is to bisect the expression, not the pipeline.*

**2. `off` is not "off" in YAML.** The contract lets you disable a check with `gaps: off`. My unit tests passed with the built-in mini-parser (which returns the string `"off"`) but the moment PyYAML was installed the *same contract* raised `invalid severity: False`. YAML 1.1 coerces bare `off/on/no/yes` to booleans, so `gaps: off` silently became `gaps: False`. Two parsers, two behaviors, from one config line. Rather than tell users to quote every `off`, I normalized severities so `off`/`no`/`false` all mean OFF regardless of parser. It's a small fix with a big lesson: *the moment a config file has two possible parsers, their disagreements become your bugs* — so normalize user input at the boundary and pin it with a test that runs under the real parser.

## Performance under load

Measured on this repo's benchmark (`python benchmark/run.py`), median of 3, dimension + fact validated together:

| Keys | Dim rows | Median | Rows/sec |
|-----:|---------:|-------:|---------:|
| 30,000 | 106,200 | 0.11s | 933,167 |
| 150,000 | 531,000 | 0.45s | 1,179,944 |
| 600,000 | 2,124,000 | 1.90s | 1,116,706 |
| 1,500,000 | 5,310,000 | 5.00s | 1,061,524 |

```mermaid
xychart-beta
    title "Validation wall-clock vs dimension size"
    x-axis "Dim rows" ["106k", "531k", "2124k", "5310k"]
    y-axis "Seconds (median of 3)" 0 --> 6
    line [0.114, 0.45, 1.902, 5.002]
```

Throughput is flat (~1.1M rows/sec) across a 50× size range — the work is grouped window scans, which DuckDB keeps close to linear. This is **batch** throughput (validate a dimension in a pipeline step), not a request-per-second service; it's meant to run as a CI gate or a scheduled check, where 5 seconds for 5 million rows is comfortably inside a build.

## Security & compliance

- **Read-only, by construction.** The dimension is registered as a DuckDB *view*; the check SQL is `SELECT`-only. CI greps `checks.py`/`engine.py` to assert no `INSERT/UPDATE/DELETE` against `dim`. The only component that writes is the synthetic `generate` command, which touches only its own output directory.
- **Data can stay in the warehouse.** `emit-sql` produces the checks to run *in* Snowflake/Postgres/Redshift, so for regulated data nothing has to be exported to run the validation.
- **No secrets in the tool.** File mode reads local paths. Warehouse execution is your connection, your credentials, sourced from your environment/secrets manager — the tool never stores or logs them.
- **Values are read but never emitted.** Reports contain counts and a handful of offending *keys* for triage, not row contents; they won't leak PII into a CI log.

## Failure modes

| Situation | What it does |
|---|---|
| History is clean | Prints `PASS`, exits **0**. |
| Error-severity violations found | Prints the failing checks + sample keys, exits **1** — the CI gate trips. |
| Contract missing a column, or no key flags given | Raises a clear `ValueError`, logs `contract.invalid`, exits **2**. |
| Source file not found | Logs `input.not_found`, exits **3**. |
| Engine/read error (bad Parquet, unreadable table) | Surfaces the cause on stderr, logs `engine.error`, exits **3** — never a raw traceback. |
| Flag/surrogate column not declared | Those checks auto-downgrade to `off` rather than crash; the rest still run. |

The exit codes are the contract with your scheduler: **0** pass, **1** data is broken, **2** you configured it wrong, **3** it couldn't read the data. `1` and `2/3` are deliberately distinct so a pipeline can tell "the dimension is bad" from "the job is misconfigured."

## What I deliberately left out

- **Native warehouse execution.** Today it validates files/exports and *emits* warehouse SQL; it doesn't yet connect and run there itself. That's a backend behind the existing check definitions ([ADR-001](docs/ADR-001-validate-in-engine.md)), deferred so the tool stays zero-infrastructure and CI-runnable.
- **Auto-repair.** It reports and prices broken history; it will not rewrite your dimension. Fixing SCD2 history is a judgment call about *which* version was correct — not something a validator should guess.
- **Bi-temporal dimensions.** Only the single `[valid_from, valid_to)` timeline is modeled, not a separate system-time axis. Additive when needed.
- **Iceberg/Hive metadata-native reads.** File and query-engine sources cover the common cases; format-native readers can slot in behind the same engine boundary.

## Design decisions (ADRs)

- [ADR-001 — Validate in a query engine (DuckDB), not row-by-row in Python](docs/ADR-001-validate-in-engine.md)
- [ADR-002 — The contract is a reviewable config, not inferred or learned](docs/ADR-002-config-as-contract.md)

## License

Apache-2.0.
