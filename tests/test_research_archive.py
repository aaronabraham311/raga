import csv
import io
import json
import shutil
import socket
import sqlite3
import subprocess
import sys
import wave
import zipfile
from dataclasses import dataclass
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from evals.archive.enums import EvidenceKind
from evals.archive.index import export_trials, materialize_program, rebuild_index
from evals.archive.store import (
    capture_experiment,
    digest,
    import_legacy_snapshot,
    load_snapshots,
    restore_archive,
)
from evals.enums import ExecutionKind, ExperimentMode
from evals.experiment import run_experiment
from evals.experiment_cli import OfflineMock
from evals.experiment_plan import trial_ledger
from evals.manifest import prepare_audio
from evals.parsers import parse_manifest
from evals.schemas import (
    DatasetCase,
    NotesReference,
    ReferenceFile,
    RequestIntent,
    SavedTranscriptionTurn,
    SourceCrop,
    TrialRequest,
    TrialResponse,
)
from evals.score import scorer_config
from evals.transcription_program import save_cell, save_program, start_program
from runner.enums import ErrorCode, ResultStatus, TraceEventKind, TranscriptionTask
from runner.schemas import (
    CompletedResult,
    FailedResult,
    ModelResponseMetadata,
    ModelUsage,
    NoteEvent,
    NotesPrediction,
    Prediction,
    RunPython,
    TranscriptionError,
    TranscriptionObservation,
    TranscriptionTurn,
)
from runner.tracing import AttemptTrace


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.setattr(
        socket, "socket", MagicMock(side_effect=AssertionError("network disabled"))
    )


@dataclass
class FixtureExecutor:
    prediction: Prediction | None = None
    fail: bool = False
    execution: ExecutionKind = ExecutionKind.LOCAL_BASELINE

    def __call__(self, request: TrialRequest) -> TrialResponse:
        if self.fail:
            return TrialResponse(
                result=FailedResult(
                    v=1,
                    id=request.job.id,
                    status=ResultStatus.FAILED,
                    error=TranscriptionError(code=ErrorCode.TIMEOUT, message="fixture"),
                ),
                usage=ModelUsage(input_tokens=0, output_tokens=0, cost_usd=0),
            )
        if self.prediction is None:
            return OfflineMock()(request)
        return TrialResponse(
            result=CompletedResult(
                v=1,
                id=request.job.id,
                status=ResultStatus.COMPLETE,
                prediction=self.prediction,
            ),
            usage=ModelUsage(input_tokens=0, output_tokens=0, cost_usd=0),
        )


def archive_plan(pilot):
    plan, _, _ = pilot
    return plan.model_copy(
        update={
            "execution": ExecutionKind.LOCAL_BASELINE,
            "clips": tuple(
                clip.model_copy(update={"prompts": (clip.prompts[0],)})
                for clip in plan.clips[:2]
            ),
        }
    )


def execute(source, plan, executor=None, **kwargs):
    return run_experiment(
        source,
        plan,
        mode=ExperimentMode.RUN,
        executor=executor or FixtureExecutor(),
        budget_usd=None if plan.execution == ExecutionKind.LOCAL_BASELINE else 1,
        estimated_attempt_cost_usd=None
        if plan.execution == ExecutionKind.LOCAL_BASELINE
        else 0.01,
        **kwargs,
    )


def fetch(database, sql):
    with sqlite3.connect(database) as db:
        return db.execute(sql).fetchall()


def test_relocated_archive_rebuilds_without_original_or_network(pilot, tmp_path):
    source = tmp_path / "source"
    plan = archive_plan(pilot)
    execute(source, plan)
    archive = tmp_path / "archive"
    imported = capture_experiment(source, archive, EvidenceKind.FRESH)
    repeated = capture_experiment(source, archive, EvidenceKind.FRESH)
    assert repeated == imported
    restored = tmp_path / "restored"
    assert restore_archive(archive, restored) == (imported.snapshot_id,)
    shutil.rmtree(source)
    shutil.rmtree(Path(plan.clips[0].root))
    shutil.rmtree(archive)
    shutil.rmtree(tmp_path / "registry")
    database = tmp_path / "rebuilt.sqlite"
    command = (
        "import runpy,socket,sys;"
        "socket.socket=type('BlockedSocket',(socket.socket,),"
        "{'__init__':lambda *a,**k:(_ for _ in ()).throw(AssertionError('network'))});"
        "sys.argv=['evals.archive','rebuild',sys.argv[1],sys.argv[2]];"
        "runpy.run_module('evals.archive',run_name='__main__')"
    )
    completed = subprocess.run(
        [sys.executable, "-c", command, str(restored), str(database)],
        capture_output=True,
        text=True,
        check=True,
    )
    report = json.loads(completed.stdout)
    assert report["trials"] == report["attempts"] == report["scored_attempts"] == 2
    assert fetch(database, "SELECT COUNT(*) FROM results") == [(2,)]
    assert database.stat().st_mode & 0o777 == 0o600
    assert restored.stat().st_mode & 0o777 == 0o700
    assert not (tmp_path / "registry").exists()


def test_capture_pending_then_complete_has_one_row_per_trial(pilot, tmp_path):
    source, archive = tmp_path / "source", tmp_path / "archive"
    plan = archive_plan(pilot)
    execute(source, plan, max_trials=1)
    capture_experiment(source, archive, EvidenceKind.FRESH)
    database = tmp_path / "analysis.sqlite"
    partial = rebuild_index(archive, database)
    assert partial.trials == 2 and partial.attempts == 1
    assert fetch(database, "SELECT retry_count FROM results WHERE status IS NULL") == [
        (0,)
    ]
    execute(source, plan)
    capture_experiment(source, archive, EvidenceKind.FRESH)
    complete = rebuild_index(archive, database)
    assert complete.snapshots == complete.trials == complete.attempts == 2
    assert fetch(database, "SELECT COUNT(*) FROM results") == [(2,)]
    first = export_trials(database, tmp_path / "trials.csv")
    rebuild_index(archive, database)
    assert export_trials(database, tmp_path / "again.csv") == first


def test_retries_and_failed_attempts_do_not_inflate_trial_rows(pilot, tmp_path):
    plan = archive_plan(pilot)
    plan = plan.model_copy(update={"clips": plan.clips[:1]})
    source, archive = tmp_path / "source", tmp_path / "archive"
    execute(source, plan, FixtureExecutor(fail=True))
    capture_experiment(source, archive, EvidenceKind.FRESH)
    execute(source, plan, retry_failed=True)
    capture_experiment(source, archive, EvidenceKind.FRESH)
    database = tmp_path / "analysis.sqlite"
    report = rebuild_index(archive, database)
    assert report.trials == 1 and report.attempts == 2 and report.scored_attempts == 1
    assert fetch(database, "SELECT status,attempt_count,retry_count FROM results") == [
        ("complete", 2, 1)
    ]
    assert fetch(database, "SELECT COUNT(*) FROM attempts WHERE status='failed'") == [
        (1,)
    ]


def test_unknown_charge_and_torn_journal_are_preserved(pilot, tmp_path):
    plan = archive_plan(pilot).model_copy(update={"execution": ExecutionKind.PROVIDER})
    source = tmp_path / "source"
    source.mkdir()
    (source / "plan.json").write_text(plan.model_dump_json())
    trial = trial_ledger(plan)[0]
    clip = next(clip for clip in plan.clips if clip.case.id == trial.case_id)
    trace = AttemptTrace(
        source / "attempts", trial.id, clip.job, trial.model, dataset=clip.dataset
    )
    trace.record(TraceEventKind.MODEL_REQUEST, call_id="model-1")
    with (trace.path / "events.jsonl").open("ab") as file:
        file.write(b'{"seq":999,"torn":"\xff')
    archive, database = tmp_path / "archive", tmp_path / "analysis.sqlite"
    capture_experiment(source, archive, EvidenceKind.FRESH)
    report = rebuild_index(archive, database)
    assert report.attempts == 1 and report.scored_attempts == 0
    assert fetch(
        database,
        "SELECT status,run_cost_usd,model_requests FROM results WHERE attempt_id IS NOT NULL",
    ) == [("interrupted", None, 1)]
    assert fetch(database, "SELECT usage_json,cost_usd FROM calls") == [(None, None)]


def test_tampered_object_preserves_existing_database(pilot, tmp_path):
    source, archive, database = (
        tmp_path / "source",
        tmp_path / "archive",
        tmp_path / "analysis.sqlite",
    )
    execute(source, archive_plan(pilot))
    capture_experiment(source, archive, EvidenceKind.FRESH)
    rebuild_index(archive, database)
    before = database.read_bytes()
    item = next((archive / "objects").glob("*/*"))
    item.write_bytes(item.read_bytes() + b"changed")
    with pytest.raises(ValueError, match="checksum mismatch"):
        rebuild_index(archive, database)
    assert database.read_bytes() == before


@pytest.mark.parametrize(
    "failure_at", ["upgrade_database", "_index_experiment", "validate_database"]
)
def test_failed_rebuild_keeps_published_index(pilot, tmp_path, monkeypatch, failure_at):
    from evals.archive import index

    source, archive, database = (
        tmp_path / "source",
        tmp_path / "archive",
        tmp_path / "analysis.sqlite",
    )
    execute(source, archive_plan(pilot))
    capture_experiment(source, archive, EvidenceKind.FRESH)
    rebuild_index(archive, database)
    before = database.read_bytes()
    original = getattr(index, failure_at)

    def fail(*args, **kwargs):
        original(*args, **kwargs)
        raise RuntimeError("interrupted rebuild")

    monkeypatch.setattr(index, failure_at, fail)
    with pytest.raises(RuntimeError, match="interrupted rebuild"):
        rebuild_index(archive, database)
    assert database.read_bytes() == before
    assert not list(tmp_path.glob(".analysis.sqlite.*"))


def test_tampered_manifest_rejected(pilot, tmp_path):
    source, archive = tmp_path / "source", tmp_path / "archive"
    execute(source, archive_plan(pilot))
    capture_experiment(source, archive, EvidenceKind.FRESH)
    path = next((archive / "snapshots").glob("*.json"))
    doc = json.loads(path.read_text())
    doc["experiments"][0]["kind"] = "historical_replay"
    path.write_text(json.dumps(doc))
    with pytest.raises(ValueError, match="manifest checksum mismatch"):
        load_snapshots(archive)


def test_changed_scorer_settings_and_wrong_cached_scores_rejected(pilot, tmp_path):
    plan = archive_plan(pilot)
    source, archive = tmp_path / "source", tmp_path / "archive"
    execute(source, plan)
    path = next(source.glob("attempts/*/*/score.json"))
    grade = json.loads(path.read_text())
    next(iter(grade["metrics"].values()))["major_minor_accuracy"] = 0.999
    path.write_text(json.dumps(grade))
    capture_experiment(source, archive, EvidenceKind.FRESH)
    with pytest.raises(ValueError, match="differs from saved grade"):
        rebuild_index(archive, tmp_path / "bad-score.sqlite")
    path.unlink()
    clip = plan.clips[0].model_copy(
        update={
            "scorer": plan.clips[0].scorer.model_copy(update={"version": "unsupported"})
        }
    )
    changed = plan.model_copy(update={"clips": (clip, *plan.clips[1:])})
    (source / "plan.json").write_text(changed.model_dump_json())
    capture_experiment(source, tmp_path / "drift", EvidenceKind.FRESH)
    with pytest.raises(ValueError, match="installed scorer differs"):
        rebuild_index(tmp_path / "drift", tmp_path / "bad-scorer.sqlite")


def test_saved_programs_are_preserved_but_never_executed(pilot, tmp_path):
    source, archive = tmp_path / "source", tmp_path / "archive"
    execute(source, archive_plan(pilot))
    program = next(source.glob("attempts/*/*")) / "program"
    program.mkdir()
    marker = tmp_path / "must-not-exist"
    code = program / "cell-0001.py"
    code.write_text(f"from pathlib import Path\nPath({str(marker)!r}).touch()\n")
    capture_experiment(source, archive, EvidenceKind.FRESH)
    restored = tmp_path / "restored"
    restore_archive(archive, restored)
    rebuild_index(restored, tmp_path / "analysis.sqlite")
    manifest = load_snapshots(restored)[0][1]
    assert any(item.path.endswith("/program/cell-0001.py") for item in manifest.files)
    assert not marker.exists()


def test_source_and_object_symlinks_rejected(pilot, tmp_path):
    source, archive = tmp_path / "source", tmp_path / "archive"
    execute(source, archive_plan(pilot))
    (source / "link").symlink_to(tmp_path / "outside")
    with pytest.raises(ValueError, match="symlinks"):
        capture_experiment(source, archive, EvidenceKind.FRESH)
    (source / "link").unlink()
    capture_experiment(source, archive, EvidenceKind.FRESH)
    shutil.move(archive / "objects", tmp_path / "objects")
    (archive / "objects").symlink_to(tmp_path / "objects", target_is_directory=True)
    with pytest.raises(ValueError, match="symlink"):
        load_snapshots(archive)


def test_mock_cannot_be_promoted_to_research(pilot, tmp_path):
    plan = archive_plan(pilot).model_copy(
        update={"execution": ExecutionKind.OFFLINE_MOCK}
    )
    source, archive = tmp_path / "source", tmp_path / "archive"
    execute(source, plan, OfflineMock())
    capture_experiment(source, archive, EvidenceKind.FRESH)
    with pytest.raises(ValueError, match="mock cannot be classified"):
        rebuild_index(archive, tmp_path / "bad.sqlite")


def test_checksums_and_zip_paths_are_validated(tmp_path):
    path = tmp_path / "bad.zip"
    with zipfile.ZipFile(path, "w") as file:
        file.writestr("../escape", b"bad")
        file.writestr("checksums.json", json.dumps({"../escape": digest(b"bad")}))
    with pytest.raises(ValueError, match="relative path"):
        import_legacy_snapshot(path, tmp_path / "archive")
    with zipfile.ZipFile(path, "w") as file:
        file.writestr("file", b"bad")
        file.writestr("checksums.json", json.dumps({"file": "0" * 64}))
    with pytest.raises(ValueError, match="checksum mismatch"):
        import_legacy_snapshot(path, tmp_path / "archive2")


def notes_plan(pilot):
    plan = archive_plan(pilot)
    clip = plan.clips[0]
    dataset = Path(clip.root)
    original = (dataset / clip.case.source_path).read_bytes()
    with wave.open(io.BytesIO(original), "rb") as source:
        params = source.getparams()
        frames = source.readframes(params.nframes)
    output = io.BytesIO()
    with wave.open(output, "wb") as target:
        target.setparams(params)
        target.writeframes(frames * 2)
    source_bytes = output.getvalue()
    (dataset / clip.case.source_path).write_bytes(source_bytes)
    crop = SourceCrop(start_frame=4, end_frame=20)
    audio = prepare_audio(source_bytes, crop)
    raw = json.dumps(
        {
            "v": 1,
            "task": "notes",
            "crop_start_s": 0.25,
            "events": [
                {
                    "start": 0,
                    "end": 0.25,
                    "midi": 60,
                    "source_start": 0.1,
                    "source_end": 0.5,
                    "track": 0,
                    "source_index": 0,
                    "onset_censored": True,
                    "offset_censored": False,
                },
                {
                    "start": 0.1,
                    "end": 0.55,
                    "midi": 60,
                    "source_start": 0.35,
                    "source_end": 0.8,
                    "track": 0,
                    "source_index": 1,
                    "onset_censored": False,
                    "offset_censored": False,
                },
                {
                    "start": 0.15,
                    "end": 1,
                    "midi": 64,
                    "source_start": 0.4,
                    "source_end": 1.6,
                    "track": 1,
                    "source_index": 0,
                    "onset_censored": False,
                    "offset_censored": True,
                },
            ],
        }
    ).encode()
    reference = NotesReference.model_validate_json(raw)
    reference_file = ReferenceFile(id="notes", path="notes.json", sha256=digest(raw))
    (dataset / reference_file.path).write_bytes(raw)
    case = DatasetCase.model_validate(
        {
            **clip.case.model_dump(),
            "task": TranscriptionTask.NOTES,
            "source_sha256": digest(source_bytes),
            "crop": crop,
            "prepared_pcm_sha256": audio.pcm_sha256,
            "references": (reference_file,),
        }
    )
    manifest = parse_manifest((dataset / "manifest.json").read_bytes())
    manifest = manifest.model_copy(
        update={
            "cases": tuple(
                case if item.id == case.id else item for item in manifest.cases
            )
        }
    )
    manifest_bytes = manifest.model_dump_json().encode()
    (dataset / "manifest.json").write_bytes(manifest_bytes)
    job = clip.job.model_copy(update={"task": TranscriptionTask.NOTES})
    new = clip.model_copy(
        update={
            "case": case,
            "manifest_sha256": digest(manifest_bytes),
            "wav_sha256": digest(audio.wav),
            "job": job,
            "scorer": scorer_config(job.task, clip.dataset),
        }
    )
    prediction = NotesPrediction(
        v=1,
        task=TranscriptionTask.NOTES,
        events=tuple(
            NoteEvent(start=event.start, end=event.end, midi=event.midi)
            for event in reference.events
        ),
    )
    return plan.model_copy(update={"clips": (new,)}), prediction


def test_notes_restore_source_flags_assignments_and_undefined_scores(pilot, tmp_path):
    plan, prediction = notes_plan(pilot)
    source, archive = tmp_path / "source", tmp_path / "archive"
    execute(source, plan, FixtureExecutor(prediction=prediction))
    capture_experiment(source, archive, EvidenceKind.FRESH)
    restored = tmp_path / "restored"
    restore_archive(archive, restored)
    shutil.rmtree(source)
    shutil.rmtree(Path(plan.clips[0].root))
    database = tmp_path / "analysis.sqlite"
    rebuilt = rebuild_index(restored, database)
    assert rebuilt.scored_attempts == 1
    assert fetch(database, "SELECT note_f1,note_with_offset_f1 FROM results") == [
        (1.0, 1.0)
    ]
    details = json.loads(fetch(database, "SELECT details_json FROM evaluations")[0][0])
    assert len(details["primary"]["matches"]) == 2
    assert len(details["primary"]["explained"]) == 1
    assert len(details["secondary"]["matches"]) == 1
    assert len(details["secondary"]["explained"]) == 2
    raw = json.loads(
        fetch(database, "SELECT reference_json FROM reference_records")[0][0]
    )
    assert raw["events"][0]["onset_censored"]
    assert raw["events"][-1]["offset_censored"]
    assert raw["events"][0]["source_start"] == 0.1


def test_csv_matches_sql_and_has_checksum(pilot, tmp_path):
    source, archive, database = (
        tmp_path / "source",
        tmp_path / "archive",
        tmp_path / "analysis.sqlite",
    )
    plan = archive_plan(pilot)
    execute(source, plan)
    capture_experiment(source, archive, EvidenceKind.FRESH)
    rebuild_index(archive, database)
    target = tmp_path / "trials.csv"
    exported = export_trials(database, target)
    with target.open(newline="") as file:
        rows = list(csv.DictReader(file))
    assert exported.rows == len(rows) == 2
    assert digest(target.read_bytes()) == exported.sha256
    assert {row["trial_id"] for row in rows} == {
        row[0] for row in fetch(database, "SELECT trial_id FROM results")
    }
    assert target.stat().st_mode & 0o777 == 0o600


def test_censored_only_note_score_remains_undefined(pilot, tmp_path):
    plan, prediction = notes_plan(pilot)
    clip = plan.clips[0]
    dataset = Path(clip.root)
    reference_path = dataset / clip.case.references[0].path
    reference = NotesReference.model_validate_json(reference_path.read_bytes())
    reference = reference.model_copy(update={"events": reference.events[:1]})
    raw = reference.model_dump_json().encode()
    reference_path.write_bytes(raw)
    ref_file = clip.case.references[0].model_copy(update={"sha256": digest(raw)})
    case = clip.case.model_copy(update={"references": (ref_file,)})
    manifest = parse_manifest((dataset / "manifest.json").read_bytes())
    manifest = manifest.model_copy(update={"cases": (case,)})
    manifest_raw = manifest.model_dump_json().encode()
    (dataset / "manifest.json").write_bytes(manifest_raw)
    clip = clip.model_copy(
        update={"case": case, "manifest_sha256": digest(manifest_raw)}
    )
    plan = plan.model_copy(update={"clips": (clip,)})
    source, archive = tmp_path / "source", tmp_path / "archive"
    prediction = prediction.model_copy(update={"events": prediction.events[:1]})
    execute(source, plan, FixtureExecutor(prediction=prediction))
    capture_experiment(source, archive, EvidenceKind.FRESH)
    database = tmp_path / "analysis.sqlite"
    rebuild_index(archive, database)
    assert fetch(database, "SELECT note_f1,note_with_offset_f1 FROM results") == [
        (None, None)
    ]
    details = json.loads(fetch(database, "SELECT details_json FROM evaluations")[0][0])
    assert "note_f1" not in details["metrics"]
    assert len(details["primary"]["explained"]) == 1


def test_reconciled_attempt_cost_keeps_unknown_call_cost(pilot, tmp_path):
    plan = archive_plan(pilot).model_copy(update={"execution": ExecutionKind.PROVIDER})
    source = tmp_path / "source"
    source.mkdir()
    (source / "plan.json").write_text(plan.model_dump_json())
    trial = trial_ledger(plan)[0]
    clip = next(clip for clip in plan.clips if clip.case.id == trial.case_id)
    trace = AttemptTrace(
        source / "attempts", trial.id, clip.job, trial.model, dataset=clip.dataset
    )
    trace.record(TraceEventKind.MODEL_REQUEST, call_id="model-1")
    directory = source / "reconciliations"
    directory.mkdir()
    (directory / f"{trace.metadata.attempt_id}.json").write_text("0.25")
    archive, database = tmp_path / "archive", tmp_path / "analysis.sqlite"
    capture_experiment(source, archive, EvidenceKind.FRESH)
    rebuild_index(archive, database)
    assert fetch(database, "SELECT run_cost_usd,cost_reconciled FROM attempts") == [
        (0.25, 1)
    ]
    assert fetch(database, "SELECT cost_usd FROM calls") == [(None,)]


def test_orphan_dispatch_intent_is_not_silently_dropped(pilot, tmp_path):
    plan = archive_plan(pilot)
    source = tmp_path / "source"
    source.mkdir()
    (source / "plan.json").write_text(plan.model_dump_json())
    trial = trial_ledger(plan)[0]
    directory = source / "attempts" / trial.id / ("a" * 32) / "requests" / "model-1"
    directory.mkdir(parents=True)
    (directory / "intent.json").write_text("{}")
    archive = tmp_path / "archive"
    capture_experiment(source, archive, EvidenceKind.FRESH)
    with pytest.raises(ValueError, match="missing initialization"):
        rebuild_index(archive, tmp_path / "analysis.sqlite")


def test_real_program_bundle_dependency_hash_is_checked_without_execution(
    pilot, tmp_path
):
    plan = archive_plan(pilot)
    source = tmp_path / "source"
    execute(source, plan)
    attempt = next(source.glob("attempts/*/*"))
    trial = next(
        trial for trial in trial_ledger(plan) if trial.id == attempt.parent.name
    )
    clip = next(clip for clip in plan.clips if clip.case.id == trial.case_id)
    audio = prepare_audio(
        (Path(clip.root) / clip.case.source_path).read_bytes(), clip.case.crop
    ).wav
    request = TrialRequest(
        trial_id=trial.id,
        job=clip.job,
        audio=None,
        sandbox_audio=audio,
        prompt="fixture",
        route=plan.routes[0],
    )
    path = attempt / "program"
    program = start_program(path, request)
    code = "raise AssertionError('must never execute')"
    save_cell(path, program, code)
    program.observations = (
        TranscriptionObservation(
            action=RunPython(code=code), output="fixture", exit_code=0
        ),
    )
    program.result = CompletedResult.model_validate_json(
        (attempt / "result.json").read_bytes()
    )
    save_program(path, program)
    archive, database = tmp_path / "archive", tmp_path / "analysis.sqlite"
    capture_experiment(source, archive, EvidenceKind.FRESH)
    rebuild_index(archive, database)
    assert fetch(database, "SELECT COUNT(*) FROM programs") == [(1,)]
    restored = tmp_path / "program-restored"
    result = materialize_program(archive, attempt.name, restored)
    assert result.files == 3
    assert (restored / "cell-0001.py").read_text() == code
    assert (restored / "clip.wav").read_bytes() == audio
    assert (restored / "program.json").read_bytes() == (
        path / "program.json"
    ).read_bytes()
    assert restored.stat().st_mode & 0o777 == 0o700
    with pytest.raises(FileExistsError, match="must not exist"):
        materialize_program(archive, attempt.name, restored)
    (path / "cell-0001.py").write_text("changed")
    bad = tmp_path / "bad"
    capture_experiment(source, bad, EvidenceKind.FRESH)
    with pytest.raises(ValueError, match="dependency differs"):
        rebuild_index(bad, tmp_path / "bad.sqlite")


def test_timestamp_and_database_path_cannot_modify_evidence(pilot, tmp_path):
    source, archive = tmp_path / "source", tmp_path / "archive"
    execute(source, archive_plan(pilot))
    capture_experiment(source, archive, EvidenceKind.FRESH)
    path = next((archive / "snapshots").glob("*.json"))
    with pytest.raises(ValueError, match="cannot replace immutable"):
        rebuild_index(archive, path)
    document = json.loads(path.read_text())
    document["captured_at"] = "2020-01-01T00:00:00Z"
    path.write_text(json.dumps(document))
    with pytest.raises(ValueError, match="manifest checksum mismatch"):
        load_snapshots(archive)


@pytest.mark.parametrize("torn", [False, True])
def test_committed_journal_can_extend_after_partial_capture(pilot, tmp_path, torn):
    plan = archive_plan(pilot)
    source = tmp_path / "source"
    source.mkdir()
    (source / "plan.json").write_text(plan.model_dump_json())
    trial = trial_ledger(plan)[0]
    clip = next(clip for clip in plan.clips if clip.case.id == trial.case_id)
    trace = AttemptTrace(
        source / "attempts", trial.id, clip.job, trial.model, dataset=clip.dataset
    )
    trace.record(TraceEventKind.MODEL_REQUEST, call_id="model-1")
    if torn:
        with (trace.path / "events.jsonl").open("ab") as file:
            file.write(b'{"unfinished":"\xff')
    archive = tmp_path / "archive"
    capture_experiment(source, archive, EvidenceKind.FRESH)
    resumed = AttemptTrace.resume(trace.path)
    usage = ModelUsage(input_tokens=0, output_tokens=0, cost_usd=0)
    resumed.record(TraceEventKind.MODEL_RESPONSE, call_id="model-1", usage=usage)
    request = TrialRequest(
        trial_id=trial.id,
        job=clip.job,
        audio=None,
        prompt="fixture",
        route=plan.routes[0],
    )
    resumed.finish(OfflineMock()(request).result)
    capture_experiment(source, archive, EvidenceKind.FRESH)
    report = rebuild_index(archive, tmp_path / "analysis.sqlite")
    assert report.snapshots == 2 and report.scored_attempts == 1


@pytest.mark.parametrize(
    "name",
    [
        "turn.json",
        "response.bin",
        "receipt.json",
        "verified-charge.json",
        "sandbox-charge.json",
        "trial-response.json",
        "request.sha256",
    ],
)
def test_provider_artifact_rewrite_is_rejected_even_with_identical_usage(
    pilot, tmp_path, name
):
    source, archive = tmp_path / "source", tmp_path / "archive"
    plan = archive_plan(pilot)
    execute(source, plan)
    attempt = next(source.glob("attempts/*/*"))
    directory = attempt / "requests/model-1"
    intent = RequestIntent.model_validate_json((directory / "intent.json").read_bytes())
    target = (
        (attempt / name)
        if name in ("trial-response.json", "request.sha256", "sandbox-charge.json")
        else directory / name
    )
    if name == "turn.json":
        target.write_text(
            SavedTranscriptionTurn(
                v=1,
                intent_sha256=digest(intent.model_dump_json().encode()),
                turn=TranscriptionTurn(
                    usage=ModelUsage(input_tokens=0, output_tokens=0, cost_usd=0),
                    model_response=ModelResponseMetadata(
                        model=plan.routes[0].model, provider=plan.routes[0].provider
                    ),
                ),
            ).model_dump_json()
        )
    elif not target.exists():
        target.write_text(
            json.dumps(
                {
                    "v": 1,
                    "http_status": 200,
                    "generation_id": "before",
                    "review_marker": "before",
                }
            )
        )
    capture_experiment(source, archive, EvidenceKind.FRESH)
    if name == "request.sha256":
        target.write_text("f" * 64)
    else:
        value = json.loads(target.read_text())
        if name == "turn.json":
            value["turn"]["model_response"]["provider"] = "changed-provider-metadata"
        elif name == "trial-response.json":
            value["model_response"] = {"provider": "changed-provider-metadata"}
        else:
            value["review_marker"] = "changed-provider-metadata"
        target.write_text(json.dumps(value))
    capture_experiment(source, archive, EvidenceKind.FRESH)
    with pytest.raises(ValueError, match="write-once"):
        rebuild_index(archive, tmp_path / "analysis.sqlite")
