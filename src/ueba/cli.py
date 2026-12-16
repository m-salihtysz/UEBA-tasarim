import click

from ueba.common.config import load_config


@click.group()
def main() -> None:
    """UEBA + SOAR command line."""


@main.command()
@click.option("--report-only", is_flag=True, help="Rebuild the report from existing CSVs.")
def discover(report_only: bool) -> None:
    """Faz 0 data discovery (streams through DuckDB, writes reports/faz0)."""
    cfg = load_config()
    if report_only:
        from ueba.evaluation.faz0 import run_answers_analysis, write_report
        run_answers_analysis(cfg)
        write_report(cfg)
        return
    from ueba.evaluation.faz0 import run_answers_analysis, write_report
    from ueba.ingest.discover import run
    run(cfg)
    run_answers_analysis(cfg)
    write_report(cfg)


@main.command()
def sample() -> None:
    """Build data/sample (~30 users, 5 insiders, full period, content blanked)."""
    from ueba.evaluation.faz0 import build_sample
    build_sample(load_config())


@main.command()
@click.option("--no-verify", is_flag=True)
def ingest(no_verify: bool) -> None:
    """Faz 1: raw CSV -> pseudonymized monthly Parquet (data/parquet)."""
    from ueba.common.pseudo import load_key
    from ueba.ingest.parquet import run
    cfg = load_config()
    if not run(cfg, load_key(cfg), do_verify=not no_verify):
        raise SystemExit(1)


@main.command("domains-draft")
def domains_draft() -> None:
    """Write draft categories into reports/faz0 (needs the Faz 0 DuckDB file)."""
    from ueba.ingest.domain_draft import run
    run(load_config())


@main.command()
@click.option("--events", default=None, help="events parquet dir (default data/parquet/events)")
@click.option("--ldap", default=None)
@click.option("--out", default=None, help="output dir (default data/features)")
def features(events: str | None, ldap: str | None, out: str | None) -> None:
    """Faz 2: hourly features, user/peer baselines, rule evidence."""
    from pathlib import Path

    from ueba.common.config import path_of
    from ueba.features.run import run
    cfg = load_config()
    pq = Path(events) if events else path_of(cfg, "parquet") / "events"
    ldap_f = ldap or str(path_of(cfg, "parquet") / "ldap.parquet")
    out_d = Path(out) if out else path_of(cfg, "features")
    run(cfg, str(pq / "*" / "*.parquet"), ldap_f, out_d, db_file=path_of(cfg, "tmp") / "features.duckdb")


@main.command("tune-floors")
@click.option("--write", is_flag=True, help="write the tuned floors into config/default.yaml")
def tune_floors_cmd(write: bool) -> None:
    """Rule 7/9 absolute floors from the validation period (label-free percentile)."""
    from ueba.common.config import ROOT, path_of
    from ueba.rules.tuning import tune_floors, write_floors
    cfg = load_config()
    fl = tune_floors(cfg, path_of(cfg, "features") / "hourly")
    click.echo(fl)
    if write:
        write_floors(ROOT / "config" / "default.yaml", fl)


@main.command("train-model")
@click.option("--seed", type=int, default=None)
def train_model_cmd(seed: int | None) -> None:
    """Faz 3: Isolation Forest on the effective training period + validation ECDF calibration."""
    from ueba.risk.run import train_model
    train_model(load_config(), seed)


@main.command("score")
@click.option("--version", default=None, help="model version (default iforest-v1-seed<seed>)")
@click.option("--out", default=None)
@click.option("--no-freeze-check", is_flag=True, help="Faz 3 style run without the pre-test freeze")
def score_cmd(version: str | None, out: str | None, no_freeze_check: bool) -> None:
    """Faz 3: offline day-by-day scoring (risk time series, evidence, poisoning mask)."""
    from pathlib import Path

    from ueba.common.config import path_of
    from ueba.risk.run import score_all
    cfg = load_config()
    ver = version or f"iforest-v1-seed{cfg['seed']}"
    score_all(cfg, ver, Path(out) if out else path_of(cfg, "features").parent / "risk" / ver.split("-")[-1])


@main.command("calibrate")
@click.option("--seed", type=int, default=None)
@click.option("--select-c", is_flag=True, help="select the chronic-damping c on validation and write it to the config")
def calibrate_cmd(seed: int | None, select_c: bool) -> None:
    """Faz 3: per-seed training + validation-only calibration (c, poisoning threshold, q)."""
    from ueba.risk.run import calibrate_model
    calibrate_model(load_config(), seed, select_c)


@main.command("make-extras")
def make_extras_cmd() -> None:
    """Label-free helper arrays for the ablation variants (rule-6 cloud subset, oracle HR exit day)."""
    from ueba.evaluation.runner import make_extras
    make_extras(load_config())


@main.command("tune-thresholds")
def tune_thresholds_cmd() -> None:
    """Faz 4: alarm thresholds on the validation period only (writes config/thresholds.yaml)."""
    from ueba.evaluation.runner import tune_thresholds
    tune_thresholds(load_config())


@main.command("watchlist")
@click.option("--db", default=None, help="PostgreSQL URL (default: DATABASE_URL)")
def watchlist_cmd(db: str | None) -> None:
    """Departure-risk watch list: compute it and load the test-period entries into the dashboard database."""
    import os

    from ueba.common.periods import load_periods
    from ueba.policy.repo import SqlRepo
    from ueba.watch import leave_risk
    cfg = load_config()
    url = db or os.environ["DATABASE_URL"]
    repo = SqlRepo.postgres(url) if url.startswith("postgres") else SqlRepo.sqlite(url)
    *_, entries = leave_risk.run(cfg)
    click.echo(f"loaded {leave_risk.store(repo, entries, load_periods(cfg)['test'][0])} entries")


@main.command("watchlist-eval")
def watchlist_eval_cmd() -> None:
    """Count listed insiders and other users per period (writes reports/faz4/izleme_listesi.json)."""
    from ueba.evaluation.watchlist_eval import evaluate
    click.echo(evaluate(load_config()))


@main.command("freeze")
def freeze_cmd() -> None:
    """Faz 4: SHA-256 freeze of config, models, rules and categories before the test run."""
    from ueba.evaluation.runner import freeze
    freeze(load_config())


@main.command("evaluate")
@click.option("--force", is_flag=True, help="repeat the test evaluation (breaks the single-run rule; reported)")
def evaluate_cmd(force: bool) -> None:
    """Faz 4: the single test-period evaluation (main metric + ablation)."""
    from ueba.evaluation.runner import evaluate_test
    evaluate_test(load_config(), force)


@main.command("policy-thresholds")
def policy_thresholds_cmd() -> None:
    """Faz 5: policy risk thresholds from the validation period (label-free) -> config/policy.yaml."""
    from ueba.policy.config import write_policy_yaml
    click.echo(write_policy_yaml(load_config()))


@main.command("replay")
@click.option("--period", default="test", type=click.Choice(["validation", "test"]))
@click.option("--db", default=None, help="PostgreSQL URL for the recorded (SHADOW) run; default: sqlite file")
def replay_cmd(period: str, db: str | None) -> None:
    """Faz 5: replay with the frozen config/models; policy engine in SHADOW (ASSISTED/AUTONOMOUS simulated)."""
    import os
    from ueba.replay.run import run_replay
    run_replay(load_config(), period, db or os.environ.get("DATABASE_URL"))


@main.command("db-schema")
def db_schema_cmd() -> None:
    """Write db/schema.sql (PostgreSQL)."""
    from ueba.common.config import ROOT
    from ueba.db.ddl import schema_sql
    (ROOT / "db" / "schema.sql").write_text(schema_sql())


@main.command("shadow-report")
def shadow_report_cmd() -> None:
    """Faz 5: shadow-mode replay compared with the answer key (inside ueba.evaluation only)."""
    from ueba.evaluation.shadow import shadow_report
    click.echo(shadow_report(load_config())["stats"])


@main.command("demo-events")
@click.option("--db", default=None, help="PostgreSQL URL (default: DATABASE_URL)")
def demo_events_cmd(db: str | None) -> None:
    """Copy the pseudonymous events around each case into the demo database (activity timeline)."""
    import os
    from ueba.replay.demo_events import load_events
    click.echo(load_events(load_config(), db or os.environ["DATABASE_URL"]))


@main.command("demo-profiles")
@click.option("--db", default=None, help="PostgreSQL URL (default: DATABASE_URL)")
def demo_profiles_cmd(db: str | None) -> None:
    """Fill the monthly user-profile read models (LDAP, PCs, activity)."""
    import os
    from ueba.replay.demo_profiles import load_profiles
    click.echo(load_profiles(load_config(), db or os.environ["DATABASE_URL"]))


@main.command("demo-load")
@click.option("--db", default=None, help="PostgreSQL URL (default: DATABASE_URL)")
def demo_load_cmd(db: str | None) -> None:
    """Faz 6: fill the dashboard read models (daily risk, case windows, SHAP cards, baseline summary)."""
    import os
    from ueba.replay.demo import load_demo
    click.echo(load_demo(load_config(), db or os.environ["DATABASE_URL"]))


if __name__ == "__main__":
    main()
