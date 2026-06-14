"""``scd2-validate`` CLI.

Exit codes: 0 = pass, 1 = validation errors found (for CI gating), 2 = bad
input/contract, 3 = engine/read error.
"""

from __future__ import annotations

import argparse
import sys

from . import __version__
from . import config as config_mod
from .cost import assess
from .engine import FactSpec, validate
from .logging_setup import get_logger
from .report import emit_sql, render_json, render_text

log = get_logger()


def _load_contract(args) -> config_mod.Contract:
    if args.contract:
        return config_mod.load(args.contract)
    # Build from flags when no contract file is given.
    if not (args.natural_key and args.valid_from and args.valid_to):
        raise ValueError(
            "provide --contract, or --natural-key/--valid-from/--valid-to"
        )
    return config_mod.from_dict({
        "natural_key": args.natural_key,
        "valid_from": args.valid_from,
        "valid_to": args.valid_to,
        "surrogate_key": args.surrogate_key,
        "current_flag": args.current_flag,
        "open_sentinel": args.open_sentinel,
    })


def _cmd_validate(args) -> int:
    contract = _load_contract(args)
    fact = None
    if args.fact:
        fact = FactSpec(
            source=args.fact,
            keys=args.fact_key or contract.natural_key,
            value_per_row=args.value_per_row,
        )
    result = validate(args.source, contract, fact=fact)
    blast = assess(result, fact=fact)

    if args.json:
        print(render_json(result, blast))
    else:
        print(render_text(result, blast))

    # Exit 1 on any error-severity violation so CI can gate on it.
    return 0 if result.ok else 1


def _cmd_emit_sql(args) -> int:
    contract = _load_contract(args)
    print(emit_sql(contract, args.table))
    return 0


def _cmd_generate(args) -> int:
    from .generate import generate
    dim, fact = generate(
        args.out_dir, n_keys=args.keys, defect_rate=args.defect_rate,
        facts_per_key=args.facts_per_key, seed=args.seed,
    )
    print(f"wrote {dim}\nwrote {fact}")
    return 0


def _add_contract_flags(p: argparse.ArgumentParser) -> None:
    g = p.add_argument_group("contract (use --contract FILE, or these flags)")
    g.add_argument("--contract", help="path to a YAML contract")
    g.add_argument("--natural-key", nargs="+", help="natural/business key column(s)")
    g.add_argument("--valid-from")
    g.add_argument("--valid-to")
    g.add_argument("--surrogate-key")
    g.add_argument("--current-flag")
    g.add_argument("--open-sentinel", default="NULL",
                   help="valid_to value for the open row: 'NULL' or e.g. 9999-12-31")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="scd2-validate",
        description="Validate SCD Type 2 dimension history. Read-only.",
    )
    p.add_argument("--version", action="version", version=f"scd2-validator {__version__}")
    sub = p.add_subparsers(dest="command", required=True)

    v = sub.add_parser("validate", help="validate a dimension (parquet/csv/table)")
    v.add_argument("source", help="path to parquet/csv, or a table name")
    v.add_argument("--json", action="store_true")
    v.add_argument("--fact", help="fact table to measure blast radius against")
    v.add_argument("--fact-key", nargs="+", help="fact key column(s) aligning to natural key")
    v.add_argument("--value-per-row", type=float, help="$ per affected fact row")
    _add_contract_flags(v)
    v.set_defaults(func=_cmd_validate)

    e = sub.add_parser("emit-sql", help="print warehouse validation SQL")
    e.add_argument("--table", required=True, help="fully-qualified table name")
    _add_contract_flags(e)
    e.set_defaults(func=_cmd_emit_sql)

    g = sub.add_parser("generate", help="generate a synthetic dimension + fact")
    g.add_argument("out_dir")
    g.add_argument("--keys", type=int, default=100_000)
    g.add_argument("--defect-rate", type=float, default=0.06)
    g.add_argument("--facts-per-key", type=int, default=10)
    g.add_argument("--seed", type=int, default=7)
    g.set_defaults(func=_cmd_generate)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except (ValueError, KeyError) as e:
        log.error("contract.invalid", extra={"detail": str(e)})
        print(f"error: {e}", file=sys.stderr)
        return 2
    except FileNotFoundError as e:
        log.error("input.not_found", extra={"detail": str(e)})
        print(f"error: {e}", file=sys.stderr)
        return 3
    except Exception as e:  # engine/IO errors surface cleanly, not as a traceback
        log.error("engine.error", extra={"detail": str(e)})
        print(f"error: {e}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
