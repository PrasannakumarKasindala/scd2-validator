# ADR-002: The contract is a reviewable config, not inferred or learned

- **Status:** Accepted
- **Date:** 2025-01
- **Deciders:** Engineering

## Context

The validator needs to know four things that vary by shop: which columns form
the natural key, which are `valid_from`/`valid_to`, which is the surrogate key
and current flag, and how the *open* row encodes its end (a `NULL`, or a sentinel
like `9999-12-31`). It also needs to know which invariants to enforce and at what
severity. We could have discovered these by heuristic ("a column named
`valid_from`...") or learned a model of "normal" history and flagged anomalies.

## Decision

Take the **boring, explicit path**: a small YAML **contract** names the columns,
the open-row convention, and the per-check severity. No inference, no learned
baseline. The contract is a file that lives in the repo and is reviewed like
code.

## Consequences

- **A failed check is explainable in one sentence.** "Key 4471 has two rows
  whose windows overlap" is a fact about the data and the contract, not the
  output of a model someone has to trust. For a tool whose entire job is to be
  believed about data correctness, legibility *is* the feature.
- **No false-positive tuning treadmill.** An anomaly-detection approach would
  flag legitimate-but-unusual histories and need constant threshold-tuning. The
  relational invariants are either violated or not; there is nothing to tune.
- **The contract doubles as documentation.** Checking it in records what "valid"
  means for that dimension — the kind of institutional knowledge that otherwise
  lives only in a senior engineer's head.
- **Severity is policy, and policy belongs in config.** Gaps are often
  intentional (a customer genuinely had no active row for a month), so `gaps`
  defaults to `warn`; overlaps never are, so they're `error`. Teams move the
  dials without touching code.
- **Cost:** the user must write ~8 lines of YAML once. We mitigate the friction
  with CLI flags for ad-hoc runs and by auto-downgrading flag/surrogate checks
  to `off` when those columns aren't declared, so a minimal contract still runs.

## A concrete gotcha this made us handle

YAML 1.1 parses a bare `off` as the boolean `False`, so `gaps: off` in a
contract arrives as `False`, not the string. Because the contract is real config
that real users edit, we normalize severity values (`off`/`no`/`false` → OFF)
rather than emitting a baffling "invalid severity: False" error. An inferred
config would never have surfaced this; an explicit one forces us to treat the
user's file as a first-class, human-edited interface — which is the point.
