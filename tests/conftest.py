import duckdb
import pytest


@pytest.fixture
def synthetic_events():
    """Tiny in-memory events table: 3 users, 5 days, deterministic."""
    con = duckdb.connect(":memory:")
    con.execute('CREATE TABLE ev ("user" VARCHAR, ts TIMESTAMP)')
    con.execute(
        """INSERT INTO ev
        SELECT u, TIMESTAMP '2010-03-01 00:00:00' + INTERVAL (d * 24 + h) HOUR
        FROM (VALUES ('U1'), ('U2'), ('U3')) t(u),
             range(0, 5) days(d), (VALUES (8), (9), (13), (22)) hrs(h)"""
    )
    return con
