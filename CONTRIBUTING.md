# Contributing to scd2-validator

Thanks for looking under the hood. This document describes how the project is
built and the conventions its history follows, so a change you make looks like
it belongs.

## The one non-negotiable

**scd2-validator is read-only.** It registers the dimension as a DuckDB *view*
and only ever `SELECT`s from it — it never repairs, rewrites, or mutates the
data it validates. The single component that writes is the synthetic `generate`
command, which touches only its own output directory. CI asserts that no
`INSERT`/`UPDATE`/`DELETE` targets the `dim` view; a change that violates this
will not merge. Auto-repair is intentionally out of scope (see the README) —
fixing SCD2 history is a judgment call a validator should not make.

## Development setup

```bash
python -m pip install -e ".[dev]"    # Python 3.10+; installs DuckDB + toolchain
ruff check src tests                  # lint (must be clean)
pytest -q                             # tests (must pass)
pytest --cov=scd2_validator --cov-report=term
```

DuckDB is the only required dependency; PyYAML is optional (a built-in
mini-parser covers the flat contract). New required dependencies need a reason
in a PR — the value of this tool is that it runs anywhere with no infrastructure.

## Adding or changing a check

Each invariant lives in `checks.py` as a parametrized DuckDB SQL builder and is
reused verbatim by `emit-sql` for warehouse execution. When you add a check:

1. Add its SQL builder in `checks.py` and a default severity in `config.py`.
2. Add an **isolated** fixture test in `tests/test_checks.py` that plants exactly
   that defect and asserts the count — the checks are SQL, and SQL is where bugs
   hide, so every invariant must have a test that fails if the query drifts.
3. If the emitted SQL shape changes, keep `test_emitted_sql_actually_runs`
   passing — it executes the generated SQL against DuckDB to prove it's valid,
   not just string-correct.

## Commit conventions

History follows [Conventional Commits](https://www.conventionalcommits.org):

```
<type>(<scope>): <imperative subject, <=70 chars, no trailing period>

<why the change exists — the reasoning a reviewer wants, wrapped at ~72 cols>
```

**Types used here:** `feat`, `fix`, `perf`, `refactor`, `test`, `docs`, `build`,
`ci`, `chore`.

**Scopes:** `config`, `checks`, `engine`, `cost`, `report`, `cli`, `generate`,
`benchmark`. Omit for repo-wide changes.

**Body** explains *why*, and for a non-obvious fix, how it was diagnosed. A good
example from this repo's history:

```
fix(config): normalize severities so YAML 'off' isn't False

Tests passed under the built-in mini-parser (which returns the string
'off') but the same contract raised 'invalid severity: False' once PyYAML
was installed: YAML 1.1 coerces bare off/on/no/yes to booleans ...
```

Keep each commit a single logical change that builds and tests green on its own.

## Pull requests

- Rebase onto `main`; keep history linear and readable.
- Run `ruff check` and `pytest` before pushing.
- Reference the ADRs in `docs/` if your change revisits a recorded decision.
