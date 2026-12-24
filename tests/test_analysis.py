import hashlib
import json
import os
import selectors
import signal
import sqlite3
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext

from evals.analysis import database as analysis_database
from evals.analysis.database import database_engine
from evals.analysis.index import refresh
from evals.analysis.models import Base
from evals.enums import ExperimentMode
from evals.experiment import run_experiment
from evals.experiment_cli import OfflineMock


def rows(database, sql, parameters=()):
    with sqlite3.connect(database) as db:
        return db.execute(sql, parameters).fetchall()


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value))


def test_consolidation_deduplicates_documents_and_sql_scores_without_changing_sources(
    tmp_path,
):
    source = tmp_path / "runs"
    source.mkdir()
    original = source / "old.sqlite"
    with sqlite3.connect(original) as db:
        db.executescript("""
            CREATE TABLE experiments (experiment_id TEXT, source_kind TEXT);
            INSERT INTO experiments VALUES ('live','fresh'),('fake','mock');
            CREATE TABLE trials (trial_id TEXT, experiment_id TEXT);
            INSERT INTO trials VALUES ('t','live'),('m','fake');
            CREATE TABLE attempts (attempt_id TEXT, trial_id TEXT);
            INSERT INTO attempts VALUES ('a','t'),('b','m');
            CREATE TABLE scores (attempt_id TEXT,reference_id TEXT,scorer_hash TEXT,name TEXT,value REAL);
            INSERT INTO scores VALUES ('a','ref','scorer','f1',0.75),('b','ref','scorer','f1',0.0);
        """)
    (source / "copy.sqlite").write_bytes(original.read_bytes())
    write(source / "prediction.json", {"events": [{"pitch": 60}]})
    write(source / "copy.json", {"events": [{"pitch": 60}]})
    (source / "table.csv").write_text("model,accuracy\nalpha,0.75\n")
    (source / "events.jsonl").write_text('{"event":"start"}\n{"event":"stop"}\n')
    before = {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in source.iterdir()}
    database = tmp_path / "analysis.sqlite3"
    report = refresh((source,), database)
    assert report.errors == 0 and report.indexed == 6
    assert rows(database, "SELECT trial_id,versions FROM trials ORDER BY trial_id") == [
        ("m", 1),
        ("t", 1),
    ]
    assert rows(database, "SELECT count(*) FROM scores") == [(2,)]
    assert rows(database, "SELECT value FROM research_scores") == [(0.75,)]
    assert len(rows(database, "SELECT * FROM csv_rows")) == 1
    assert before == {
        p: hashlib.sha256(p.read_bytes()).hexdigest() for p in source.iterdir()
    }
    counts = rows(
        database,
        "SELECT (SELECT count(*) FROM entries),(SELECT count(*) FROM documents)",
    )
    assert refresh((source,), database).unchanged == 6
    assert refresh((source,), database, verify=True).indexed == 6
    assert (
        rows(
            database,
            "SELECT (SELECT count(*) FROM entries),(SELECT count(*) FROM documents)",
        )
        == counts
    )
    assert database.stat().st_mode & 0o777 == 0o600


def test_changed_corrupt_and_removed_sources_retain_previous_versions(tmp_path):
    source = tmp_path / "runs"
    path = source / "scores.json"
    write(path, {"value": 1})
    database = tmp_path / "analysis.sqlite3"
    refresh((source,), database)
    write(path, {"value": 2})
    refresh((source,), database)
    assert rows(database, "SELECT count(*) FROM entries") == [(2,)]
    path.write_text('{"unfinished":')
    assert refresh((source,), database).errors == 1
    assert rows(database, "SELECT count(*) FROM entries") == [(2,)]
    assert rows(database, "SELECT count(*) FROM current_records") == [(0,)]
    assert len(rows(database, "SELECT * FROM index_errors")) == 1
    write(path, {"value": 3})
    assert refresh((source,), database).indexed == 1
    assert rows(
        database, "SELECT json_extract(payload,'$.value') FROM current_records"
    ) == [(3,)]
    path.unlink()
    assert refresh((source,), database).missing == 1
    assert rows(database, "SELECT count(*) FROM current_records") == [(0,)]
    assert rows(database, "SELECT count(*) FROM entries") == [(3,)]


def test_wal_changes_are_detected_and_source_is_read_only(tmp_path):
    source = tmp_path / "source.sqlite"
    database = tmp_path / "analysis.sqlite3"
    with sqlite3.connect(source) as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("CREATE TABLE results (value INTEGER)")
        db.execute("INSERT INTO results VALUES (1)")
        db.commit()
        assert refresh((source,), database).indexed == 1
        db.execute("INSERT INTO results VALUES (2)")
        db.commit()
        assert refresh((source,), database).indexed == 1
        assert rows(
            database,
            "SELECT json_extract(payload,'$.value') FROM current_records ORDER BY locator",
        ) == [(1,), (2,)]
        assert db.execute("SELECT * FROM results").fetchall() == [(1,), (2,)]


def test_partial_jsonl_preserves_valid_lines_and_retains_invalid_text(tmp_path):
    source = tmp_path / "events.jsonl"
    source.write_text('{"event":"start"}\n{"torn":\n{"event":"stop"}\n')
    database = tmp_path / "analysis.sqlite3"
    report = refresh((source,), database)
    assert report.indexed == 1 and report.errors == 1
    assert rows(
        database,
        "SELECT json_extract(payload,'$.event') FROM current_records ORDER BY locator",
    ) == [("start",), ("stop",)]
    assert rows(database, "SELECT locator FROM index_errors") == [("line:2",)]
    assert rows(database, "SELECT count(*) FROM entries") == [(3,)]
    source.write_text('{"event":"start"}\n{"event":"stop"}\n')
    assert refresh((source,), database).errors == 0
    assert rows(database, "SELECT * FROM index_errors") == []


def test_views_tolerate_unrelated_json_and_mark_oracles_and_mocks(tmp_path):
    source = tmp_path / "runs"
    write(
        source / "odd.json",
        {"trials": ["not a trial", 1, None], "reviews": {"x": "not a review"}},
    )
    write(source / "offline.json", {"substitutes": ["model", "sandbox"]})
    value = dict(
        oracle_diagnostic=None,
        id="case",
        task="notes",
        draft={"f1": 0.8},
        reviews={"B": dict(metrics={"f1": 0.9}, decision="EDIT", standalone_usd=None)},
    )
    write(source / "scores.json", value)
    write(
        source / "oracle-scores.json",
        dict(value, oracle_diagnostic={"window": {"start": 0, "end": 1}}),
    )
    database = tmp_path / "analysis.sqlite3"
    refresh((source,), database)
    for name in ("trials", "attempts", "scores", "refinement_results"):
        rows(database, f"SELECT * FROM {name}")
    assert rows(
        database, "SELECT evidence,oracle FROM refinement_results ORDER BY oracle"
    ) == [("mock", 0), ("mock", 1)]
    assert rows(database, "SELECT count(*) FROM research_scores") == [(0,)]


def test_real_experiment_entry_point_indexes_stopped_and_resumed_mock_without_extra_dispatch(
    pilot, tmp_path
):
    plan, _, _ = pilot
    root = tmp_path / "run"
    database = Path(os.environ["RAGA_ANALYSIS_DATABASE"])
    first = run_experiment(
        root,
        plan,
        mode=ExperimentMode.RUN,
        executor=OfflineMock(),
        budget_usd=1,
        estimated_attempt_cost_usd=0.01,
        max_trials=1,
    )
    assert first.dispatched == 1
    assert rows(database, "SELECT count(*) FROM attempts") == [(1,)]
    assert len(rows(database, "SELECT * FROM trials")) == len(first.trials)
    second = run_experiment(root, plan, mode=ExperimentMode.REPLAY)
    assert second.dispatched == 0
    assert rows(database, "SELECT count(*) FROM attempts") == [(1,)]
    assert rows(database, "SELECT count(*) FROM research_scores") == [(0,)]
    assert len(list(root.glob("attempts/*/*/result.json"))) == 1


def test_watcher_indexes_new_run_after_start_and_stops_cleanly(tmp_path):
    source = tmp_path / "runs"
    source.mkdir()
    database = tmp_path / "analysis.sqlite3"
    config = tmp_path / "settings.json"
    write(config, dict(database=str(database), roots=[str(source)], interval_seconds=1))
    process = subprocess.Popen(
        [sys.executable, "-m", "evals.analysis", "watch", "--config", str(config)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        assert process.stdout is not None
        with selectors.DefaultSelector() as selector:
            selector.register(process.stdout, selectors.EVENT_READ)
            assert selector.select(timeout=15)
            assert json.loads(process.stdout.readline())["scanned"] == 0
            write(
                source / "new-run" / "result.json", dict(status="complete", events=[])
            )
            assert selector.select(timeout=15)
            assert json.loads(process.stdout.readline())["indexed"] == 1
        assert rows(
            database, "SELECT json_extract(payload,'$.status') FROM current_records"
        ) == [("complete",)]
        process.send_signal(signal.SIGTERM)
        assert process.wait(timeout=15) == 0
    finally:
        if process.poll() is None:
            process.kill()
        process.communicate(timeout=15)


def test_migration_matches_models_and_cannot_consume_itself(tmp_path):
    database = tmp_path / "analysis.sqlite3"
    engine = database_engine(database)
    try:
        with engine.connect() as db:
            assert compare_metadata(MigrationContext.configure(db), Base.metadata) == []
    finally:
        engine.dispose()
    with pytest.raises(ValueError, match="cannot be an input"):
        refresh((database,), database)


def test_migration_round_trip_preserves_indexed_results(tmp_path):
    source = tmp_path / "result.json"
    write(source, {"status": "complete"})
    database = tmp_path / "analysis.sqlite3"
    refresh((source,), database)
    expected = rows(database, "SELECT * FROM current_records")
    engine = database_engine(database)
    try:
        with engine.begin() as db:
            config = Config(
                str(Path(analysis_database.__file__).with_name("alembic.ini"))
            )
            config.attributes["connection"] = db
            command.downgrade(config, "0002_summaries")
            command.upgrade(config, "head")
    finally:
        engine.dispose()
    assert rows(database, "SELECT * FROM current_records") == expected


def test_destination_cannot_overwrite_a_source_database(tmp_path):
    source = tmp_path / "raw.sqlite"
    with sqlite3.connect(source) as db:
        db.execute("CREATE TABLE predictions (pitch INTEGER)")
        db.execute("INSERT INTO predictions VALUES (60)")
    before = source.read_bytes()
    with pytest.raises(ValueError, match="not a consolidated"):
        refresh((tmp_path,), source)
    assert source.read_bytes() == before


def test_aliased_destination_is_never_indexed_as_a_source(tmp_path):
    write(tmp_path / "result.json", {"status": "complete"})
    (tmp_path / "nested").mkdir()
    alias = tmp_path / "nested" / ".." / "analysis.sqlite3"
    assert refresh((tmp_path,), alias).indexed == 1
    assert refresh((tmp_path,), alias).unchanged == 1
    assert rows(alias, "SELECT count(*) FROM sources") == [(1,)]


def test_concurrent_refreshes_share_one_database_without_duplicate_entries(tmp_path):
    source = tmp_path / "runs"
    write(source / "result.json", {"status": "complete"})
    database = tmp_path / "analysis.sqlite3"
    with ThreadPoolExecutor(max_workers=2) as workers:
        futures = [workers.submit(refresh, (source,), database) for _ in range(2)]
        assert all(future.result().errors == 0 for future in futures)
    assert rows(database, "SELECT count(*) FROM entries") == [(1,)]
    assert rows(database, "PRAGMA foreign_key_check") == []


def test_index_failure_preserves_completed_inference_for_later_refresh(
    pilot, tmp_path, monkeypatch
):
    plan, _, _ = pilot
    root = tmp_path / "run"
    wrong = tmp_path / "unrelated.sqlite"
    with sqlite3.connect(wrong) as db:
        db.execute("CREATE TABLE unrelated (value TEXT)")
    monkeypatch.setenv("RAGA_ANALYSIS_DATABASE", str(wrong))
    with pytest.warns(RuntimeWarning, match="Analysis indexing failed"):
        report = run_experiment(
            root,
            plan,
            mode=ExperimentMode.RUN,
            executor=OfflineMock(),
            budget_usd=1,
            estimated_attempt_cost_usd=0.01,
            max_trials=1,
        )
    assert report.dispatched == 1 and report.complete == 1
    assert (root / "report.json").exists()
    database = tmp_path / "recovered.sqlite3"
    assert refresh((root,), database).errors == 0
    assert rows(database, "SELECT count(*) FROM attempts") == [(1,)]
    assert len(list(root.glob("attempts/*/*/result.json"))) == 1
