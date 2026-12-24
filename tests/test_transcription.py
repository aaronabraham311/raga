import base64
import io
import json
import shutil
import socket
import wave
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from evals import batch, experiment
from evals.enums import ExecutionKind, ExperimentMode, ExperimentStop
from evals.experiment import run_experiment
from evals.experiment_plan import create_experiment_plan, trial_ledger
from evals.parsers import parse_direct_revision
from evals.schemas import ModelRoute, SharedTrialTrace
from evals.spending.guard import sandbox_allowance
from evals.transcription import (
    CANDIDATE_PATH,
    EXCERPT_PATH,
    TranscriptionExecutor,
    _listen,
    instructions,
)
from evals.transcription_audio import listening_excerpt
from evals.transcription_model import provider_request
from runner.controller import OUTPUT_PATH, PREDICTION_PATH
from runner.enums import (
    AgentInputMode,
    AgentTool,
    ErrorCode,
    ListeningSource,
    TraceEventKind,
    TranscriptionMode,
    TranscriptionTask,
)
from runner.models import OpenRouterModel
from runner.parsers import parse_prediction, parse_transcription_turn
from runner.sandbox import MAX_READ_BYTES
from runner.schemas import (
    AgentLimits,
    CompletedResult,
    FailedResult,
    Listen,
    RouteCapabilities,
)
from runner.tracing import read_attempt

BASE = "Transcribe the synthetic clip with clip-relative seconds."
CORRECT = [
    {"start": 0, "end": 0.5, "chord": "C"},
    {"start": 0.5, "end": 1, "chord": "G"},
]
WRONG = [
    {"start": 0, "end": 0.5, "chord": "Cm"},
    {"start": 0.5, "end": 1, "chord": "Gm"},
]
SHIFTED = [
    {"start": 0, "end": 0.625, "chord": "C"},
    {"start": 0.625, "end": 1, "chord": "G"},
]
DRAFTS = {
    "A": None,
    "T": [0, 0.5, 1],
    "L": ["C", "G"],
    "F": CORRECT,
    "W": WRONG,
    "S": SHIFTED,
    "M": CORRECT,
}


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.setattr(
        socket, "socket", MagicMock(side_effect=AssertionError("network disabled"))
    )


def _route(**changes):
    capabilities = RouteCapabilities(
        model="google/gemini-4-carbon",
        provider="Google",
        native_audio=True,
        tools=True,
        reasoning_efforts=("low",),
        max_output_tokens=3000,
        source="synthetic endpoint snapshot",
    )
    return ModelRoute(
        model=capabilities.model,
        provider=capabilities.provider,
        capabilities=capabilities,
        permit_audio_transfer=True,
        permit_sandbox_transfer=True,
    ).model_copy(update=changes)


@pytest.fixture
def transcription_plan(pilot):
    plan, outputs, _ = pilot
    clips = []
    for clip in plan.clips:
        prompts = tuple(
            prompt.model_copy(
                update={
                    "text": BASE
                    if DRAFTS[prompt.condition] is None
                    else BASE + "\nDraft: " + json.dumps(DRAFTS[prompt.condition])
                }
            )
            for prompt in clip.prompts
        )
        clips.append(clip.model_copy(update={"prompts": prompts}))
    return plan.model_copy(
        update={
            "clips": tuple(clips),
            "routes": (_route(),),
            "execution": ExecutionKind.PROVIDER,
        }
    )


def _json_prediction(chords=CORRECT):
    return json.dumps({"v": 1, "task": "chords", "events": chords})


def _reply(*, text=None, action=None, model="google/gemini-4-carbon", cost=0.001):
    assert text is not None or action is not None
    output = (
        [{"type": "message", "content": [{"type": "output_text", "text": text}]}]
        if text is not None
        else [
            {
                "type": "function_call",
                "name": (action or {})["name"],
                "arguments": json.dumps(
                    {
                        key: value
                        for key, value in (action or {}).items()
                        if key != "name"
                    }
                ),
            }
        ]
    )
    return json.dumps(
        {
            "status": "completed",
            "model": model,
            "usage": {"input_tokens": 100, "output_tokens": 16, "cost": cost},
            "output": output,
        }
    ).encode()


@dataclass
class RecordingTransport:
    replies: list[bytes] = field(default_factory=list)
    bodies: list[dict] = field(default_factory=list)

    def __call__(self, body, timeout):
        assert 0 < timeout <= 300
        self.bodies.append(body)
        raw = self.replies.pop(0) if self.replies else _reply(text=_json_prediction())
        return parse_transcription_turn(raw, direct="tools" not in body)


def _run(root, plan, executor):
    return run_experiment(
        root,
        plan,
        mode=ExperimentMode.RUN,
        executor=executor,
        budget_usd=1,
        estimated_attempt_cost_usd=0.01,
    )


def test_all_42_pilot_wire_payloads_only_contain_intended_evidence(
    transcription_plan, tmp_path
):
    plan = transcription_plan
    transport = RecordingTransport()
    factory = MagicMock(
        side_effect=AssertionError("direct trial must not create sandbox")
    )
    executor = TranscriptionExecutor(transport=transport, create_sandbox=factory)
    root = tmp_path / "run"
    report = _run(root, plan, executor)
    assert (
        report.complete
        == report.scored
        == report.dispatched
        == len(transport.bodies)
        == 42
    )
    assert report.known_model_cost_usd == pytest.approx(0.042)
    factory.assert_not_called()
    for trial, body in zip(trial_ledger(plan), transport.bodies, strict=True):
        clip = next(clip for clip in plan.clips if clip.case.id == trial.case_id)
        condition = trial.condition
        assert (
            "tools" not in body
            and "tool_choice" not in body
            and "parallel_tool_calls" not in body
        )
        content = body["input"][0]["content"]
        assert [part["type"] for part in content] == ["input_audio", "input_text"]
        prompt, history = content[1]["text"].split("\n[]")
        assert history == ""
        if condition == "A":
            assert prompt == BASE
        else:
            base, draft = prompt.split("\nDraft: ")
            assert base == BASE and json.loads(draft) == DRAFTS[condition]
        wav = base64.b64decode(content[0]["audio_url"].split(",")[1])
        with wave.open(io.BytesIO(wav), "rb") as audio:
            assert audio.getnframes() == 16 and audio.getframerate() == 16
            pcm = audio.readframes(16)
            assert (pcm == bytes(32)) == (condition == "M")
        if condition != "M":
            assert experiment.sha256(wav) == clip.wav_sha256
        assert body["model"] == plan.routes[0].model
        assert body["provider"]["only"] == ["Google"]
        assert body["provider"]["allow_fallbacks"] is False
        wire = json.dumps(body)
        assert "A:maj" not in wire and "private-" not in wire
        assert clip.case.recording_id not in wire and clip.root not in wire
    assert _run(root, plan, executor).dispatched == 0
    assert len(transport.bodies) == 42
    for mode in (ExperimentMode.REPLAY, ExperimentMode.SCORE_ONLY):
        assert run_experiment(root, plan, mode=mode).dispatched == 0


def _single(
    plan, *, mode=TranscriptionMode.DIRECT, include_audio=True, prompt=None, mute=False
):
    clip = plan.clips[0]
    condition = clip.prompts[0].model_copy(
        update={
            "mode": mode,
            "include_audio": include_audio,
            "mute_audio": mute,
            "text": prompt or BASE,
        }
    )
    return plan.model_copy(
        update={"clips": (clip.model_copy(update={"prompts": (condition,)}),)}
    )


def test_followup_muted_wrong_draft_and_text_without_audio(
    transcription_plan, tmp_path
):
    wrong = BASE + "\nDraft: " + json.dumps(WRONG)
    bodies = []
    for index, (include_audio, mute) in enumerate(
        ((True, False), (True, True), (False, False))
    ):
        plan = _single(
            transcription_plan, include_audio=include_audio, mute=mute, prompt=wrong
        ).model_copy(update={"experiment_id": f"control-{index}"})
        transport = RecordingTransport()
        _run(tmp_path / str(index), plan, TranscriptionExecutor(transport=transport))
        bodies.append(transport.bodies[0])
    assert [body["input"][0]["content"][-1]["text"] for body in bodies] == [
        wrong + "\n[]"
    ] * 3
    assert [part["type"] for part in bodies[-1]["input"][0]["content"]] == [
        "input_text"
    ]
    assert "input_audio" not in json.dumps(
        bodies[-1]
    ) and "audio_url" not in json.dumps(bodies[-1])
    with wave.open(
        io.BytesIO(
            base64.b64decode(
                bodies[1]["input"][0]["content"][0]["audio_url"].split(",")[1]
            )
        ),
        "rb",
    ) as audio:
        assert audio.getnframes() == 16 and audio.readframes(16) == bytes(32)


@pytest.mark.parametrize("mode", [ExperimentMode.PREVIEW, ExperimentMode.RUN])
@pytest.mark.parametrize(
    "change",
    [
        "no_snapshot",
        "provider",
        "audio",
        "tools",
        "reasoning",
        "transfer",
        "sandbox_transfer",
        "endpoint",
        "tokens",
    ],
)
def test_unsupported_carbon_route_fails_preview_and_execution_before_requests(
    transcription_plan, tmp_path, mode, change
):
    route = _route()
    capabilities = route.capabilities
    if change == "no_snapshot":
        route = route.model_copy(update={"capabilities": None})
    elif change == "provider":
        route = route.model_copy(update={"provider": "different"})
    elif change == "audio":
        route = route.model_copy(
            update={
                "capabilities": capabilities.model_copy(update={"native_audio": False})
            }
        )
    elif change == "tools":
        route = route.model_copy(
            update={"capabilities": capabilities.model_copy(update={"tools": False})}
        )
    elif change == "reasoning":
        route = route.model_copy(update={"reasoning_effort": "high"})
    elif change == "transfer":
        route = route.model_copy(update={"permit_audio_transfer": False})
    elif change == "sandbox_transfer":
        route = route.model_copy(update={"permit_sandbox_transfer": False})
    elif change == "endpoint":
        route = route.model_copy(
            update={
                "capabilities": capabilities.model_copy(update={"responses_api": False})
            }
        )
    else:
        route = route.model_copy(update={"max_output_tokens": 3001})
    plan = _single(transcription_plan, mode=TranscriptionMode.PYTHON_LISTEN).model_copy(
        update={"routes": (route,)}
    )
    transport, factory = MagicMock(), MagicMock()
    with pytest.raises(ValueError):
        run_experiment(
            tmp_path / "run",
            plan,
            mode=mode,
            executor=TranscriptionExecutor(transport=transport, create_sandbox=factory),
            budget_usd=1,
            estimated_attempt_cost_usd=0.01,
        )
    transport.assert_not_called()
    factory.assert_not_called()
    assert not (tmp_path / "run").exists()


def test_supported_carbon_preview_and_execution_route_is_identical(
    transcription_plan, tmp_path
):
    plan = _single(transcription_plan)
    run_experiment(tmp_path / "run", plan)
    trial = trial_ledger(plan)[0]
    request = experiment._request(trial, plan.clips[0], plan)
    expected = provider_request(
        request,
        "instructions",
        request.prompt,
        audio=request.audio,
        max_output_tokens=request.route.max_output_tokens,
    )
    transport = RecordingTransport()
    _run(tmp_path / "run", plan, TranscriptionExecutor(transport=transport))
    assert {
        key: transport.bodies[0][key]
        for key in ("provider", "model", "reasoning", "max_output_tokens")
    } == {
        key: expected[key]
        for key in ("provider", "model", "reasoning", "max_output_tokens")
    }
    legacy = OpenRouterModel(
        route_model := request.route.model,
        provider=request.route.provider,
        capabilities=request.route.capabilities,
    )
    assert legacy.name == route_model
    assert (
        legacy.validate_route(native_audio=True, max_output_tokens=3000).model_dump(
            mode="json"
        )
        == expected["provider"]
    )


@pytest.mark.parametrize(
    "text",
    [
        "not json",
        "```json\n{}\n```",
        '{"events":[]}',
        '{"events":[],"events":[]}',
        '{"v":1,"task":"chords","events":[{"start":0,"end":1,"chord":"C"}],"capo":0}',
    ],
)
def test_malformed_direct_output_retains_usage_latency_and_safe_failure(
    transcription_plan, tmp_path, text
):
    plan = _single(transcription_plan)
    transport = RecordingTransport(replies=[_reply(text=text)])
    report = _run(tmp_path / "run", plan, TranscriptionExecutor(transport=transport))
    attempt = report.trials[0].attempts[0]
    assert (
        report.complete == 0
        and attempt.reported_cost_usd == 0.001
        and attempt.latency_s >= 0
    )
    archive = tmp_path / "run" / attempt.archive
    _, events, result = read_attempt(archive)
    assert isinstance(result, FailedResult)
    assert result.error.code == ErrorCode.INVALID_PREDICTION
    assert any(event.kind == TraceEventKind.VALIDATION_ERROR for event in events)
    shared = SharedTrialTrace.model_validate_json(
        (archive / "shareable.json").read_bytes()
    )
    assert shared.events and "PRIVATE_ANSWER_SENTINEL" not in shared.model_dump_json()


class FixtureSandbox:
    sandbox_id = "synthetic-sandbox"
    image_revision = "synthetic-image"

    def __init__(self):
        self.files = {}
        self.commands = []
        self.submissions = [
            _json_prediction(WRONG).encode(),
            _json_prediction().encode(),
        ]
        self.terminated = False

    def upload(self, path, data):
        self.files[path] = data

    def run_cell(self, code, output, limit):
        raise AssertionError("persistent execution was not configured")

    def run(self, *command):
        self.commands.append(command)
        if len(command) > 4 and command[3] == CANDIDATE_PATH:
            self.files[EXCERPT_PATH] = listening_excerpt(
                next(iter(self.files.values())),
                float(command[5]),
                float(command[6]),
                float(command[7]),
            )
            return 0
        self.files[OUTPUT_PATH] = b"PRIVATE_TOOL_ANSWER; api_key=synthetic-secret"
        return 0

    def read(self, path, *, max_bytes=MAX_READ_BYTES):
        if path == PREDICTION_PATH:
            return self.submissions.pop(0)
        if path == CANDIDATE_PATH:
            return next(iter(self.files.values()))
        return self.files[path]

    def terminate(self):
        self.terminated = True


@pytest.mark.parametrize("listening", [False, True])
def test_matched_agent_conditions_preserve_first_and_revision_and_distinct_tools(
    transcription_plan, tmp_path, listening
):
    mode = TranscriptionMode.PYTHON_LISTEN if listening else TranscriptionMode.PYTHON
    plan = _single(transcription_plan, mode=mode, include_audio=False)
    actions = [
        {"name": "run_python", "code": "print('PRIVATE_CODE_ANSWER')"},
        {"name": "submit"},
    ]
    if listening:
        actions.append(
            {"name": "listen", "source": "candidate", "start": 0.25, "end": 0.75}
        )
    actions.append({"name": "submit"})
    transport = RecordingTransport(
        replies=[_reply(action=action) for action in actions]
    )
    sandbox = FixtureSandbox()
    factory = MagicMock(return_value=sandbox)
    root = tmp_path / "run"
    report = _run(
        root, plan, TranscriptionExecutor(transport=transport, create_sandbox=factory)
    )
    assert report.complete == report.scored == 1
    factory.assert_called_once()
    assert sandbox.terminated and len(sandbox.commands) == (2 if listening else 1)
    archive = root / report.trials[0].attempts[0].archive
    job = plan.clips[0].job
    assert (
        json.loads((archive / "first-prediction.json").read_text())["events"] == WRONG
    )
    assert (
        json.loads((archive / "revised-prediction.json").read_text())["events"]
        == CORRECT
    )
    saved_result = read_attempt(archive)[2]
    assert isinstance(saved_result, CompletedResult)
    assert (
        parse_prediction(job, (archive / "revised-prediction.json").read_bytes())
        == saved_result.prediction
    )
    bodies = transport.bodies
    assert [body["max_output_tokens"] for body in bodies] == [
        3000 - 16 * index for index in range(len(actions))
    ]
    assert all(body["model"] == plan.routes[0].model for body in bodies)
    assert (
        all("listen" in [tool["name"] for tool in body["tools"]] for body in bodies)
        == listening
    )
    assert "input_audio" not in json.dumps(bodies[0])
    if listening:
        content = bodies[-1]["input"][0]["content"]
        wav = base64.b64decode(content[0]["audio_url"].split(",")[1])
        with wave.open(io.BytesIO(wav), "rb") as audio:
            assert audio.getnframes() == 8 and audio.getframerate() == 16
        assert "start=0.25 end=0.75" in content[-1]["text"]
    else:
        assert "input_audio" not in json.dumps(bodies)
    shared_bytes = (archive / "shareable.json").read_bytes()
    shared = SharedTrialTrace.model_validate_json(shared_bytes)
    tools = [
        event.tool for event in shared.events if event.kind == TraceEventKind.TOOL_CALL
    ]
    assert tools == [AgentTool(action["name"]) for action in actions]
    assert sum(
        event.usage.cost_usd or 0 for event in shared.events if event.usage
    ) == pytest.approx(0.001 * len(actions))
    for forbidden in (
        b"PRIVATE_CODE_ANSWER",
        b"PRIVATE_TOOL_ANSWER",
        b"api_key",
        b"Draft:",
        b"data:audio",
        b"private-",
    ):
        assert forbidden not in shared_bytes


@pytest.mark.parametrize("start,end", [(0, 26), (0.75, 0.25), (0, 1.1)])
def test_listen_bounds_and_timeline_reject_before_audio_transfer(
    transcription_plan, start, end
):
    plan = _single(transcription_plan, mode=TranscriptionMode.PYTHON_LISTEN)
    request = experiment._request(trial_ledger(plan)[0], plan.clips[0], plan)
    sandbox = MagicMock()
    with pytest.raises(ValueError):
        _listen(
            request,
            sandbox,
            Listen(source=ListeningSource.CANDIDATE, start=start, end=end),
        )
    sandbox.read.assert_not_called()


def test_followup_example_reuses_identical_prompts_and_matched_budgets(pilot, tmp_path):
    plan, outputs, dataset = pilot
    config = json.loads(
        (
            Path(__file__).parents[1] / "evals/examples/guidance-followup.json"
        ).read_text()
    )
    config["datasets"] = [
        {
            "dataset": "AAM",
            "root": str(dataset),
            "split": "development",
            "recording_ids": [plan.clips[0].case.recording_id],
            "prompts": str(outputs / "pilot-prompts.json"),
        }
    ]
    config["inputs"] = [str(outputs / "selection.jsonl")]
    path = tmp_path / "followup.json"
    path.write_text(json.dumps(config))
    frozen = create_experiment_plan(path)
    prompts = {prompt.condition: prompt for prompt in frozen.clips[0].prompts}
    originals = {prompt.condition: prompt for prompt in plan.clips[0].prompts}
    assert prompts["wrong-muted"].text == originals["W"].text
    assert prompts["draft-text"].text == originals["F"].text
    assert prompts["draft-text"].include_audio is False
    assert (
        prompts["python"].text == prompts["python-listen"].text == originals["A"].text
    )
    assert len(frozen.routes) == 1
    for trial in trial_ledger(frozen):
        request = experiment._request(trial, frozen.clips[0], frozen)
        if trial.condition == "draft-text":
            assert request.audio is None and request.sandbox_audio is None
        elif trial.condition in ("python", "python-listen"):
            assert request.audio is None and request.sandbox_audio is not None


@pytest.mark.parametrize("supported", [False, True])
@pytest.mark.parametrize("execute", [False, True])
def test_legacy_carbon_batch_uses_the_adapter_validator(
    transcription_plan, tmp_path, monkeypatch, supported, execute
):
    route = _route()
    capability = route.capabilities
    assert capability is not None
    supported_model = OpenRouterModel(
        route.model, provider=route.provider, capabilities=capability
    )
    plan = batch.create_plan(
        [Path(transcription_plan.clips[0].root)],
        split=transcription_plan.clips[0].case.split,
        limit_per_dataset=1,
        model=supported_model,
        input_mode=AgentInputMode.AUDIO_AND_TOOLS,
        limits=AgentLimits(max_output_tokens=3000),
    )
    model = (
        supported_model
        if supported
        else OpenRouterModel(
            route.model,
            provider=route.provider,
            capabilities=capability.model_copy(update={"native_audio": False}),
        )
    )
    factory = MagicMock(side_effect=AssertionError("sandbox must not be created"))
    if not supported:
        with pytest.raises(ValueError):
            batch.run_batch(
                tmp_path / "batch",
                plan,
                model,
                factory,
                budget_usd=1,
                estimated_attempt_cost_usd=0.01,
                execute=execute,
            )
        factory.assert_not_called()
    elif not execute:
        batch.run_batch(
            tmp_path / "batch",
            plan,
            model,
            factory,
            budget_usd=1,
            estimated_attempt_cost_usd=0.01,
        )
        factory.assert_not_called()
    else:
        monkeypatch.setenv("OPENROUTER_API_KEY", "synthetic-test-secret")
        connection = MagicMock()
        connection.getresponse.return_value.status = 200
        connection.getresponse.return_value.read.return_value = _reply(
            action={"name": "submit"}
        )
        monkeypatch.setattr(
            "runner.models.HTTPSConnection", MagicMock(return_value=connection)
        )
        factory = MagicMock(return_value=FixtureSandbox())
        batch.run_batch(
            tmp_path / "batch",
            plan,
            model,
            factory,
            budget_usd=1,
            estimated_attempt_cost_usd=0.01,
            execute=True,
        )
        factory.assert_called_once()
        body = json.loads(connection.request.call_args.kwargs["body"])
        assert body["provider"] == model.validate_route(
            native_audio=True, max_output_tokens=3000
        ).model_dump(mode="json")


def test_listening_export_handles_realistic_25s_wav_in_trusted_subprocess(tmp_path):
    import subprocess
    import sys

    raw = io.BytesIO()
    with wave.open(raw, "wb") as wav:
        wav.setparams((2, 2, 44100, 0, "NONE", "not compressed"))
        wav.writeframes(bytes(25 * 44100 * 4))
    source = tmp_path / "candidate.wav"
    output = tmp_path / "excerpt.wav"
    source.write_bytes(raw.getvalue())
    assert source.stat().st_size > MAX_READ_BYTES
    program = Path(__file__).parents[1] / "evals/transcription_audio.py"
    subprocess.run(
        [sys.executable, str(program), str(source), str(output), "25", "0", "25"],
        check=True,
        timeout=10,
    )
    assert output.stat().st_size <= MAX_READ_BYTES
    with wave.open(str(output), "rb") as wav:
        assert wav.getnframes() == 400000 and wav.getframerate() == 16000
        assert wav.getnchannels() == 1 and wav.readframes(400000) == bytes(800000)


@pytest.mark.parametrize(
    "failure",
    [
        "different_model",
        "tools_in_direct",
        "unknown_cost",
        "malformed_tool",
        "private_error",
    ],
)
def test_provider_failure_never_substitutes_or_loses_accounting(
    transcription_plan, tmp_path, failure
):
    mode = (
        TranscriptionMode.PYTHON
        if failure in ("unknown_cost", "malformed_tool")
        else TranscriptionMode.DIRECT
    )
    plan = _single(transcription_plan, mode=mode)
    if failure == "different_model":
        raw = _reply(text=_json_prediction(), model="other/model")
    elif failure == "tools_in_direct":
        raw = _reply(action={"name": "submit"})
    elif failure == "unknown_cost":
        raw = _reply(
            action={"name": "run_python", "code": "should not execute"}, cost=None
        )
    elif failure == "malformed_tool":
        raw = _reply(action={"name": "submit", "path": "PRIVATE_ANSWER_SENTINEL"})
    else:
        envelope = json.loads(_reply(text=_json_prediction()))
        envelope["error"] = {
            "message": "PRIVATE_ANSWER_SENTINEL data:audio/wav;base64,AAAA"
        }
        raw = json.dumps(envelope).encode()
    transport = RecordingTransport(replies=[raw])
    sandbox = FixtureSandbox()
    root = tmp_path / "run"
    report = _run(
        root,
        plan,
        TranscriptionExecutor(transport=transport, create_sandbox=lambda: sandbox),
    )
    assert report.complete == 0 and len(transport.bodies) == 1 and not sandbox.commands
    attempt = report.trials[0].attempts[0]
    assert attempt.model_requests == 1
    if failure == "unknown_cost":
        assert (
            attempt.cost_usd is None
            and report.stop_reason == ExperimentStop.RECONCILIATION_REQUIRED
        )
    else:
        assert attempt.cost_usd == 0.001
    shared = (root / attempt.archive / "shareable.json").read_text()
    assert "PRIVATE_ANSWER_SENTINEL" not in shared and "data:audio" not in shared


def test_public_cli_runs_provider_executor_with_explicit_budget(
    transcription_plan, tmp_path, monkeypatch, capsys
):
    plan = _single(transcription_plan)
    frozen = tmp_path / "plan.json"
    frozen.write_text(plan.model_dump_json())
    transport = RecordingTransport()
    executor = TranscriptionExecutor(transport=transport)
    monkeypatch.setattr("evals.experiment_cli.TranscriptionExecutor", lambda: executor)
    args = [
        "evals.batch",
        "experiment",
        str(frozen),
        str(tmp_path / "run"),
        "--mode",
        "run",
    ]
    monkeypatch.setattr("sys.argv", args)
    with pytest.raises(SystemExit):
        batch.main()
    assert "explicit budget" in capsys.readouterr().err
    assert not transport.bodies
    monkeypatch.setattr(
        "sys.argv", [*args, "--budget-usd", "1", "--estimated-attempt-cost-usd", "0.01"]
    )
    batch.main()
    assert json.loads(capsys.readouterr().out)["complete"] == 1
    assert len(transport.bodies) == 1


@pytest.mark.parametrize("budget", ["tools", "turns", "tokens"])
def test_agent_budgets_stop_before_another_dispatch(
    transcription_plan, tmp_path, budget
):
    plan = _single(transcription_plan, mode=TranscriptionMode.PYTHON)
    changes = {
        "tools": {"max_tool_calls": 1},
        "turns": {"max_turns": 1},
        "tokens": {"max_output_tokens": 16},
    }[budget]
    plan = plan.model_copy(
        update={"routes": (plan.routes[0].model_copy(update=changes),)}
    )
    transport = RecordingTransport(
        replies=[_reply(action={"name": "run_python", "code": "pass"})]
    )
    sandbox = FixtureSandbox()
    report = _run(
        tmp_path / "run",
        plan,
        TranscriptionExecutor(transport=transport, create_sandbox=lambda: sandbox),
    )
    assert report.complete == 0 and len(transport.bodies) == len(sandbox.commands) == 1
    assert sandbox.terminated


def test_redacted_review_fixtures_preserve_predictions_and_parse_failure():
    root = Path(__file__).parent / "fixtures/transcription"
    listening = SharedTrialTrace.model_validate_json(
        (root / "listening.json").read_bytes()
    )
    failure = SharedTrialTrace.model_validate_json(
        (root / "parse-failure.json").read_bytes()
    )
    assert [
        event.tool
        for event in listening.events
        if event.kind == TraceEventKind.TOOL_CALL
    ] == [AgentTool.RUN_PYTHON, AgentTool.SUBMIT, AgentTool.LISTEN, AgentTool.SUBMIT]
    assert (
        len([event for event in listening.events if event.prediction is not None]) == 2
    )
    assert (
        isinstance(failure.result, FailedResult)
        and failure.result.error.code == ErrorCode.INVALID_PREDICTION
    )
    assert any(
        event.kind == TraceEventKind.VALIDATION_ERROR for event in failure.events
    )


def test_saved_pilot_onset_output_becomes_canonical_spans(transcription_plan, tmp_path):
    plan = _single(
        transcription_plan,
        prompt='Return ONLY [[start,"chord"],...] from 0, without a final end marker.',
    )
    transport = RecordingTransport(replies=[_reply(text='[[0,"C"],[0.5,"G"]]')])
    report = _run(tmp_path / "run", plan, TranscriptionExecutor(transport=transport))
    assert report.complete == report.scored == 1
    result = read_attempt(tmp_path / "run" / report.trials[0].attempts[0].archive)[2]
    assert isinstance(result, CompletedResult)
    assert result.prediction.model_dump(mode="json")["events"] == CORRECT


@pytest.mark.parametrize(
    "text",
    [
        "[]",
        '[[0.1,"C"]]',
        '[[0,"C"],[0,"G"]]',
        '[[0,"C"],[1,"G"]]',
        '[[0,"C"],[0.7,"G"],[0.5,"C"]]',
        '[[false,"C"]]',
        '[[0,"not a chord"]]',
        '[[0,"C",1]]',
    ],
)
def test_invalid_pilot_onsets_are_rejected(transcription_plan, tmp_path, text):
    plan = _single(transcription_plan)
    report = _run(
        tmp_path / "run",
        plan,
        TranscriptionExecutor(
            transport=RecordingTransport(replies=[_reply(text=text)])
        ),
    )
    assert report.complete == 0 and report.known_model_cost_usd == 0.001


def test_trial_deadline_stops_before_tool_or_next_request(
    transcription_plan, tmp_path, monkeypatch
):
    plan = _single(transcription_plan, mode=TranscriptionMode.PYTHON)
    clock = MagicMock()
    clock.monotonic.side_effect = [0, 0, 0, 301]
    monkeypatch.setattr("evals.transcription.time", clock)
    sandbox = FixtureSandbox()
    transport = RecordingTransport(
        replies=[_reply(action={"name": "run_python", "code": "pass"})]
    )
    report = _run(
        tmp_path / "run",
        plan,
        TranscriptionExecutor(transport=transport, create_sandbox=lambda: sandbox),
    )
    assert report.complete == 0 and len(transport.bodies) == 1 and not sandbox.commands
    assert sandbox.terminated and report.known_model_cost_usd == 0.001


AUTONOMOUS_CELLS = (
    "assert 'energy' not in globals()\n"
    "from pathlib import Path\n"
    "assert not Path('/tmp/raga/prediction.json').exists()\n"
    "from scipy.io import wavfile\n"
    "import soundfile as sf\n"
    "import numpy as np\n"
    "rate, samples = wavfile.read('/tmp/raga/clip.wav')\n"
    "audio, sr = sf.read('/tmp/raga/clip.wav')\n"
    "assert sr == rate and audio.shape == samples.shape\n"
    "sf.write('copy.wav', audio, sr, subtype='FLOAT')\n"
    "assert np.allclose(sf.read('copy.wav')[0], audio)\n"
    "energy = float(np.mean(samples.astype(float) ** 2))\n"
    "print(energy)\n",
    "import json\n"
    "prediction = {'v': 1, 'task': 'chords', 'events': "
    "[{'start': 0, 'end': len(samples) / rate, "
    "'chord': 'N' if energy == 0 else 'C'}]}\n"
    "with open('/tmp/raga/prediction.json', 'w') as file:\n"
    "    json.dump(prediction, file)\n",
)


class TrustedKernelSandbox:
    image_revision = "local-trusted-fixture"

    def __init__(self, path):
        import subprocess
        import sys

        self.path = path
        path.mkdir()
        self.sandbox_id = path.name
        self.uploads = []
        self.terminated = False
        source = Path(__file__).parents[1] / "runner"
        self.client = (source / "python_cell.py").read_text()
        self.process = subprocess.Popen(
            [
                sys.executable,
                "-I",
                "-u",
                "-c",
                (source / "python_kernel.py").read_text(),
                "cell.sock",
                str(path),
            ],
            cwd=path,
        )

    def upload(self, path, data):
        self.uploads.append(path)
        (self.path / Path(path).name).write_bytes(data)

    def run(self, *command):
        raise AssertionError("autonomous mode must use the persistent worker")

    def run_cell(self, code, output, limit):
        import subprocess
        import sys

        assert code in AUTONOMOUS_CELLS
        trusted_code = code.replace("/tmp/raga/", str(self.path) + "/")
        completed = subprocess.run(
            [
                sys.executable,
                "-I",
                "-c",
                self.client,
                "cell.sock",
                trusted_code,
                str(self.path / Path(output).name),
                str(limit),
            ],
            cwd=self.path,
            timeout=10,
            check=False,
        )
        return completed.returncode

    def read(self, path, *, max_bytes=MAX_READ_BYTES):
        raw = (self.path / Path(path).name).read_bytes()
        if len(raw) > max_bytes:
            raise ValueError("fixture file too large")
        return raw

    def terminate(self):
        self.process.kill()
        self.process.wait(timeout=5)
        self.terminated = True


def test_autonomous_cells_replay_and_cross_clip_isolation(transcription_plan, tmp_path):
    from evals.schemas import TranscriptionProgram
    from evals.transcription_program import replay_program
    from runner.sandbox import CLIP_PATH

    plan = _single(
        transcription_plan,
        mode=TranscriptionMode.AUTONOMOUS,
        include_audio=False,
        prompt="Draft: SECRET_DRAFT with FFT hints",
    )
    first = plan.clips[0]
    second = transcription_plan.clips[1]
    plan = plan.model_copy(
        update={
            "clips": (
                first,
                second.model_copy(update={"prompts": first.prompts}),
            )
        }
    )
    actions = [
        *(dict(name="run_python", code=code) for code in AUTONOMOUS_CELLS),
        {"name": "submit"},
    ]
    transport = RecordingTransport(replies=[_reply(action=a) for a in actions * 2])
    sandboxes = []
    kernel_root = tmp_path / ("workspace-" * 12)
    kernel_root.mkdir()

    def factory():
        sandbox = TrustedKernelSandbox(kernel_root / f"kernel-{len(sandboxes)}")
        sandboxes.append(sandbox)
        return sandbox

    root = tmp_path / "run"
    report = _run(
        root, plan, TranscriptionExecutor(transport=transport, create_sandbox=factory)
    )
    assert report.complete == report.scored == 2
    assert len(transport.bodies) == 6
    assert len(sandboxes) == 2 and all(s.terminated for s in sandboxes)
    assert all(s.uploads == [CLIP_PATH] for s in sandboxes)
    assert "SECRET_DRAFT" not in json.dumps(transport.bodies)
    assert "FFT" not in json.dumps(transport.bodies)
    observed_energy = []
    for trial in report.trials:
        archive = root / trial.attempts[0].archive
        path = archive / "program"
        program = TranscriptionProgram.model_validate_json(
            (path / "program.json").read_bytes()
        )
        assert program.include_soundfile
        assert len(program.cells) == 2
        assert len(program.observations) == len(program.model_usage) == 3
        assert program.result == read_attempt(archive)[2]
        assert program.sandbox_cpu_s is None and program.elapsed_s > 0
        assert program.route.max_turns == plan.routes[0].max_turns
        assert not (archive / "revised-prediction.json").exists()
        observed_energy.append(program.observations[0].output)
        assert replay_program(path, create_sandbox=factory) == program.result
        assert "energy" in (path / "cell-0002.py").read_text()
        assert all(file.stat().st_mode & 0o077 == 0 for file in path.iterdir())
        shared = (archive / "shareable.json").read_text()
        assert "wavfile" not in shared and "samples" not in shared
        assert (
            "copy.wav" not in shared
            and "copy.wav" not in (archive / "events.jsonl").read_text()
        )
        assert [
            event.tool
            for event in SharedTrialTrace.model_validate_json(shared).events
            if event.tool
        ] == [AgentTool.RUN_PYTHON, AgentTool.RUN_PYTHON, AgentTool.SUBMIT]
        corrupt = tmp_path / f"corrupt-{trial.trial.id}"
        shutil.copytree(path, corrupt)
        (corrupt / "cell-0001.py").write_text("changed")
        calls = len(sandboxes)
        with pytest.raises(ValueError, match="dependency changed"):
            replay_program(corrupt, create_sandbox=factory)
        assert len(sandboxes) == calls
    assert observed_energy[0] != observed_energy[1]
    assert all(s.terminated for s in sandboxes)
    assert run_experiment(root, plan, mode=ExperimentMode.REPLAY).dispatched == 0


@pytest.mark.parametrize("legacy", [True, False])
def test_replay_uses_recorded_soundfile_environment(
    transcription_plan, tmp_path, monkeypatch, legacy
):
    from evals.transcription_program import replay_program

    plan = _single(transcription_plan, mode=TranscriptionMode.AUTONOMOUS)
    transport = RecordingTransport(replies=[_reply(action={"name": "submit"})])
    report = _run(
        tmp_path,
        plan,
        TranscriptionExecutor(transport=transport, create_sandbox=FixtureSandbox),
    )
    path = tmp_path / report.trials[0].attempts[0].archive / "program"
    if legacy:
        path = shutil.copytree(path, tmp_path / "legacy")
        raw = json.loads((path / "program.json").read_bytes())
        assert raw.pop("include_soundfile") is True
        (path / "program.json").write_text(json.dumps(raw))
    create = MagicMock(return_value=FixtureSandbox())
    monkeypatch.setattr("evals.transcription_program.ModalSandbox.create", create)
    replay_program(path)
    assert create.call_args.kwargs["include_soundfile"] is not legacy


def test_autonomous_submission_and_repair(transcription_plan, tmp_path):
    plan = _single(transcription_plan, mode=TranscriptionMode.AUTONOMOUS)
    sandbox = FixtureSandbox()
    sandbox.submissions = [b"{}", _json_prediction().encode()]
    transport = RecordingTransport(replies=[_reply(action={"name": "submit"})] * 2)
    report = _run(
        tmp_path / "run",
        plan,
        TranscriptionExecutor(transport=transport, create_sandbox=lambda: sandbox),
    )
    assert report.complete == 1 and len(transport.bodies) == 2
    assert sandbox.terminated and not sandbox.commands
    assert "repair format" in json.dumps(transport.bodies[1])
    assert "revise once" not in json.dumps(transport.bodies)
    assert "render" not in transport.bodies[0]["instructions"]
    assert [t["name"] for t in transport.bodies[0]["tools"]] == ["run_python", "submit"]


@pytest.mark.parametrize(
    "failure", ["timeout", "submit_timeout", "cleanup", "turns", "tokens", "tools"]
)
def test_autonomous_failure_cleanup(transcription_plan, tmp_path, failure):
    from evals.schemas import TranscriptionProgram

    plan = _single(transcription_plan, mode=TranscriptionMode.AUTONOMOUS)
    changes = (
        {"max_turns": 1}
        if failure == "turns"
        else {"max_output_tokens": 16}
        if failure == "tokens"
        else {"max_tool_calls": 1}
        if failure == "tools"
        else {}
    )
    plan = plan.model_copy(
        update={"routes": (plan.routes[0].model_copy(update=changes),)}
    )
    sandbox = FixtureSandbox()
    sandbox.run_cell = (
        MagicMock(side_effect=TimeoutError("fixture timeout"))
        if failure == "timeout"
        else MagicMock(return_value=0)
    )
    sandbox.files[OUTPUT_PATH] = b""
    if failure == "submit_timeout":
        sandbox.read = MagicMock(side_effect=TimeoutError("submission read timed out"))
    if failure == "cleanup":
        sandbox.terminate = MagicMock(side_effect=RuntimeError("cleanup failed"))
    transport = RecordingTransport(
        replies=[
            _reply(
                action={"name": "submit"}
                if failure in ("cleanup", "submit_timeout")
                else {"name": "run_python", "code": "pass"}
            )
        ]
    )
    report = _run(
        tmp_path / "run",
        plan,
        TranscriptionExecutor(transport=transport, create_sandbox=lambda: sandbox),
    )
    assert report.complete == 0 and len(transport.bodies) == 1
    if failure == "cleanup":
        assert isinstance(sandbox.terminate, MagicMock)
        sandbox.terminate.assert_called_once()
    else:
        assert sandbox.terminated
    archive = tmp_path / "run" / report.trials[0].attempts[0].archive
    program = TranscriptionProgram.model_validate_json(
        (archive / "program/program.json").read_bytes()
    )
    assert isinstance(program.result, FailedResult)
    assert program.result.error.code == (
        ErrorCode.EXECUTION_ERROR if failure == "cleanup" else ErrorCode.TIMEOUT
    )


@pytest.mark.parametrize("mode", TranscriptionMode)
@pytest.mark.parametrize("task", [TranscriptionTask.NOTES, TranscriptionTask.CHORDS])
def test_prediction_example(transcription_plan, mode, task):
    plan = _single(transcription_plan, mode=mode)
    request = experiment._request(trial_ledger(plan)[0], plan.clips[0], plan)
    job = request.job.model_copy(update={"task": task, "duration_s": 2.75})
    text = instructions(request.model_copy(update={"job": job}))
    raw = text.split("JSON example: ", 1)[1].splitlines()[0]
    if mode == TranscriptionMode.DIRECT_MULTITURN:
        raw = parse_direct_revision(raw).prediction.model_dump_json()
    prediction = parse_prediction(job, raw)
    assert len(prediction.events) == 1
    assert prediction.events[0].end == job.duration_s
    missing_task = json.loads(raw)
    del missing_task["task"]
    with pytest.raises(ValueError, match="union_tag_not_found"):
        parse_prediction(job, json.dumps(missing_task))


def test_autonomous_default_factory_uses_clean_persistent_modal(
    transcription_plan, tmp_path
):
    from evals.experiment import _request
    from evals.experiment_plan import trial_ledger

    plan = _single(transcription_plan, mode=TranscriptionMode.AUTONOMOUS)
    request = _request(trial_ledger(plan)[0], plan.clips[0], plan)
    assert "experiment_id" not in request.model_dump()
    with sandbox_allowance(request, tmp_path) as allowance:
        factory = TranscriptionExecutor._sandbox_factory(request, allowance.tags)
    assert isinstance(factory, partial)
    assert factory.keywords == {
        "tags": {"trial_id": request.trial_id, "experiment_id": plan.experiment_id},
        "persistent_python": True,
        "include_soundfile": True,
        "lifetime_seconds": 300,
        "command_timeout_seconds": 60,
    }
    text = instructions(request)
    for value in (
        "clip.wav",
        "prediction.json",
        "3000",
        "8 model turns",
        "8 tool calls",
        "Python, NumPy, SciPy and SoundFile",
    ):
        assert value in text
    for hint in (
        "FFT",
        "chroma",
        "onset",
        "render",
        "revision",
        "import soundfile",
        "sf.read",
    ):
        assert hint not in text


def test_autonomous_deadline_includes_tool_execution(
    transcription_plan, tmp_path, monkeypatch
):
    from evals.schemas import TranscriptionProgram

    plan = _single(transcription_plan, mode=TranscriptionMode.AUTONOMOUS)
    clock = MagicMock()
    clock.monotonic.return_value = 0
    monkeypatch.setattr("evals.transcription.time", clock)
    sandbox = FixtureSandbox()
    sandbox.files[OUTPUT_PATH] = b"finished after deadline"

    def overrun(code, output, limit):
        clock.monotonic.return_value = 301
        return 0

    sandbox.run_cell = overrun
    transport = RecordingTransport(
        replies=[_reply(action={"name": "run_python", "code": "pass"})]
    )
    root = tmp_path / "run"
    report = _run(
        root,
        plan,
        TranscriptionExecutor(transport=transport, create_sandbox=lambda: sandbox),
    )
    assert report.complete == 0 and len(transport.bodies) == 1 and sandbox.terminated
    archive = root / report.trials[0].attempts[0].archive
    program = TranscriptionProgram.model_validate_json(
        (archive / "program/program.json").read_bytes()
    )
    assert isinstance(program.result, FailedResult)
    assert program.result.error.code == ErrorCode.TIMEOUT
    assert program.elapsed_s == 301
    assert len(program.observations) == len(program.cells) == 1


def test_autonomous_example_freezes_and_runs_through_cli(
    pilot, tmp_path, monkeypatch, capsys
):
    from evals.experiment_cli import main

    source_plan, _, dataset = pilot
    config = json.loads(
        (
            Path(__file__).parents[1] / "evals/examples/autonomous-chords.json"
        ).read_text()
    )
    config["datasets"] = [
        {
            "dataset": "AAM",
            "root": str(dataset),
            "split": "development",
            "recording_ids": [source_plan.clips[0].case.recording_id],
        }
    ]
    config["routes"] = [_route().model_dump(mode="json")]
    config_file = tmp_path / "autonomous.json"
    config_file.write_text(json.dumps(config))
    frozen = tmp_path / "autonomous-plan.json"
    main(["plan", str(config_file), str(frozen)])
    assert json.loads(capsys.readouterr().out)["trials"] == 1
    sandbox = FixtureSandbox()
    transport = RecordingTransport(replies=[_reply(action={"name": "submit"})])
    executor = TranscriptionExecutor(
        transport=transport, create_sandbox=lambda: sandbox
    )
    monkeypatch.setattr("evals.experiment_cli.TranscriptionExecutor", lambda: executor)
    root = tmp_path / "run"
    main(
        [
            "experiment",
            str(frozen),
            str(root),
            "--mode",
            "run",
            "--budget-usd",
            "1",
            "--estimated-attempt-cost-usd",
            "0.01",
        ]
    )
    report = json.loads(capsys.readouterr().out)
    assert report["complete"] == report["scored"] == 1
    assert len(transport.bodies) == 1 and sandbox.terminated
    assert (
        root / report["trials"][0]["attempts"][0]["archive"] / "program/program.json"
    ).exists()
    assert transport.bodies[0]["input"][0]["content"][0]["type"] == "input_audio"


def _revision_reply(*, final=True, chords=CORRECT):
    raw = json.loads(
        _reply(
            text=json.dumps(
                {"final": final, "prediction": json.loads(_json_prediction(chords))}
            )
        )
    )
    raw["usage"]["output_tokens_details"] = {"reasoning_tokens": 4}
    return json.dumps(raw).encode()


@pytest.mark.parametrize(
    "mode", [TranscriptionMode.DIRECT_MULTITURN, TranscriptionMode.AUTONOMOUS]
)
def test_remaining_budget_at_each_request(
    transcription_plan, tmp_path, monkeypatch, mode
):
    plan = _single(transcription_plan, mode=mode)
    autonomous = mode == TranscriptionMode.AUTONOMOUS
    route = plan.routes[0].model_copy(
        update={
            "max_turns": 4 if autonomous else 2,
            "max_tool_calls": 2 if autonomous else 1,
            "wall_time_s": 75.0,
        }
    )
    plan = plan.model_copy(update={"routes": (route,)})
    clock = MagicMock()
    clock.monotonic.return_value = 100
    monkeypatch.setattr("evals.transcription.time", clock)
    sandbox = FixtureSandbox()
    sandbox.files[OUTPUT_PATH] = b"failed import"
    sandbox.run_cell = MagicMock(return_value=1)
    sandbox.submissions = [_json_prediction().encode()]
    replies = (
        [
            _reply(action={"name": "run_python", "code": "pass"}),
            _reply(action={"name": "submit"}),
        ]
        if autonomous
        else [_revision_reply(final=False), _revision_reply()]
    )
    transport = RecordingTransport(replies=replies)

    def respond(body, timeout):
        clock.monotonic.return_value += 12.5
        return transport(body, timeout)

    report = _run(
        tmp_path / "run",
        plan,
        TranscriptionExecutor(transport=respond, create_sandbox=lambda: sandbox),
    )
    assert report.complete == 1
    first, last = [body["instructions"] for body in transport.bodies]
    assert "turns=2, output tokens=3000, seconds=75.00" in first
    assert "turns=1, output tokens=2984, seconds=62.50" in last
    if autonomous:
        assert "Write prediction.json now" in first
        assert "Use submit now" in last
    else:
        assert "submit" not in last and "final=true" in last


@pytest.mark.parametrize(
    "mode", [TranscriptionMode.DIRECT_MULTITURN, TranscriptionMode.AUTONOMOUS]
)
def test_matched_native_audio_every_turn_and_resources(
    transcription_plan, tmp_path, mode
):
    plan = _single(transcription_plan, mode=mode, prompt="PRIVATE_DRAFT_DO_NOT_SEND")
    sandbox = FixtureSandbox()
    sandbox.submissions = [_json_prediction().encode()]
    sandbox.run_cell = MagicMock(return_value=0)
    sandbox.files[OUTPUT_PATH] = b""
    replies = (
        [_revision_reply(final=False, chords=WRONG), _revision_reply()]
        if mode == TranscriptionMode.DIRECT_MULTITURN
        else [
            _reply(action={"name": "run_python", "code": "pass"}),
            _reply(action={"name": "submit"}),
        ]
    )
    transport = RecordingTransport(replies=replies)
    factory = MagicMock(return_value=sandbox)
    root = tmp_path / "run"
    report = _run(
        root, plan, TranscriptionExecutor(transport=transport, create_sandbox=factory)
    )
    assert report.complete == report.scored == 1
    assert len(transport.bodies) == 2
    assert [body["max_output_tokens"] for body in transport.bodies] == [3000, 2984]
    payloads = [body["input"][0]["content"][0] for body in transport.bodies]
    assert payloads[0] == payloads[1] and payloads[0]["type"] == "input_audio"
    wav = base64.b64decode(payloads[0]["audio_url"].split(",", 1)[1])
    assert experiment.sha256(wav) == plan.clips[0].wav_sha256
    assert "PRIVATE_DRAFT_DO_NOT_SEND" not in json.dumps(transport.bodies)
    assert all(body["reasoning"] == {"effort": "low"} for body in transport.bodies)
    attempt = report.trials[0].attempts[0]
    resources = attempt.resources
    assert resources is not None
    assert resources.model_requests == 2 and resources.usage.output_tokens == 32
    assert resources.usage.input_tokens == 200 and resources.usage.cost_usd == 0.002
    assert resources.unused_output_tokens == 2968 and resources.unused_turns == 6
    assert resources.output_truncated is False and not resources.reached_limits
    assert resources.elapsed_s > 0 and not resources.interrupted
    assert report.trials[0].retry_count == resources.transport_retries == 0
    archive = root / attempt.archive
    from evals.schemas import InferenceResources

    assert (
        InferenceResources.model_validate_json(
            (archive / "resources.json").read_bytes()
        )
        == resources
    )
    assert (archive / "resources.json").stat().st_mode & 0o777 == 0o600
    from runner.tracing import write_private_file

    write_private_file(
        archive / "captured-mock-payloads.json", json.dumps(transport.bodies, indent=2)
    )
    if mode == TranscriptionMode.DIRECT_MULTITURN:
        factory.assert_not_called()
        assert all("tools" not in body for body in transport.bodies)
        assert "draft accepted" in json.dumps(transport.bodies[1])
        assert resources.usage.reasoning_tokens == 8
        assert resources.sandbox_cpu_s == 0 and not resources.sandbox_cpu_unavailable
        assert resources.tool_calls == 0 and not (archive / "program").exists()
    else:
        assert wav == sandbox.files["/tmp/raga/clip.wav"]
        assert resources.sandbox_cpu_s is None and resources.sandbox_cpu_unavailable
        assert resources.sandbox_cpu_limit == 2 and resources.sandbox_memory_mib == 2048
        assert resources.tool_calls == 2 and sandbox.terminated
    replay = run_experiment(root, plan, mode=ExperimentMode.REPLAY)
    assert replay.dispatched == 0 and replay.trials == report.trials


@pytest.mark.parametrize("repair", [False, True])
def test_direct_multiturn_early_stop_and_format_repair(
    transcription_plan, tmp_path, repair
):
    plan = _single(transcription_plan, mode=TranscriptionMode.DIRECT_MULTITURN)
    transport = RecordingTransport(
        replies=([_reply(text="{}")] if repair else []) + [_revision_reply()]
    )
    report = _run(tmp_path / "run", plan, TranscriptionExecutor(transport=transport))
    assert report.complete == 1 and len(transport.bodies) == 1 + repair
    if repair:
        assert "repair format" in json.dumps(transport.bodies[-1])


@pytest.mark.parametrize("ceiling", ["tokens", "turns", "wall"])
def test_direct_multiturn_exhaustion_retains_unused_budget(
    transcription_plan, tmp_path, monkeypatch, ceiling
):
    from evals.enums import InferenceLimit

    plan = _single(transcription_plan, mode=TranscriptionMode.DIRECT_MULTITURN)
    changes = (
        {"max_output_tokens": 16}
        if ceiling == "tokens"
        else {"max_turns": 1}
        if ceiling == "turns"
        else {"wall_time_s": 75}
    )
    plan = plan.model_copy(
        update={"routes": (plan.routes[0].model_copy(update=changes),)}
    )
    if ceiling == "wall":
        clock = MagicMock()
        clock.monotonic.side_effect = [0, 0, 0, 0, 76, 76]
        monkeypatch.setattr("evals.transcription.time", clock)
    transport = RecordingTransport(replies=[_revision_reply(final=ceiling == "wall")])
    report = _run(tmp_path / "run", plan, TranscriptionExecutor(transport=transport))
    assert report.complete == 0 and len(transport.bodies) == 1
    resources = report.trials[0].attempts[0].resources
    assert resources is not None and resources.output_truncated is False
    limit = {
        "tokens": InferenceLimit.OUTPUT_TOKENS,
        "turns": InferenceLimit.TURNS,
        "wall": InferenceLimit.WALL_TIME,
    }[ceiling]
    assert limit in resources.reached_limits
    assert resources.unused_output_tokens == (0 if ceiling == "tokens" else 2984)


def test_output_truncation_distinct_from_unused_budget(transcription_plan, tmp_path):
    plan = _single(transcription_plan, mode=TranscriptionMode.DIRECT_MULTITURN)
    raw = json.loads(_revision_reply())
    raw["status"] = "incomplete"
    raw["incomplete_details"] = {"reason": "max_output_tokens"}
    transport = RecordingTransport(replies=[json.dumps(raw).encode()])
    report = _run(tmp_path / "run", plan, TranscriptionExecutor(transport=transport))
    resources = report.trials[0].attempts[0].resources
    assert resources is not None
    assert report.complete == 0 and len(transport.bodies) == 1
    assert resources.output_truncated is True and resources.unused_output_tokens == 2984
    assert resources.usage.reasoning_tokens == 4


@pytest.mark.parametrize("missing", ["cost", "output_tokens"])
def test_direct_multiturn_missing_usage_stops_dispatch(
    transcription_plan, tmp_path, missing
):
    plan = _single(transcription_plan, mode=TranscriptionMode.DIRECT_MULTITURN)
    raw = json.loads(_revision_reply(final=False))
    del raw["usage"][missing]
    transport = RecordingTransport(replies=[json.dumps(raw).encode()])
    report = _run(tmp_path / "run", plan, TranscriptionExecutor(transport=transport))
    resources = report.trials[0].attempts[0].resources
    assert resources is not None
    assert report.complete == 0 and len(transport.bodies) == 1
    if missing == "cost":
        assert resources.usage.cost_usd is None and report.unresolved == 1
    else:
        assert (
            resources.unused_output_tokens is None
            and resources.usage.output_tokens is None
        )


@dataclass
class InterruptingTransport:
    calls: int = 0

    def __call__(self, body, timeout):
        self.calls += 1
        if self.calls == 1:
            return parse_transcription_turn(_revision_reply(final=False), direct=True)
        raise KeyboardInterrupt()


def test_interrupted_direct_retains_receipts_and_requires_reconciliation(
    transcription_plan, tmp_path
):
    plan = _single(transcription_plan, mode=TranscriptionMode.DIRECT_MULTITURN)
    transport = InterruptingTransport()
    root = tmp_path / "run"
    executor = TranscriptionExecutor(transport=transport)
    with pytest.raises(KeyboardInterrupt):
        _run(root, plan, executor)
    report = _run(root, plan, executor)
    assert transport.calls == 2 and report.dispatched == 0
    assert report.stop_reason == ExperimentStop.RECONCILIATION_REQUIRED
    attempt = report.trials[0].attempts[0]
    assert attempt.resources is not None and attempt.resources.interrupted
    assert attempt.resources.unanswered_requests == 1
    assert attempt.resources.usage.output_tokens is None
    assert attempt.resources.reported_cost_usd == 0.001
    assert attempt.resources.output_truncated is None
    next_transport = RecordingTransport(replies=[_revision_reply()])
    next_executor = TranscriptionExecutor(transport=next_transport)
    retried = run_experiment(
        root,
        plan,
        mode=ExperimentMode.RUN,
        executor=next_executor,
        budget_usd=1,
        estimated_attempt_cost_usd=0.01,
        retry_failed=True,
        reconciliations={attempt.id: 0.002},
    )
    assert retried.complete == 1 and len(next_transport.bodies) == 1
    assert retried.trials[0].retry_count == 1 and len(retried.trials[0].attempts) == 2
    assert run_experiment(root, plan, mode=ExperimentMode.REPLAY).dispatched == 0


def test_multiturn_control_needs_no_tool_capability(transcription_plan, tmp_path):
    plan = _single(transcription_plan, mode=TranscriptionMode.DIRECT_MULTITURN)
    route = plan.routes[0].model_copy(
        update={
            "permit_sandbox_transfer": False,
            "capabilities": plan.routes[0].capabilities.model_copy(
                update={"tools": False}
            ),
        }
    )
    plan = plan.model_copy(update={"routes": (route,)})
    factory = MagicMock(side_effect=AssertionError("no sandbox in direct control"))
    transport = RecordingTransport(replies=[_revision_reply()])
    report = _run(
        tmp_path / "run",
        plan,
        TranscriptionExecutor(transport=transport, create_sandbox=factory),
    )
    assert report.complete == 1 and "tools" not in transport.bodies[0]
    factory.assert_not_called()


def test_multiturn_control_rejects_missing_audio_before_dispatch(
    transcription_plan, tmp_path
):
    plan = _single(
        transcription_plan, mode=TranscriptionMode.DIRECT_MULTITURN, include_audio=False
    )
    transport = RecordingTransport()
    with pytest.raises(ValueError, match="native audio"):
        _run(tmp_path / "run", plan, TranscriptionExecutor(transport=transport))
    assert not transport.bodies


def test_multiturn_tool_response_cannot_execute_code(transcription_plan, tmp_path):
    plan = _single(transcription_plan, mode=TranscriptionMode.DIRECT_MULTITURN)
    transport = RecordingTransport(
        replies=[_reply(action={"name": "run_python", "code": "pass"})]
    )
    factory = MagicMock(side_effect=AssertionError("no sandbox"))
    report = _run(
        tmp_path / "run",
        plan,
        TranscriptionExecutor(transport=transport, create_sandbox=factory),
    )
    assert report.complete == 0 and len(transport.bodies) == 1
    factory.assert_not_called()


def test_autonomous_mismatched_native_and_sandbox_audio_rejected(
    transcription_plan, tmp_path
):
    from evals.experiment import _request
    from runner.tracing import AttemptTrace

    plan = _single(transcription_plan, mode=TranscriptionMode.AUTONOMOUS)
    request = _request(trial_ledger(plan)[0], plan.clips[0], plan).model_copy(
        update={"audio": b"different audio"}
    )
    transport = RecordingTransport()
    factory = MagicMock(side_effect=AssertionError("no sandbox"))
    with AttemptTrace(
        tmp_path, request.trial_id, request.job, request.route.model
    ) as trace:
        with pytest.raises(ValueError, match="audio must match"):
            TranscriptionExecutor(transport=transport, create_sandbox=factory).run(
                request, trace
            )
    assert not transport.bodies
    factory.assert_not_called()


@pytest.mark.parametrize("phase", ["preparation", "journal"])
def test_multiturn_deadline_before_transport_is_not_billed(
    transcription_plan, tmp_path, monkeypatch, phase
):
    plan = _single(transcription_plan, mode=TranscriptionMode.DIRECT_MULTITURN)
    clock = MagicMock()
    clock.monotonic.side_effect = (
        [0, 0, 301, 301] if phase == "preparation" else [0, 0, 0, 301, 301]
    )
    monkeypatch.setattr("evals.transcription.time", clock)
    transport = MagicMock(side_effect=AssertionError("no late dispatch"))
    report = _run(tmp_path / "run", plan, TranscriptionExecutor(transport=transport))
    transport.assert_not_called()
    assert report.complete == 0 and report.unresolved == 0
    resources = report.trials[0].attempts[0].resources
    assert resources is not None
    assert resources.model_requests == (0 if phase == "preparation" else 1)
    assert resources.usage.cost_usd == resources.reported_cost_usd == 0
    assert resources.elapsed_complete
