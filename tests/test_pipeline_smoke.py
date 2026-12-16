import copy

import duckdb

from fixtures import make_events, to_duckdb
from ueba.common.config import load_config
from ueba.features.run import run


def test_pipeline_end_to_end_on_synthetic_events(tmp_path):
    cfg = copy.deepcopy(load_config())
    cfg["features"]["shared_pc_min_users"] = 4
    cfg["paths"]["tmp"] = str(tmp_path / "tmp")
    cfg["duckdb"].update({"memory": "1GB", "threads": 2})
    src = to_duckdb(make_events())
    ev_dir = tmp_path / "events"
    src.execute(f"COPY (SELECT * FROM events) TO '{ev_dir}' (FORMAT parquet, PARTITION_BY (month))")
    users = [f"u{i}" for i in range(8)]
    ldap = tmp_path / "ldap.parquet"
    c = duckdb.connect()
    c.execute("CREATE TABLE l (snapshot VARCHAR, user_pseudonym VARCHAR, role VARCHAR, functional_unit VARCHAR, "
              "department VARCHAR, team VARCHAR)")
    for snap in ("2010-02", "2010-03", "2010-04"):
        c.executemany("INSERT INTO l VALUES (?,?,?,?,?,?)", [(snap, u, "R", "F", "D", "T") for u in users])
    c.execute(f"COPY l TO '{ldap}' (FORMAT parquet)")
    out = tmp_path / "out"
    cov = run(cfg, str(ev_dir / "*" / "*.parquet"), str(ldap), out)
    q = duckdb.connect()
    n_h = q.execute(f"SELECT count(*) FROM read_parquet('{out}/hourly/*/*.parquet', hive_partitioning=true)").fetchone()[0]
    n_b = q.execute(f"SELECT count(*) FROM read_parquet('{out}/baselines/*/*.parquet', hive_partitioning=true)").fetchone()[0]
    assert n_h == n_b > 5000                                  # one baseline row per grid hour
    ev = q.execute(f"SELECT rule_id, n, points, base_points, confidence FROM read_parquet('{out}/evidence.parquet')").fetchall()
    assert ev and all(abs(p - b * c_ / n) < 1e-9 for _, n, p, b, c_ in ev)
    assert {r[0] for r in ev} <= {1, 2, 3, 4, 5, 7, 9}
    assert cov["users"] == 8
