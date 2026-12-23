import json
import os
import shutil
import socket
import subprocess
import sys
import time
from unittest.mock import MagicMock

import pytest
from spending_helpers import SyntheticAuthority, policy_for
from test_transcription import (
    FixtureSandbox,
    RecordingTransport,
    _json_prediction,
    _reply,
    _single,
)
from test_transcription import transcription_plan as transcription_plan

from evals import batch
from evals.enums import ExperimentMode, ExperimentStop
from evals.experiment import run_experiment
from evals.experiment_queue import run_queue
from evals.registry import ExperimentRegistry
from evals.requests import MAX_RESPONSE_BYTES
from evals.transcription import TranscriptionExecutor
from runner.enums import TranscriptionMode


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.setattr(
        socket, "socket", MagicMock(side_effect=AssertionError("network disabled"))
    )


def execute(root, plan, executor=None, **kwargs):
    return run_experiment(
        root,
        plan,
        mode=ExperimentMode.RUN,
        executor=executor or TranscriptionExecutor(transport=RecordingTransport()),
        budget_usd=1,
        estimated_attempt_cost_usd=0.01,
        **kwargs,
    )


def test_registered_experiment_refuses_a_second_archive(transcription_plan, tmp_path):
    plan = _single(transcription_plan)
    original = execute(tmp_path / "original", plan)
    transport = RecordingTransport()
    with pytest.raises(ValueError, match="already registered"):
        execute(
            tmp_path / "accidental-copy",
            plan,
            TranscriptionExecutor(transport=transport),
        )
    assert original.complete == 1 and not transport.bodies


@pytest.mark.parametrize(
    "point",
    [
        "before-dispatch",
        "after-intent",
        "after-send",
        "after-response",
        "after-turn",
        "during-grade",
        "torn-journal",
    ],
)
def test_process_death_does_not_repeat_requests(transcription_plan, tmp_path, point):
    plan = _single(transcription_plan)
    saved = tmp_path / "plan.json"
    saved.write_text(plan.model_dump_json())
    root = tmp_path / "run"
    calls = tmp_path / "calls.jsonl"
    result = subprocess.run(
        [
            sys.executable,
            "tests/experiment_worker.py",
            str(saved),
            str(root),
            str(calls),
            point,
        ],
        capture_output=True,
        text=True,
        timeout=30,
        env=os.environ.copy(),
    )
    assert result.returncode == 81, result.stdout + result.stderr
    before = calls.read_text().splitlines() if calls.exists() else []
    transport = RecordingTransport()
    report = execute(root, plan, TranscriptionExecutor(transport=transport))
    if point in ("after-intent", "after-send"):
        assert report.stop_reason == ExperimentStop.RECONCILIATION_REQUIRED
        assert not transport.bodies and report.complete == 0
    else:
        assert report.complete == report.scored == 1
        assert len(before) + len(transport.bodies) == 1
        assert len(transport.bodies) == (1 if point == "before-dispatch" else 0)
        if point == "torn-journal":
            assert len(list(root.glob("attempts/*/*/journal-tail-*.txt"))) == 1


def test_actual_second_worker_is_blocked_and_sigkill_does_not_resend(
    transcription_plan, tmp_path
):
    plan = _single(transcription_plan)
    frozen = tmp_path / "plan.json"
    frozen.write_text(plan.model_dump_json())
    root = tmp_path / "run"
    calls = tmp_path / "calls.jsonl"
    with subprocess.Popen(
        [
            sys.executable,
            "tests/experiment_worker.py",
            str(frozen),
            str(root),
            str(calls),
            "hold-lock",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    ) as worker:
        try:
            deadline = time.monotonic() + 15
            while (
                not calls.exists()
                and worker.poll() is None
                and time.monotonic() < deadline
            ):
                time.sleep(0.02)
            assert calls.exists()
            transport = RecordingTransport()
            with pytest.raises(ValueError, match="already running"):
                execute(
                    tmp_path / "second",
                    plan,
                    TranscriptionExecutor(transport=transport),
                )
            assert not transport.bodies
        finally:
            worker.kill()
            worker.wait(timeout=5)
    report = execute(root, plan)
    assert (
        report.dispatched == 0
        and report.stop_reason == ExperimentStop.RECONCILIATION_REQUIRED
    )
    assert len(calls.read_text().splitlines()) == 1


def test_one_registry_lock_excludes_other_archives(transcription_plan, tmp_path):
    plan = _single(transcription_plan)
    transport = RecordingTransport()
    with ExperimentRegistry(), pytest.raises(ValueError, match="already running"):
        execute(tmp_path / "second", plan, TranscriptionExecutor(transport=transport))
    assert not transport.bodies


def test_queue_stops_at_21_and_resumes_two_experiments(transcription_plan, tmp_path):
    first = transcription_plan
    second = transcription_plan.model_copy(
        update={
            "experiment_id": "repeatability",
            "repeats": (1, 2, 3, 4),
            "clips": tuple(
                clip.model_copy(update={"prompts": (clip.prompts[0],)})
                for clip in transcription_plan.clips
            ),
        }
    )
    plans = []
    for index, plan in enumerate((first, second)):
        path = tmp_path / f"plan-{index}.json"
        path.write_text(plan.model_dump_json())
        plans.append(path.name)
    config = tmp_path / "queue-config.json"
    config.write_text(json.dumps({"v": 1, "plans": plans}))
    transport = RecordingTransport()
    root = tmp_path / "queue"
    executor = TranscriptionExecutor(transport=transport)
    partial = run_queue(
        config,
        root,
        mode=ExperimentMode.RUN,
        executor=executor,
        budget_usd=1,
        estimated_attempt_cost_usd=0.01,
        max_trials=21,
        spending_policy=policy_for((first, second), total="1", per_experiment="1"),
        spending_authority=SyntheticAuthority(),
    )
    assert sum(r.complete for r in partial.experiments) == len(transport.bodies) == 21
    originals = {
        path: path.read_bytes()
        for path in root.glob("experiments/*/attempts/*/*/result.json")
    }
    finished = run_queue(
        config,
        root,
        mode=ExperimentMode.RUN,
        executor=executor,
        budget_usd=1,
        estimated_attempt_cost_usd=0.01,
        spending_policy=policy_for((first, second), total="1", per_experiment="1"),
        spending_authority=SyntheticAuthority(),
    )
    assert finished.stop_reason == ExperimentStop.FINISHED
    assert [r.complete for r in finished.experiments] == [42, 24]
    assert len(transport.bodies) == 66
    assert all(path.read_bytes() == raw for path, raw in originals.items())
    replay = run_queue(config, root, mode=ExperimentMode.REPLAY)
    scored = run_queue(config, root, mode=ExperimentMode.SCORE_ONLY)
    assert sum(r.dispatched for r in replay.experiments + scored.experiments) == 0
    assert len(transport.bodies) == 66
    attempts = list(root.glob("experiments/*/attempts/*/*/requests/*/intent.json"))
    assert len(attempts) == 66
    identities = [
        (
            json.loads(path.read_text())["trial_id"],
            json.loads(path.read_text())["attempt_id"],
            json.loads(path.read_text())["call_id"],
        )
        for path in attempts
    ]
    assert len(set(identities)) == 66
    grade = next(root.glob("experiments/*/attempts/*/*/score.json"))
    grade.write_text("corrupt grade")
    repaired = run_queue(config, root, mode=ExperimentMode.SCORE_ONLY)
    assert sum(r.scored for r in repaired.experiments) == 66
    assert len(transport.bodies) == 66


def test_public_queue_cli_preserves_ids_across_restart(
    pilot, tmp_path, monkeypatch, capsys
):
    plan = pilot[0]
    frozen = tmp_path / "plan.json"
    frozen.write_text(plan.model_dump_json())
    config = tmp_path / "queue.json"
    config.write_text(json.dumps({"v": 1, "plans": [frozen.name]}))
    root = tmp_path / "queue-run"
    args = ["evals.batch", "queue", str(config), str(root), "--mode", "mock"]
    monkeypatch.setattr(sys, "argv", [*args, "--stop-after", "21"])
    batch.main()
    first = json.loads(capsys.readouterr().out)
    assert first["experiments"][0]["complete"] == 21
    monkeypatch.setattr(sys, "argv", args)
    batch.main()
    second = json.loads(capsys.readouterr().out)
    assert second["experiments"][0]["complete"] == 42
    assert second["experiments"][0]["dispatched"] == 21
    assert (
        len(list(root.glob("experiments/*/attempts/*/*/requests/*/intent.json"))) == 42
    )


@pytest.mark.parametrize("remove", ["archive", "trial", "intent"])
def test_missing_dispatch_evidence_cannot_be_treated_as_pending(
    transcription_plan, tmp_path, remove
):
    plan = _single(transcription_plan)
    root = tmp_path / "run"
    execute(root, plan)
    intent = next(root.glob("attempts/*/*/requests/*/intent.json"))
    if remove == "archive":
        shutil.rmtree(root)
    elif remove == "trial":
        shutil.rmtree(intent.parents[3])
    else:
        intent.unlink()
    transport = RecordingTransport()
    with pytest.raises(ValueError, match="missing"):
        execute(root, plan, TranscriptionExecutor(transport=transport))
    assert not transport.bodies


@pytest.mark.parametrize(
    "failure", ["none", "malformed-usage", "rejection", "read-timeout", "oversized"]
)
def test_real_transport_retains_early_receipt_and_raw_evidence(
    transcription_plan, tmp_path, monkeypatch, failure
):
    plan = _single(transcription_plan)
    raw = json.loads(_reply(text=_json_prediction(), cost=0.007))
    raw["id"] = "synthetic-generation"
    if failure == "malformed-usage":
        raw["usage"]["input_tokens"] = "invalid"
    body = json.dumps(raw).encode()
    if failure == "oversized":
        body = b" " * (MAX_RESPONSE_BYTES + 1)
    response = MagicMock()
    response.status = 429 if failure == "rejection" else 200
    response.getheader.return_value = "synthetic-generation"
    if failure == "read-timeout":
        response.read.side_effect = TimeoutError("read timed out after headers")
    else:
        response.read.return_value = body
    connection = MagicMock()
    connection.getresponse.return_value = response
    monkeypatch.setattr(
        "evals.transcription_model.HTTPSConnection", MagicMock(return_value=connection)
    )
    monkeypatch.setenv("OPENROUTER_API_KEY", "synthetic-key")
    root = tmp_path / "run"
    report = execute(root, plan, TranscriptionExecutor())
    archive = next(root.glob("attempts/*/*/requests/*"))
    receipt = json.loads((archive / "receipt.json").read_text())
    assert receipt["generation_id"] == "synthetic-generation"
    if failure != "read-timeout":
        assert (archive / "response.bin").read_bytes() == body
        assert (archive / "response.bin").stat().st_mode & 0o777 == 0o600
    if failure in ("none", "malformed-usage"):
        assert report.known_model_cost_usd == 0.007
        assert report.complete == (1 if failure == "none" else 0)
    else:
        assert report.stop_reason == ExperimentStop.RECONCILIATION_REQUIRED
    again = execute(root, plan, TranscriptionExecutor())
    assert again.dispatched == 0
    assert connection.request.call_count == 1 and connection.close.call_count == 1


@pytest.mark.parametrize(
    "failure", ["invalid-json", "wrong-model", "wrong-provider", "bad-usage", "timeout"]
)
def test_faults_preserve_evidence_and_never_auto_retry(
    transcription_plan, tmp_path, failure
):
    plan = transcription_plan.model_copy(
        update={
            "clips": (
                transcription_plan.clips[0].model_copy(
                    update={"prompts": transcription_plan.clips[0].prompts[:2]}
                ),
            )
        }
    )
    raw = json.loads(
        _reply(
            text="garbage" if failure == "invalid-json" else _json_prediction(),
            model="other/model" if failure == "wrong-model" else plan.routes[0].model,
        )
    )
    if failure == "wrong-provider":
        raw["openrouter_metadata"] = {
            "endpoints": {"available": [{"selected": True, "provider": "Unexpected"}]}
        }
    if failure == "bad-usage":
        raw["usage"]["input_tokens"] = "invalid"
    transport = RecordingTransport(replies=[json.dumps(raw).encode()])
    if failure == "timeout":

        def transport(body, timeout):
            raise TimeoutError("ambiguous timeout")

    executor = TranscriptionExecutor(transport=transport)
    root = tmp_path / "run"
    if failure == "bad-usage":
        from evals.parsers import parse_saved_response

        turn = parse_saved_response(json.dumps(raw).encode(), direct=True)
        executor = TranscriptionExecutor(transport=lambda body, timeout: turn)
    report = execute(root, plan, executor)
    if failure in ("wrong-model", "wrong-provider"):
        assert (
            report.stop_reason == ExperimentStop.ROUTE_CHANGED
            and report.dispatched == 1
        )
    elif failure == "timeout":
        assert (
            report.stop_reason == ExperimentStop.RECONCILIATION_REQUIRED
            and report.dispatched == 1
        )
    elif failure == "bad-usage":
        assert report.failed == 2 and report.complete == 0
    else:
        assert report.failed == 1 and report.complete == 1
    again = execute(root, plan, executor)
    assert again.dispatched == 0
    intents = list(root.glob("attempts/*/*/requests/*/intent.json"))
    assert len(intents) == report.dispatched


def test_interrupted_agent_is_not_replayed(transcription_plan, tmp_path):
    plan = _single(transcription_plan, mode=TranscriptionMode.PYTHON)
    sandbox = FixtureSandbox()
    transport = RecordingTransport(
        replies=[_reply(action={"name": "run_python", "code": "pass"})]
    )
    calls = []

    def interrupted(body, timeout):
        calls.append(body)
        if len(calls) > 1:
            raise TimeoutError("ambiguous second call")
        return transport(body, timeout)

    root = tmp_path / "agent"
    report = execute(
        root,
        plan,
        TranscriptionExecutor(transport=interrupted, create_sandbox=lambda: sandbox),
    )
    assert len(calls) == 2 and len(sandbox.commands) == 1
    again = execute(root, plan)
    assert (
        again.dispatched == 0
        and again.stop_reason
        == report.stop_reason
        == ExperimentStop.RECONCILIATION_REQUIRED
    )
    assert len(calls) == 2 and len(sandbox.commands) == 1 and sandbox.terminated


@pytest.mark.parametrize("point", ["after-intent", "after-send", "after-turn"])
def test_multiturn_process_death_rebuilds_resources_without_resending(
    transcription_plan, tmp_path, point
):
    plan = _single(transcription_plan, mode=TranscriptionMode.DIRECT_MULTITURN)
    saved = tmp_path / "plan.json"
    saved.write_text(plan.model_dump_json())
    root = tmp_path / "run"
    calls = tmp_path / "calls.jsonl"
    result = subprocess.run(
        [
            sys.executable,
            "tests/experiment_worker.py",
            str(saved),
            str(root),
            str(calls),
            point,
        ],
        capture_output=True,
        text=True,
        timeout=30,
        env=os.environ.copy(),
    )
    assert result.returncode == 81, result.stdout + result.stderr
    assert not list(root.glob("attempts/*/*/resources.json"))
    before = calls.read_bytes() if calls.exists() else b""
    transport = RecordingTransport()
    report = execute(root, plan, TranscriptionExecutor(transport=transport))
    assert not transport.bodies and report.complete == 0
    assert (calls.read_bytes() if calls.exists() else b"") == before
    resources = report.trials[0].attempts[0].resources
    assert (
        resources is not None
        and resources.interrupted
        and not resources.elapsed_complete
    )
    assert resources.model_requests == 1
    assert resources.unanswered_requests == (0 if point == "after-turn" else 1)
    assert resources.usage.output_tokens == (16 if point == "after-turn" else None)
    assert resources.usage.cost_usd == (0.001 if point == "after-turn" else None)
    assert report.unresolved == (0 if point == "after-turn" else 1)
