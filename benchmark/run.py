#!/usr/bin/env python3
"""Scaling benchmark for scd2-validator.

The load axis that matters is dimension size (rows). This generates dimensions of
increasing size, validates each (median of 3), and writes results.md with a
Mermaid chart. Run:  python benchmark/run.py
"""

from __future__ import annotations

import gc
import shutil
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from scd2_validator.config import from_dict          # noqa: E402
from scd2_validator.engine import FactSpec, validate  # noqa: E402
from scd2_validator.generate import generate          # noqa: E402

KEY_COUNTS = [30_000, 150_000, 600_000, 1_500_000]

CONTRACT = from_dict({
    "natural_key": "customer_id", "valid_from": "valid_from",
    "valid_to": "valid_to", "surrogate_key": "customer_sk",
    "current_flag": "is_current", "open_sentinel": "9999-12-31",
})


def bench(n_keys: int, workdir: Path) -> dict:
    dim, fact = generate(str(workdir / f"g{n_keys}"), n_keys=n_keys, defect_rate=0.06)
    fs = FactSpec(source=fact, keys=["customer_id"], value_per_row=42.0)
    # warm + measured runs
    runs = []
    rows = keys = 0
    for _ in range(3):
        gc.collect()
        t0 = time.perf_counter()
        r = validate(dim, CONTRACT, fact=fs)
        runs.append(time.perf_counter() - t0)
        rows, keys = r.total_rows, r.total_keys
    runs.sort()
    shutil.rmtree(workdir / f"g{n_keys}", ignore_errors=True)
    return {"keys": keys, "rows": rows, "median_s": round(runs[1], 3),
            "rows_per_s": int(rows / runs[1])}


def main() -> None:
    workdir = Path(tempfile.mkdtemp(prefix="scd2_bench_"))
    try:
        results = [bench(n, workdir) for n in KEY_COUNTS]
    finally:
        shutil.rmtree(workdir, ignore_errors=True)

    out = Path(__file__).resolve().parent / "results.md"
    lines = ["# scd2-validator benchmark", "",
             f"Engine: DuckDB · Python {sys.version.split()[0]} · "
             "median of 3, in-memory, dim+fact validated together.", "",
             "| Keys | Dim rows | Median | Rows/sec |",
             "|-----:|---------:|-------:|---------:|"]
    for r in results:
        lines.append(f"| {r['keys']:,} | {r['rows']:,} | {r['median_s']:.2f}s "
                     f"| {r['rows_per_s']:,} |")
    lines += ["", "```mermaid", "xychart-beta",
              '    title "Validation wall-clock vs dimension size"',
              '    x-axis "Dim rows" [' +
              ", ".join(f'"{r["rows"] // 1000}k"' for r in results) + "]",
              '    y-axis "Seconds (median of 3)" 0 --> ' +
              str(int(max(r["median_s"] for r in results)) + 1),
              "    line [" + ", ".join(f"{r['median_s']}" for r in results) + "]",
              "```", ""]
    out.write_text("\n".join(lines))
    print("\n".join(lines))


if __name__ == "__main__":
    main()
