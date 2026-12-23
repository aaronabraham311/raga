import base64
import io
import json
import socket
import wave
from dataclasses import dataclass, field
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from evals import batch, experiment
from evals.enums import ExecutionKind, ExperimentMode, ExperimentStop
from evals.experiment import run_experiment
from evals.experiment_plan import create_experiment_plan, trial_ledger
from evals.schemas import ModelRoute, SharedTrialTrace
from evals.transcription import (
    CANDIDATE_PATH,
    EXCERPT_PATH,
    TranscriptionExecutor,
    _listen,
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
