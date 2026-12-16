import copy
import re

import duckdb
import pytest

from ueba.common.config import load_config
from ueba.common.pseudo import Pseudonymizer
from ueba.ingest.parquet import run

KEY = b"test-key-0123456789abcdef"
RAW_TOKENS = [
    "AAA0001", "BBB0002", "PC-1111", "PC-2222", "Dean.Flynn@dtaa.com", "Dean.Flynn", "outsider@gmail.com",
    "Jane Q Public", "John Boss", "/secret/path", "report.htm", "SECRETCONTENTWORD", "private_plan.doc",
]


def _write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


@pytest.fixture
def raw_and_cfg(tmp_path):
    raw = tmp_path / "raw"
    _write(raw / "logon.csv",
           "id,date,user,pc,activity\n"
           "{L1},01/02/2010 07:00:00,AAA0001,PC-1111,Logon\n"
           "{L2},01/02/2010 17:00:00,AAA0001,PC-1111,Logoff\n"
           "{L3},02/03/2010 23:30:00,BBB0002,PC-2222,Logon\n")
    _write(raw / "device.csv",
           "id,date,user,pc,activity\n{D1},01/02/2010 08:00:00,AAA0001,PC-1111,Connect\n"
           "{D2},01/02/2010 08:30:00,AAA0001,PC-1111,Disconnect\n")
    _write(raw / "file.csv",
           "id,date,user,pc,filename,content\n"
           "{F1},01/02/2010 08:10:00,AAA0001,PC-1111,private_plan.doc,SECRETCONTENTWORD more words\n")
    _write(raw / "email.csv",
           "id,date,user,pc,to,cc,bcc,from,size,attachments,content\n"
           "{E1},01/02/2010 09:00:00,AAA0001,PC-1111,Dean.Flynn@dtaa.com;outsider@gmail.com,,,"
           "Jane.Public@dtaa.com,1234,2,SECRETCONTENTWORD body\n")
    _write(raw / "http.csv",
           "id,date,user,pc,url,content\n"
           "{H1},02/03/2010 10:00:00,BBB0002,PC-2222,http://www.example.com/secret/path/report.htm,SECRETCONTENTWORD\n")
    for snap in ("2009-12", "2010-01"):
        _write(raw / "LDAP" / f"{snap}.csv",
               "employee_name,user_id,email,role,business_unit,functional_unit,department,team,supervisor\n"
               "Jane Q Public,AAA0001,Jane.Public@dtaa.com,Clerk,1,2 - X,3 - Y,4 - Z,John Boss\n"
               "John Boss,BBB0002,Dean.Flynn@dtaa.com,Manager,1,2 - X,3 - Y,4 - Z,Nobody Known\n")
    cfg = copy.deepcopy(load_config())
    cfg["paths"].update({"raw": str(raw), "parquet": str(tmp_path / "parquet"),
                         "tmp": str(tmp_path / "tmp"), "reports": str(tmp_path / "reports")})
    cfg["duckdb"].update({"memory": "512MB", "threads": 1})
    return cfg


def test_pseudonym_is_deterministic_keyed_and_16_hex():
    a, b = Pseudonymizer(KEY), Pseudonymizer(KEY)
    assert a.pseudo("AAA0001") == b.pseudo("AAA0001")
    assert re.fullmatch(r"[0-9a-f]{16}", a.pseudo("AAA0001"))
    assert a.pseudo("AAA0001") != Pseudonymizer(b"another-key-0123456789").pseudo("AAA0001")
    assert a.pseudo("AAA0001") != a.pseudo("BBB0002")


def test_address_internal_hashed_external_domain_only():
    p = Pseudonymizer(KEY)
    assert p.addr("Dean.Flynn@dtaa.com").startswith("u:") and "Dean" not in p.addr("Dean.Flynn@dtaa.com")
    assert p.addr(" Dean.Flynn@DTAA.com ") == p.addr("dean.flynn@dtaa.com")
    assert p.addr("outsider@gmail.com") == "d:gmail.com"
    assert p.addr("") is None


def test_output_contains_no_raw_identifiers_and_row_counts_match(raw_and_cfg):
    cfg = raw_and_cfg
    assert run(cfg, KEY) is True
    out = cfg["paths"]["parquet"]
    con = duckdb.connect()
    tables = {
        "events": f"SELECT * FROM read_parquet('{out}/events/*/*.parquet', hive_partitioning=true)",
        "ldap": f"SELECT * FROM read_parquet('{out}/ldap.parquet')",
    }
    for name, sql in tables.items():
        cur = con.execute(sql)
        cols = [d[0] for d in cur.description]
        assert not {"content", "url", "user", "pc", "employee_name", "supervisor", "email"} & set(cols)
        text = "\n".join(str(v) for row in cur.fetchall() for v in row)
        for tok in RAW_TOKENS:
            assert tok.lower() not in text.lower(), f"{tok!r} leaked into {name}"
    n, months = con.execute(
        f"SELECT count(*), count(DISTINCT month) FROM read_parquet('{out}/events/*/*.parquet', hive_partitioning=true)"
    ).fetchone()
    assert n == 8 and months == 2
    details = con.execute(
        f"SELECT details FROM read_parquet('{out}/events/*/*.parquet', hive_partitioning=true) "
        f"WHERE channel = 'http'").fetchone()[0]
    assert "example.com" in details and "secret" not in details
