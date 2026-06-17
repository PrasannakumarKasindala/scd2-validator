import duckdb

from scd2_validator.config import from_dict
from scd2_validator.engine import FactSpec, validate


def write_dim(path, rows):
    """rows: list of (customer_id, customer_sk, valid_from, valid_to, is_current)."""
    con = duckdb.connect(":memory:")
    con.execute(
        "CREATE TABLE d(customer_id INT, customer_sk BIGINT, "
        "valid_from DATE, valid_to DATE, is_current BOOLEAN)"
    )
    con.executemany("INSERT INTO d VALUES (?,?,?,?,?)", rows)
    con.execute(f"COPY d TO '{path}' (FORMAT PARQUET)")
    con.close()


def contract(**over):
    base = dict(
        natural_key=["customer_id"], valid_from="valid_from", valid_to="valid_to",
        surrogate_key="customer_sk", current_flag="is_current",
        open_sentinel="9999-12-31",
    )
    base.update(over)
    return from_dict(base)


def result_for(path, **over):
    return validate(str(path), contract(**over))


def named(result, name):
    return next(r for r in result.results if r.name == name)


def test_clean_history_passes(tmp_path):
    p = tmp_path / "d.parquet"
    write_dim(p, [
        (1, 1, "2020-01-01", "2020-06-01", False),
        (1, 2, "2020-06-01", "9999-12-31", True),
    ])
    r = result_for(p)
    assert r.ok
    assert r.broken_keys == 0
    assert r.trust_score == 100.0


def test_overlap_detected(tmp_path):
    p = tmp_path / "d.parquet"
    write_dim(p, [
        (1, 1, "2020-01-01", "2020-07-01", False),   # ends after next starts
        (1, 2, "2020-06-01", "9999-12-31", True),
    ])
    r = result_for(p)
    assert named(r, "overlaps").affected_units == 1
    assert not r.ok


def test_gap_is_warn_not_error(tmp_path):
    p = tmp_path / "d.parquet"
    write_dim(p, [
        (1, 1, "2020-01-01", "2020-05-01", False),   # hole before next starts
        (1, 2, "2020-06-01", "9999-12-31", True),
    ])
    r = result_for(p)
    assert named(r, "gaps").affected_units == 1
    assert r.ok                # gaps are warn-level
    assert r.broken_keys == 0  # warn does not make a key "broken"


def test_multiple_current(tmp_path):
    p = tmp_path / "d.parquet"
    write_dim(p, [
        (1, 1, "2020-01-01", "9999-12-31", True),
        (1, 2, "2020-06-01", "9999-12-31", True),
    ])
    r = result_for(p)
    assert named(r, "multiple_current").affected_units == 1


def test_invalid_interval(tmp_path):
    p = tmp_path / "d.parquet"
    write_dim(p, [
        (1, 1, "2020-06-01", "2020-01-01", False),   # from > to
        (1, 2, "2020-06-01", "9999-12-31", True),
    ])
    r = result_for(p)
    assert named(r, "invalid_interval").affected_units == 1


def test_current_flag_consistency(tmp_path):
    p = tmp_path / "d.parquet"
    write_dim(p, [
        (1, 1, "2020-01-01", "2020-06-01", True),    # flag true but closed
        (1, 2, "2020-06-01", "9999-12-31", True),
    ])
    r = result_for(p)
    assert named(r, "current_flag_consistency").affected_units == 1


def test_duplicate_and_surrogate(tmp_path):
    p = tmp_path / "d.parquet"
    write_dim(p, [
        (1, 1, "2020-01-01", "9999-12-31", True),
        (1, 1, "2020-01-01", "9999-12-31", True),    # dup version + dup sk
    ])
    r = result_for(p)
    assert named(r, "duplicate_versions").affected_units == 1
    assert named(r, "surrogate_uniqueness").affected_units == 1


def test_null_sentinel_convention(tmp_path):
    p = tmp_path / "d.parquet"
    write_dim(p, [
        (1, 1, "2020-01-01", "2020-06-01", False),
        (1, 2, "2020-06-01", None, True),            # open row uses NULL
    ])
    r = result_for(p, open_sentinel="NULL")
    assert r.ok


def test_blast_radius_counts_fact_rows(tmp_path):
    dim = tmp_path / "d.parquet"
    fact = tmp_path / "f.parquet"
    write_dim(dim, [
        (1, 1, "2020-01-01", "2020-07-01", False),   # key 1 is broken (overlap)
        (1, 2, "2020-06-01", "9999-12-31", True),
        (2, 3, "2020-01-01", "9999-12-31", True),    # key 2 clean
    ])
    con = duckdb.connect(":memory:")
    con.execute("CREATE TABLE f(customer_id INT, amount DOUBLE)")
    con.executemany("INSERT INTO f VALUES (?,?)",
                    [(1, 10.0), (1, 10.0), (2, 10.0)])
    con.execute(f"COPY f TO '{fact}' (FORMAT PARQUET)")
    con.close()

    fs = FactSpec(source=str(fact), keys=["customer_id"], value_per_row=10.0)
    r = validate(str(dim), contract(), fact=fs)
    assert r.affected_fact_rows == 2      # the two rows for broken key 1
    assert r.total_fact_rows == 3
