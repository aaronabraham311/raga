import json
import shutil
import socket
import sqlite3
import subprocess
import sys
from decimal import Decimal
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from spending_helpers import SyntheticAuthority, policy_for
from test_queue_spending import execute, queue_fixture, state
from test_research_archive import FixtureExecutor, fetch, notes_plan
from test_research_archive import execute as execute_local
from test_transcription import (
    FixtureSandbox,
    RecordingTransport,
    _json_prediction,
    _reply,
)
from test_transcription import transcription_plan as transcription_plan

from evals.archive.enums import EvidenceKind
from evals.archive.index import rebuild_index
from evals.archive.store import (
    capture_experiment,
    capture_queue,
    digest,
    restore_archive,
)
from evals.baselines.enums import BaselineKind
from evals.baselines.schemas import BaselineReceipt
from evals.enums import ExperimentMode
from evals.experiment_plan import trial_ledger
from evals.experiment_queue import run_queue
from evals.registry import ExperimentRegistry
from evals.schemas import FrozenFile
from evals.spending.guard import QueueSpendingGuard
from evals.spending.schemas import VerifiedCharge
from evals.transcription import TranscriptionExecutor
from runner.enums import TranscriptionMode


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.setattr(
        socket, "socket", MagicMock(side_effect=AssertionError("network disabled"))
    )


def cli(*args):
    code = (
        "import runpy,socket,sys;"
        "socket.socket=type('BlockedSocket',(socket.socket,),"
        "{'__init__':lambda *a,**k:(_ for _ in ()).throw(AssertionError('network'))});"
        "sys.argv=['evals.archive']+sys.argv[1:];"
        "runpy.run_module('evals.archive',run_name='__main__')"
    )
    result = subprocess.run(
        [sys.executable, "-c", code, *map(str, args)],
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(result.stdout)


def test_queue_cli_preserves_policy_ledger_and_receipts_offline(
    transcription_plan, tmp_path
):
    config, plans = queue_fixture(tmp_path, transcription_plan)
    source = tmp_path / "source"
    execute(config, source, plans, policy=policy_for(plans, total=".02"))
    archive = tmp_path / "archive"
    captured = cli("capture-queue", source, archive, "--kind", "fresh")
    assert captured["experiments"] == 2
    restored = tmp_path / "restored"
    cli("restore", archive, restored)
    shutil.rmtree(source)
    shutil.rmtree(Path(plans[0].clips[0].root))
    shutil.rmtree(tmp_path / "registry")
    database = tmp_path / "analysis.sqlite"
    report = cli("rebuild", restored, database)
    assert report["trials"] == report["scored_attempts"] == 2
    with sqlite3.connect(database) as db:
        queue = db.execute(
            "SELECT policy_json,state_json,report_json FROM queues"
        ).fetchone()
        assert all(value is not None for value in queue)
        assert len(json.loads(queue[1])["reservations"]) == 2
        assert (
            db.execute("SELECT SUM(run_cost_usd) FROM attempts").fetchone()[0] == 0.012
        )
    assert not (tmp_path / "registry").exists()


def test_verified_charge_added_after_unknown_capture_survives_restore(
    transcription_plan, tmp_path
):
    config, plans = queue_fixture(tmp_path, transcription_plan)
    source, archive = tmp_path / "source", tmp_path / "archive"
    policy = policy_for(plans, total=".02")
    transport = MagicMock(side_effect=TimeoutError("ambiguous fixture send"))
    execute(config, source, plans, policy=policy, transport=transport)
    capture_queue(source, archive, EvidenceKind.FRESH)
    first = tmp_path / "unknown.sqlite"
    rebuild_index(archive, first)
    assert fetch(first, "SELECT run_cost_usd FROM attempts") == [(None,)]
    before = state(source)
    with ExperimentRegistry() as registry:
        guard = QueueSpendingGuard(
            source, before.queue_sha256, policy, SyntheticAuthority(), registry=registry
        )
        guard.record_model_charge(
            VerifiedCharge(
                v=1,
                reservation_id=before.reservations[0].id,
                amount_usd=Decimal(".006"),
                receipt_id="fixture-known-charge",
                source="synthetic authority",
            )
        )
    capture_queue(source, archive, EvidenceKind.FRESH)
    restored = tmp_path / "restored"
    restore_archive(archive, restored)
    shutil.rmtree(source)
    shutil.rmtree(Path(plans[0].clips[0].root))
    database = tmp_path / "known.sqlite"
    report = cli("rebuild", restored, database)
    assert report["snapshots"] == 2
    assert fetch(database, "SELECT run_cost_usd FROM attempts") == [(0.006,)]
    raw = fetch(database, "SELECT verified_charge_json FROM calls")[0][0]
    assert json.loads(raw)["receipt_id"] == "fixture-known-charge"
    assert transport.call_count == 1


def test_reconciliation_intent_mismatch_is_rejected(transcription_plan, tmp_path):
    config, plans = queue_fixture(tmp_path, transcription_plan)
    source = tmp_path / "source"
    policy = policy_for(plans, total=".02")
    execute(
        config,
        source,
        plans,
        policy=policy,
        transport=MagicMock(side_effect=TimeoutError("fixture")),
    )
    before = state(source)
    with ExperimentRegistry() as registry:
        guard = QueueSpendingGuard(
            source, before.queue_sha256, policy, SyntheticAuthority(), registry=registry
        )
        guard.record_model_charge(
            VerifiedCharge(
                v=1,
                reservation_id=before.reservations[0].id,
                amount_usd=Decimal(".006"),
                receipt_id="fixture-known-charge",
                source="synthetic authority",
            )
        )
    path = next(
        source.glob("experiments/*/attempts/*/*/requests/*/verified-charge.json")
    )
    raw = json.loads(path.read_text())
    raw["intent_sha256"] = "0" * 64
    path.write_text(json.dumps(raw))
    archive = tmp_path / "archive"
    capture_queue(source, archive, EvidenceKind.FRESH)
    with pytest.raises(ValueError, match="differs from request intent"):
        rebuild_index(archive, tmp_path / "bad.sqlite")


def test_settled_ledger_amount_must_match_archived_call(transcription_plan, tmp_path):
    config, plans = queue_fixture(tmp_path, transcription_plan)
    source = tmp_path / "source"
    execute(config, source, plans, policy=policy_for(plans, total=".02"))
    path = source / "spending-state.json"
    raw = json.loads(path.read_text())
    raw["reservations"][0]["amount_usd"] = "0"
    path.write_text(json.dumps(raw))
    archive = tmp_path / "archive"
    capture_queue(source, archive, EvidenceKind.FRESH)
    with pytest.raises(ValueError, match="settled queue amount differs"):
        rebuild_index(archive, tmp_path / "bad.sqlite")


def native_receipt_run(pilot, tmp_path):
    plan, prediction = notes_plan(pilot)
    source = tmp_path / "source"
    execute_local(source, plan, FixtureExecutor(prediction=prediction))
    trial = trial_ledger(plan)[0]
    clip = plan.clips[0]
    native = source / "baselines/workers/outputs/native.npz"
    native.parent.mkdir(parents=True)
    native.write_bytes(b"synthetic native output bytes")
    receipt = BaselineReceipt(
        model=trial.model,
        kind=BaselineKind.BASIC_PITCH,
        audio_sha256=clip.wav_sha256,
        latency_s=0,
        initialization_s=0,
        preprocessing_s=0,
        inference_s=0,
        prediction=prediction,
        native_output=FrozenFile(
            path="/original-unavailable/native.npz", sha256=digest(native.read_bytes())
        ),
    )
    path = source / "baselines/receipts" / trial.id / "fixture.json"
    path.parent.mkdir(parents=True)
    path.write_text(receipt.model_dump_json())
    return source, native, receipt


def test_native_output_hash_resolves_after_absolute_locator_is_unavailable(
    pilot, tmp_path
):
    source, native, receipt = native_receipt_run(pilot, tmp_path)
    archive, restored = tmp_path / "archive", tmp_path / "restored"
    capture_experiment(source, archive, EvidenceKind.FRESH)
    restore_archive(archive, restored)
    shutil.rmtree(source)
    database = tmp_path / "analysis.sqlite"
    cli("rebuild", restored, database)
    raw, sha, path = fetch(
        database,
        "SELECT receipt_json,native_sha256,native_archive_path FROM baseline_receipts",
    )[0]
    assert (
        json.loads(raw)["native_output"]["path"] == "/original-unavailable/native.npz"
    )
    assert sha == receipt.native_output.sha256
    assert path.endswith("/baselines/workers/outputs/native.npz")


@pytest.mark.parametrize("problem", ["missing", "mismatched"])
def test_native_output_hash_failure_does_not_fall_back_to_original_path(
    pilot, tmp_path, problem
):
    source, native, _ = native_receipt_run(pilot, tmp_path)
    if problem == "missing":
        native.unlink()
    else:
        native.write_bytes(b"different native bytes")
    archive = tmp_path / "archive"
    capture_experiment(source, archive, EvidenceKind.FRESH)
    with pytest.raises(
        ValueError, match="native baseline output is missing or mismatched"
    ):
        rebuild_index(archive, tmp_path / "bad.sqlite")


@pytest.mark.parametrize("scenario", ["unknown", "settled", "tampered"])
def test_sandbox_ledger_and_receipt_remain_distinct_from_model_cost(
    transcription_plan, tmp_path, scenario
):
    config, plans = queue_fixture(
        tmp_path, transcription_plan, mode=TranscriptionMode.AUTONOMOUS
    )
    sandbox = FixtureSandbox()
    sandbox.files["/tmp/raga/prediction.json"] = _json_prediction().encode()
    source = tmp_path / "source"
    run_queue(
        config,
        source,
        mode=ExperimentMode.RUN,
        executor=TranscriptionExecutor(
            transport=RecordingTransport(
                [_reply(action={"name": "submit"}, cost=0.001)] * 2
            ),
            create_sandbox=MagicMock(return_value=sandbox),
        ),
        spending_policy=policy_for(plans, total=".02", sandbox=".01"),
        spending_authority=SyntheticAuthority(
            sandbox_cost=None if scenario == "unknown" else Decimal(".002")
        ),
    )
    if scenario == "tampered":
        path = source / "spending-state.json"
        value = json.loads(path.read_text())
        next(entry for entry in value["reservations"] if entry["kind"] == "sandbox")[
            "amount_usd"
        ] = "0"
        path.write_text(json.dumps(value))
    archive = tmp_path / "archive"
    capture_queue(source, archive, EvidenceKind.FRESH)
    database = tmp_path / "analysis.sqlite"
    if scenario == "tampered":
        with pytest.raises(ValueError, match="sandbox amount differs"):
            rebuild_index(archive, database)
    else:
        cli("rebuild", archive, database)
        value = json.loads(fetch(database, "SELECT state_json FROM queues")[0][0])
        sandboxes = [
            entry for entry in value["reservations"] if entry["kind"] == "sandbox"
        ]
        assert sandboxes
        if scenario == "unknown":
            assert sandboxes[0]["amount_usd"] is None
            assert sandboxes[0]["status"] == "dispatched"
        else:
            assert all(entry["amount_usd"] == "0.002" for entry in sandboxes)
        model_cost = fetch(database, "SELECT SUM(run_cost_usd) FROM attempts")[0][0]
        assert model_cost == (0.001 if scenario == "unknown" else 0.002)
