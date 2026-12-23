import fcntl
import io
import json
import socket
import struct
import wave
from dataclasses import dataclass, field
from unittest.mock import MagicMock

import pytest

from evals import batch, experiment, experiment_plan
from evals.enums import (
    DatasetSplit,
    ExecutionKind,
    ExperimentMode,
    ExperimentStop,
    TrialStatus,
)
from evals.experiment import run_experiment
from evals.experiment_cli import OfflineMock
from evals.experiment_plan import create_pilot_plan, sha256, trial_ledger
from evals.manifest import prepare_audio
from evals.parsers import parse_experiment_plan
from evals.schemas import ModelRoute, TrialRequest, TrialResponse
from runner.enums import ErrorCode, ResultStatus
from runner.schemas import (
    FailedResult,
    ModelUsage,
    TranscriptionError,
    TranscriptionJob,
)
from runner.tracing import read_attempt


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.setattr(
        socket, "socket", MagicMock(side_effect=AssertionError("network disabled"))
    )


@pytest.fixture
def pilot(tmp_path):
    dataset = tmp_path / "dataset"
    outputs = tmp_path / "outputs"
    dataset.mkdir()
    outputs.mkdir()
    cases = []
    prompts = {}
    for index, recording in enumerate(sorted(experiment_plan.PILOT_RECORDINGS)):
        pcm = struct.pack("<16h", *(index * 100 + value for value in range(16)))
        stream = io.BytesIO()
        with wave.open(stream, "wb") as audio:
            audio.setparams((1, 2, 16, 0, "NONE", "not compressed"))
            audio.writeframes(pcm)
        wav = stream.getvalue()
        (dataset / f"{recording}.wav").write_bytes(wav)
        reference = json.dumps(
            {
                "v": 1,
                "task": "chords",
                "events": [{"start": 0, "end": 1, "chord": "A:maj"}],
            }
        ).encode()
        (dataset / f"private-{recording}.json").write_bytes(reference)
        cases.append(
            {
                "id": f"{index + 1:032x}",
                "recording_id": recording,
                "group_id": recording,
                "split": "development" if index < 5 else "held_out",
                "source_path": f"{recording}.wav",
                "source_sha256": sha256(wav),
                "crop": {"start_frame": 0, "end_frame": 16},
                "task": "chords",
                "prepared_pcm_sha256": sha256(pcm),
                "references": [
                    {
                        "id": f"private-label-{recording}",
                        "path": f"private-{recording}.json",
                        "sha256": sha256(reference),
                    }
                ],
            }
        )
        prompts[f"a{index:02}"] = {
            "recording": recording,
            "wav_sha256": sha256(wav),
            "prompts": {
                arm: f"Transcribe the synthetic clip, condition {arm}."
                for arm in "ATLFWSM"
            },
        }
    (dataset / "manifest.json").write_text(
        json.dumps(
            {
                "v": 1,
                "dataset": "AAM",
                "release": "synthetic",
                "manifest_version": "test",
                "provenance": "synthetic",
                "usage_rights": "synthetic",
                "preprocessing_version": 1,
                "cases": cases,
            }
        )
    )
    (outputs / "pilot-prompts.json").write_text(json.dumps(prompts))
    (outputs / "selection.jsonl").write_text(
        '{"recording":"0300","split":"main"}\n{"recording":"0301","split":"confirmation"}\n'
    )
    plan = create_pilot_plan(
        outputs,
        dataset,
        route=ModelRoute(model="mock-model", provider="mock-provider"),
        execution=ExecutionKind.OFFLINE_MOCK,
    )
    return plan, outputs, dataset


@dataclass
class CountingMock:
    execution: ExecutionKind = ExecutionKind.OFFLINE_MOCK
    requests: list[TrialRequest] = field(default_factory=list)
    responses: list[TrialResponse | BaseException] = field(default_factory=list)

    def __call__(self, request: TrialRequest) -> TrialResponse:
        self.requests.append(request)
        if self.responses:
            response = self.responses.pop(0)
            if isinstance(response, BaseException):
                raise response
            return response
        return OfflineMock()(request)


def _run(root, plan, executor, **kwargs):
    return run_experiment(
        root,
        plan,
        mode=ExperimentMode.RUN,
        executor=executor,
        budget_usd=1.0,
        estimated_attempt_cost_usd=0.01,
        **kwargs,
    )


def _one_trial(plan):
    clip = plan.clips[0]
    return plan.model_copy(
        update={"clips": (clip.model_copy(update={"prompts": (clip.prompts[0],)}),)}
    )


def test_preview_exact_pilot_deterministic_order_and_repeat_identity(pilot, tmp_path):
    plan, outputs, dataset = pilot
    regenerated = create_pilot_plan(
        outputs, dataset, route=plan.routes[0], execution=plan.execution
    )
    assert plan == regenerated
    ledger = trial_ledger(plan)
    assert len(ledger) == len({trial.id for trial in ledger}) == 42
    assert [(trial.recording_id, trial.condition) for trial in ledger[:3]] == [
        ("2006", "L"),
        ("2006", "T"),
        ("2006", "W"),
    ]
    assert [trial.sequence for trial in ledger] == list(range(1, 43))
    root = tmp_path / "run"
    report = run_experiment(root, plan)
    assert report.complete == report.dispatched == report.scored == 0
    assert report.stop_reason == ExperimentStop.PLANNED
    assert [
        json.loads(line)["id"]
        for line in (root / "trials.jsonl").read_text().splitlines()
    ] == [trial.id for trial in ledger]
    assert parse_experiment_plan((root / "plan.json").read_bytes()) == plan
    repeats = trial_ledger(plan.model_copy(update={"repeats": (1, 2)}))
    assert repeats[:42] == ledger
    assert len({trial.id for trial in repeats}) == 84
    assert set(trial.id for trial in repeats[42:]).isdisjoint(
        trial.id for trial in ledger
    )
    assert (root / "plan.json").stat().st_mode & 0o777 == 0o600


def test_stop_after_21_resume_to_42_without_reinvoking_completed(pilot, tmp_path):
    plan, _, _ = pilot
    executor = CountingMock()
    root = tmp_path / "run"
    first = _run(root, plan, executor, max_trials=21)
    assert (
        first.complete
        == first.scored
        == first.dispatched
        == len(executor.requests)
        == 21
    )
    assert first.stop_reason == ExperimentStop.TRIAL_LIMIT
    ids = [request.trial_id for request in executor.requests]
    completed_bytes = {
        path: path.read_bytes() for path in root.glob("attempts/*/*/result.json")
    }
    resumed = _run(root, plan, executor)
    assert resumed.complete == resumed.scored == 42
    assert resumed.dispatched == 21
    assert (
        len(executor.requests)
        == len({request.trial_id for request in executor.requests})
        == 42
    )
    assert [request.trial_id for request in executor.requests[:21]] == ids
    assert all(path.read_bytes() == raw for path, raw in completed_bytes.items())
    assert len(list(root.glob("attempts/*/*/result.json"))) == 42
    assert _run(root, plan, executor, retry_failed=True).dispatched == 0
    assert len(executor.requests) == 42


def test_crash_after_21_atomic_results_resumes_without_duplicates(
    pilot, tmp_path, monkeypatch
):
    plan, _, _ = pilot
    executor = CountingMock()
    root = tmp_path / "run"
    saver = experiment._save_report
    # Simulate a crash after the 21st durable result but before progress is saved.
    monkeypatch.setattr(
        experiment,
        "_save_report",
        MagicMock(side_effect=[None] * 20 + [KeyboardInterrupt()]),
    )
    with pytest.raises(KeyboardInterrupt):
        _run(root, plan, executor)
    assert (
        len(executor.requests) == len(list(root.glob("attempts/*/*/result.json"))) == 21
    )
    monkeypatch.setattr(experiment, "_save_report", saver)
    report = _run(root, plan, executor)
    assert report.complete == report.scored == 42 and report.dispatched == 21
    assert (
        len(executor.requests)
        == len({request.trial_id for request in executor.requests})
        == 42
    )


def test_candidate_inputs_and_muted_audio_are_isolated_from_references(pilot, tmp_path):
    plan, _, _ = pilot
    executor = CountingMock()
    _run(tmp_path / "run", plan, executor)
    trial_by_id = {trial.id: trial for trial in trial_ledger(plan)}
    for request in executor.requests:
        trial = trial_by_id[request.trial_id]
        clip = next(clip for clip in plan.clips if clip.case.id == request.job.id)
        payload = request.model_dump_json(exclude={"audio"})
        assert set(request.model_dump()) == {
            "trial_id",
            "job",
            "audio",
            "prompt",
            "route",
        }
        assert "private-" not in payload and clip.case.recording_id not in payload
        assert str(clip.root) not in payload and "A:maj" not in payload
        with wave.open(io.BytesIO(request.audio), "rb") as audio:
            assert audio.getnframes() == 16 and audio.getsampwidth() == 2
            pcm = audio.readframes(16)
            if trial.condition == "M":
                assert pcm == bytes(32)
            else:
                assert sha256(request.audio) == clip.wav_sha256
                assert pcm != bytes(32)


def test_scoring_failure_repaired_offline_without_inference(
    pilot, tmp_path, monkeypatch
):
    plan, _, _ = pilot
    executor = CountingMock()
    root = tmp_path / "run"
    scorer = experiment.score_attempt
    monkeypatch.setattr(
        experiment,
        "score_attempt",
        MagicMock(side_effect=ValueError("injected grading error")),
    )
    failed = _run(root, plan, executor)
    assert failed.complete == 42 and failed.scored == 0
    assert all(
        report.attempts[0].score_error == "injected grading error"
        for report in failed.trials
    )
    original = {
        path: path.read_bytes() for path in root.glob("attempts/*/*/result.json")
    }
    monkeypatch.setattr(experiment, "score_attempt", scorer)
    repaired = run_experiment(root, plan, mode=ExperimentMode.SCORE_ONLY)
    assert repaired.complete == repaired.scored == 42
    assert repaired.dispatched == 0 and len(executor.requests) == 42
    assert all(path.read_bytes() == raw for path, raw in original.items())
    monkeypatch.setattr(
        experiment,
        "score_attempt",
        MagicMock(side_effect=AssertionError("replay must not rescore")),
    )
    replay = run_experiment(root, plan, mode=ExperimentMode.REPLAY)
    assert replay.trials == repaired.trials and replay.dispatched == 0


@pytest.mark.parametrize(
    "changed", ["crop", "prompt", "route", "split", "scorer", "code", "repeat"]
)
def test_frozen_configuration_changes_rejected_before_dispatch(
    pilot, tmp_path, changed
):
    plan, _, _ = pilot
    root = tmp_path / "run"
    run_experiment(root, plan)
    clip = plan.clips[0]
    if changed == "crop":
        clip = clip.model_copy(
            update={
                "case": clip.case.model_copy(
                    update={
                        "crop": clip.case.crop.model_copy(update={"start_frame": 1})
                    }
                )
            }
        )
    elif changed == "prompt":
        clip = clip.model_copy(
            update={
                "prompts": (
                    clip.prompts[0].model_copy(update={"text": "Changed prompt"}),
                    *clip.prompts[1:],
                )
            }
        )
    elif changed == "split":
        from evals.enums import DatasetSplit

        clip = clip.model_copy(
            update={
                "case": clip.case.model_copy(update={"split": DatasetSplit.HELD_OUT})
            }
        )
    elif changed == "scorer":
        clip = clip.model_copy(
            update={
                "scorer": clip.scorer.model_copy(
                    update={"boundary_tolerances_ms": (500,)}
                )
            }
        )
    if changed == "route":
        changed_plan = plan.model_copy(
            update={
                "routes": (
                    plan.routes[0].model_copy(
                        update={"provider": "different-provider"}
                    ),
                )
            }
        )
    elif changed == "code":
        changed_plan = plan.model_copy(update={"code_sha256": "0" * 64})
    elif changed == "repeat":
        changed_plan = plan.model_copy(update={"repeats": (1, 2)})
    else:
        changed_plan = plan.model_copy(update={"clips": (clip, *plan.clips[1:])})
    executor = CountingMock()
    with pytest.raises(ValueError):
        _run(root, changed_plan, executor)
    assert not executor.requests


@pytest.mark.parametrize(
    "asset", ["audio", "reference", "manifest", "prompt", "selection"]
)
def test_actual_input_drift_rejected(pilot, tmp_path, asset):
    plan, outputs, dataset = pilot
    root = tmp_path / "run"
    run_experiment(root, plan)
    path = {
        "audio": dataset / plan.clips[0].case.source_path,
        "reference": dataset / plan.clips[0].case.references[0].path,
        "manifest": dataset / "manifest.json",
        "prompt": outputs / "pilot-prompts.json",
        "selection": outputs / "selection.jsonl",
    }[asset]
    path.write_bytes(path.read_bytes() + b" ")
    executor = CountingMock()
    with pytest.raises(ValueError):
        _run(root, plan, executor)
    assert not executor.requests


def test_failed_retry_retains_trial_id_and_new_attempt_id(pilot, tmp_path):
    plan = _one_trial(pilot[0])
    trial = trial_ledger(plan)[0]
    failed = TrialResponse(
        result=FailedResult(
            v=1,
            id=plan.clips[0].job.id,
            status=ResultStatus.FAILED,
            error=TranscriptionError(
                code=ErrorCode.MODEL_ERROR, message="mock failure"
            ),
        ),
        usage=ModelUsage(cost_usd=0.01),
    )
    executor = CountingMock(responses=[failed])
    root = tmp_path / "run"
    first = _run(root, plan, executor)
    assert (
        first.complete == 0 and first.trials[0].attempts[0].status == TrialStatus.FAILED
    )
    assert _run(root, plan, executor).dispatched == 0
    retry = _run(root, plan, executor, retry_failed=True)
    assert retry.complete == 1 and len(retry.trials[0].attempts) == 2
    assert len({attempt.id for attempt in retry.trials[0].attempts}) == 2
    assert [request.trial_id for request in executor.requests] == [trial.id, trial.id]
    assert retry.known_model_cost_usd == 0.01


def test_unknown_cost_and_interruption_need_reconciliation(pilot, tmp_path):
    plan = _one_trial(pilot[0])
    executor = CountingMock(responses=[KeyboardInterrupt()])
    root = tmp_path / "run"
    with pytest.raises(KeyboardInterrupt):
        _run(root, plan, executor)
    blocked = _run(root, plan, executor, retry_failed=True)
    assert blocked.stop_reason == ExperimentStop.RECONCILIATION_REQUIRED
    assert len(executor.requests) == 1
    attempt = blocked.trials[0].attempts[0]
    assert attempt.missing_cost_requests == ("model-1",) and attempt.cost_usd is None
    resumed = _run(
        root, plan, executor, retry_failed=True, reconciliations={attempt.id: 0.012}
    )
    assert resumed.complete == 1 and len(executor.requests) == 2
    assert resumed.known_model_cost_usd == 0.012


def test_complete_with_unknown_charge_is_not_retried(pilot, tmp_path):
    plan = _one_trial(pilot[0])
    executor = CountingMock()
    trial = trial_ledger(plan)[0]
    request = experiment._request(trial, plan.clips[0], plan)
    response = OfflineMock()(request).model_copy(
        update={"usage": ModelUsage(cost_usd=None)}
    )
    executor.responses.append(response)
    root = tmp_path / "run"
    report = _run(root, plan, executor)
    assert (
        report.complete == 1
        and report.stop_reason == ExperimentStop.RECONCILIATION_REQUIRED
    )
    attempt = report.trials[0].attempts[0]
    reconciled = _run(
        root, plan, executor, retry_failed=True, reconciliations={attempt.id: 0.01}
    )
    assert reconciled.complete == 1 and reconciled.dispatched == 0
    assert len(executor.requests) == 1


def test_split_leakage_and_selection_duplicates(pilot):
    plan, outputs, dataset = pilot
    selection = outputs / "selection.jsonl"
    original = selection.read_text()
    selection.write_text(original + '{"recording":"0300","split":"confirmation"}\n')
    with pytest.raises(ValueError, match="duplicate recording"):
        create_pilot_plan(outputs, dataset, route=plan.routes[0])
    selection.write_text(original)
    manifest = dataset / "manifest.json"
    raw = json.loads(manifest.read_text())
    raw["cases"][-1]["group_id"] = raw["cases"][0]["group_id"]
    manifest.write_text(json.dumps(raw))
    with pytest.raises(ValueError, match="cross-split group"):
        create_pilot_plan(outputs, dataset, route=plan.routes[0])


def test_pilot_requires_available_audio_and_original_prompt_wav_hash(pilot):
    plan, outputs, dataset = pilot
    prompt_path = outputs / "pilot-prompts.json"
    prompts = json.loads(prompt_path.read_text())
    prompts["a00"]["wav_sha256"] = "0" * 64
    prompt_path.write_text(json.dumps(prompts))
    with pytest.raises(ValueError, match="WAV hash differs"):
        create_pilot_plan(outputs, dataset, route=plan.routes[0])
    (dataset / plan.clips[0].case.source_path).unlink()
    with pytest.raises(FileNotFoundError):
        create_pilot_plan(outputs, dataset, route=plan.routes[0])


def test_cross_dataset_duplicate_pcm_rejected_despite_new_headers_and_crop(
    pilot, tmp_path
):
    plan, _, dataset = pilot
    original = plan.clips[0]
    copy_root = tmp_path / "copy"
    copy_root.mkdir()
    # Same recording, different names, WAV bytes, crop and prepared PCM hash.
    source = (dataset / original.case.source_path).read_bytes() + b"trailing metadata"
    (copy_root / "copy.wav").write_bytes(source)
    crop = original.case.crop.model_copy(update={"start_frame": 8})
    prepared = prepare_audio(source, crop)
    reference = json.dumps(
        {
            "v": 1,
            "task": "chords",
            "events": [{"start": 0, "end": 0.5, "chord": "A:maj"}],
        }
    ).encode()
    (copy_root / "copy-reference.json").write_bytes(reference)
    case = original.case.model_copy(
        update={
            "recording_id": "renamed",
            "group_id": "renamed",
            "split": DatasetSplit.HELD_OUT,
            "source_path": "copy.wav",
            "source_sha256": sha256(source),
            "crop": crop,
            "prepared_pcm_sha256": prepared.pcm_sha256,
            "references": (
                original.case.references[0].model_copy(
                    update={"path": "copy-reference.json", "sha256": sha256(reference)}
                ),
            ),
        }
    )
    manifest = json.loads((dataset / "manifest.json").read_text())
    manifest.update(dataset="AAM-copy", cases=[case.model_dump(mode="json")])
    raw = json.dumps(manifest).encode()
    (copy_root / "manifest.json").write_bytes(raw)
    copy = original.model_copy(
        update={
            "dataset": "AAM-copy",
            "root": str(copy_root),
            "manifest_sha256": sha256(raw),
            "case": case,
            "job": TranscriptionJob(v=1, id=case.id, task=case.task, duration_s=0.5),
            "wav_sha256": sha256(prepared.wav),
        }
    )
    changed = plan.model_copy(update={"clips": (original, copy)})
    with pytest.raises(ValueError, match="cross-split duplicate source PCM"):
        experiment_plan.validate_experiment(changed)


def test_score_only_repairs_corrupt_grade_but_replay_rejects_tampering(pilot, tmp_path):
    plan = _one_trial(pilot[0])
    root = tmp_path / "run"
    executor = CountingMock()
    report = _run(root, plan, executor)
    attempt = root / report.trials[0].attempts[0].archive
    (attempt / "score.json").write_text("corrupt grade")
    with pytest.raises(ValueError):
        run_experiment(root, plan, mode=ExperimentMode.REPLAY)
    repaired = run_experiment(root, plan, mode=ExperimentMode.SCORE_ONLY)
    assert repaired.scored == 1 and repaired.dispatched == 0
    (attempt / "request.sha256").write_text("0" * 64)
    with pytest.raises(ValueError, match="request differs"):
        _run(root, plan, executor)
    assert len(executor.requests) == 1


def test_muted_unsigned_pcm_uses_midpoint():
    stream = io.BytesIO()
    with wave.open(stream, "wb") as audio:
        audio.setparams((2, 1, 4, 0, "NONE", "not compressed"))
        audio.writeframes(bytes(range(8)))
    with wave.open(io.BytesIO(experiment._mute(stream.getvalue())), "rb") as audio:
        assert audio.getnchannels() == 2 and audio.getnframes() == 4
        assert audio.readframes(4) == bytes([128] * 8)


def test_concurrent_run_and_ledger_tampering_rejected(pilot, tmp_path):
    plan, _, _ = pilot
    root = tmp_path / "run"
    run_experiment(root, plan)
    executor = CountingMock()
    with (root / ".lock").open("r+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with pytest.raises(ValueError, match="already running"):
            _run(root, plan, executor)
    (root / "trials.jsonl").write_text("modified ledger")
    with pytest.raises(ValueError, match="ledger differs"):
        _run(root, plan, executor)
    assert not executor.requests


def test_mock_cannot_be_resumed_as_provider_and_budget_stops_dispatch(pilot, tmp_path):
    plan, _, _ = pilot
    executor = CountingMock(execution=ExecutionKind.PROVIDER)
    with pytest.raises(ValueError, match="execution kind"):
        _run(tmp_path / "run", plan, executor)
    executor.execution = ExecutionKind.OFFLINE_MOCK
    first_trial = trial_ledger(plan)[0]
    clip = next(clip for clip in plan.clips if clip.case.id == first_trial.case_id)
    response = OfflineMock()(experiment._request(first_trial, clip, plan))
    executor.responses.append(
        response.model_copy(update={"usage": ModelUsage(cost_usd=0.5)})
    )
    report = run_experiment(
        tmp_path / "budget",
        plan,
        mode=ExperimentMode.RUN,
        executor=executor,
        budget_usd=0.1,
        estimated_attempt_cost_usd=0.01,
    )
    assert report.dispatched == len(executor.requests) == 1
    assert report.stop_reason == ExperimentStop.BUDGET_LIMIT


def test_cli_drives_same_plan_offline(pilot, tmp_path, monkeypatch, capsys):
    _, outputs, dataset = pilot
    frozen = tmp_path / "frozen.json"
    root = tmp_path / "run"
    monkeypatch.setattr(
        "sys.argv",
        ["evals.batch", "pilot", str(outputs), str(dataset), str(frozen), "--mock"],
    )
    batch.main()
    assert json.loads(capsys.readouterr().out)["trials"] == 42
    for mode, extra, expected in (
        ("preview", [], 0),
        ("mock", ["--stop-after", "21"], 21),
        ("mock", [], 42),
        ("replay", [], 42),
        ("score-only", [], 42),
    ):
        monkeypatch.setattr(
            "sys.argv",
            [
                "evals.batch",
                "experiment",
                str(frozen),
                str(root),
                "--mode",
                mode,
                *extra,
            ],
        )
        batch.main()
        assert json.loads(capsys.readouterr().out)["complete"] == expected
    assert len(list(root.glob("attempts/*/*/result.json"))) == 42
    for path in root.glob("attempts/*/*"):
        metadata, _, result = read_attempt(path)
        assert result is not None and metadata.trial_id == path.parent.name


def test_code_identity_includes_working_file_changes(pilot, monkeypatch):
    plan, _, _ = pilot
    revision, digest = experiment_plan.code_identity()
    monkeypatch.setattr(experiment_plan, "code_identity", lambda: (revision, "0" * 64))
    assert digest == plan.code_sha256
    with pytest.raises(ValueError, match="working files changed"):
        experiment_plan.validate_experiment(plan)
