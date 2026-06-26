import json

from scd2_validator.__main__ import main
from scd2_validator.config import OFF, from_dict, load


def test_contract_downgrades_flag_check_when_no_flag_column():
    c = from_dict({
        "natural_key": "id", "valid_from": "vf", "valid_to": "vt",
        # no current_flag, no surrogate_key
    })
    assert c.checks["current_flag_consistency"] == OFF
    assert c.checks["surrogate_uniqueness"] == OFF


def test_contract_requires_natural_key():
    import pytest
    with pytest.raises(ValueError):
        from_dict({"natural_key": [], "valid_from": "vf", "valid_to": "vt"})


def test_mini_yaml_parser(tmp_path):
    y = tmp_path / "c.yml"
    y.write_text(
        "natural_key: [customer_id]\n"
        "valid_from: valid_from\n"
        "valid_to: valid_to\n"
        "surrogate_key: customer_sk\n"
        "open_sentinel: '9999-12-31'\n"
        "checks:\n"
        "  gaps: off\n"
        "  overlaps: error\n"
    )
    c = load(str(y))
    assert c.natural_key == ["customer_id"]
    assert c.open_sentinel == "9999-12-31"
    assert c.checks["gaps"] == "off"
    assert c.checks["overlaps"] == "error"


def _make_demo(tmp_path):
    from scd2_validator.generate import generate
    return generate(str(tmp_path / "demo"), n_keys=1200, defect_rate=0.06)


def test_cli_validate_fails_on_errors(tmp_path, capsys):
    dim, fact = _make_demo(tmp_path)
    rc = main([
        "validate", dim, "--natural-key", "customer_id",
        "--valid-from", "valid_from", "--valid-to", "valid_to",
        "--surrogate-key", "customer_sk", "--current-flag", "is_current",
        "--open-sentinel", "9999-12-31", "--json",
    ])
    assert rc == 1  # errors present -> CI-gating exit code
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "fail"
    assert payload["broken_keys"] > 0


def test_cli_clean_table_passes(tmp_path, capsys):
    import duckdb
    p = tmp_path / "clean.parquet"
    con = duckdb.connect(":memory:")
    con.execute(
        "COPY (SELECT 1 AS customer_id, DATE '2020-01-01' AS valid_from, "
        "DATE '9999-12-31' AS valid_to) TO '" + str(p) + "' (FORMAT PARQUET)"
    )
    con.close()
    rc = main([
        "validate", str(p), "--natural-key", "customer_id",
        "--valid-from", "valid_from", "--valid-to", "valid_to",
        "--open-sentinel", "9999-12-31",
    ])
    assert rc == 0


def test_cli_bad_contract_exits_2(tmp_path):
    dim, _ = _make_demo(tmp_path)
    # No contract and no key flags -> contract error.
    assert main(["validate", dim]) == 2


def test_cli_emit_sql(tmp_path, capsys):
    rc = main([
        "emit-sql", "--table", "analytics.dim_customer",
        "--natural-key", "customer_id", "--valid-from", "valid_from",
        "--valid-to", "valid_to", "--open-sentinel", "9999-12-31",
    ])
    assert rc == 0
    sql = capsys.readouterr().out
    assert "analytics.dim_customer" in sql
    assert "OVER (PARTITION BY" in sql


def test_emitted_sql_actually_runs(tmp_path):
    """The emitted warehouse SQL must be executable, not just string-correct."""
    import duckdb

    from scd2_validator.config import from_dict
    from scd2_validator.report import emit_sql

    dim, _ = _make_demo(tmp_path)
    con = duckdb.connect(":memory:")
    con.execute(
        f"CREATE TABLE dim_customer AS SELECT * FROM read_parquet('{dim}')"
    )
    contract = from_dict({
        "natural_key": "customer_id", "valid_from": "valid_from",
        "valid_to": "valid_to", "surrogate_key": "customer_sk",
        "current_flag": "is_current", "open_sentinel": "9999-12-31",
    })
    sql = emit_sql(contract, "dim_customer")
    # Run each generated statement; a defective dimension should return offenders.
    total_offenders = 0
    ran = 0
    for chunk in sql.split(";"):
        # Drop leading -- comment lines so each chunk is pure SQL.
        body = "\n".join(
            ln for ln in chunk.splitlines() if not ln.strip().startswith("--")
        ).strip()
        if not body:
            continue
        total_offenders += len(con.execute(body).fetchall())
        ran += 1
    con.close()
    assert ran >= 5              # all enabled checks emitted runnable SQL
    assert total_offenders > 0   # the demo has planted defects


def test_cli_missing_file_exits_3(tmp_path):
    assert main([
        "validate", str(tmp_path / "nope.parquet"),
        "--natural-key", "customer_id", "--valid-from", "valid_from",
        "--valid-to", "valid_to",
    ]) == 3


def test_unknown_check_name_rejected():
    import pytest
    with pytest.raises(ValueError):
        from_dict({
            "natural_key": "id", "valid_from": "vf", "valid_to": "vt",
            "checks": {"ovrlaps": "error"},   # typo
        })
