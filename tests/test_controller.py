import base64
import json
import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from runner.controller import (
    MAX_OUTPUT_BYTES,
    OUTPUT_PATH,
    PREDICTION_PATH,
    run_attempt,
)
from runner.enums import AgentInputMode, ErrorCode, TraceEventKind, TranscriptionTask
from runner.langfuse import build_payload
from runner.models import (
    AUDIO_MODEL,
    DEFAULT_MODEL,
    GEMINI_AUDIO_MODEL,
    OpenRouterModel,
)
from runner.parsers import parse_openrouter_turn
from runner.sandbox import CLIP_PATH, MAX_READ_BYTES
from runner.schemas import (
    AgentAction,
    AgentLimits,
    CompletedResult,
    FailedResult,
    MelodyPrediction,
    ModelTurn,
    ModelUsage,
    RunPython,
    Submit,
    TranscriptionJob,
)
from runner.tracing import read_attempt
from scripts.sandbox_smoke import synthetic_wav


class LocalTestSandbox:
    sandbox_id = "test-sandbox"
    image_revision = "test-image"

    def __init__(self, root: Path) -> None:
        self.root = root
        root.mkdir()
        self.terminated = False
        self.commands = 0

    def upload(self, path: str, data: bytes) -> None:
        assert path == CLIP_PATH
        assert not list(self.root.iterdir())
        (self.root / "clip.wav").write_bytes(data)

    def run(self, *command: str) -> int:
        self.commands += 1
        assert command[:2] == ("python", "-c")
        # Only trusted fixture code runs locally, using the real capture wrapper.
        wrapper = command[2].replace(
            repr(OUTPUT_PATH), repr(str(self.root / "tool-output.txt"))
        )
        wrapper = wrapper.replace("'/tmp/raga'", repr(str(self.root)))
        return subprocess.run(
            [sys.executable, "-c", wrapper, command[3]],
            env={"PATH": os.environ["PATH"]},
            timeout=5,
            check=False,
        ).returncode

    def read(self, path: str, *, max_bytes: int = MAX_READ_BYTES) -> bytes:
        assert path in (OUTPUT_PATH, PREDICTION_PATH)
        with (self.root / Path(path).name).open("rb") as file:
            data = file.read(max_bytes + 1)
        if len(data) > max_bytes:
            raise ValueError("file too large")
        return data

    def terminate(self) -> None:
        self.terminated = True


class ScriptedModel:
    name = "scripted"
    supports_audio = False

    def __init__(self, actions: list[AgentAction], tokens: int = 16) -> None:
        self.actions = iter(actions)
        self.tokens = tokens
        self.requests: list[tuple[str, str, int]] = []

    def respond(
        self,
        instructions: str,
        history: str,
        *,
        max_output_tokens: int,
        audio: bytes | None = None,
    ) -> ModelTurn:
        assert audio is None
        self.requests.append((instructions, history, max_output_tokens))
        return ModelTurn(
            action=next(self.actions),
            usage=ModelUsage(input_tokens=100, output_tokens=self.tokens),
        )


JOB = TranscriptionJob(
    v=1, id="opaque-clip", task=TranscriptionTask.CHORDS, duration_s=1.0
)
WRITE_INVALID = RunPython(
    code="""
import json, os, wave
from pathlib import Path
assert 'OPENROUTER_API_KEY' not in os.environ
assert not Path('reference.json').exists()
with wave.open('clip.wav') as audio:
    assert audio.getnframes() == 8000
Path('prediction.json').write_text(json.dumps({'v': 1, 'task': 'chords', 'events': [{'start': 0, 'end': 2, 'chord': 'A'}]}))
print('analysis complete')
"""
)
REPAIR = RunPython(
    code="""
import json
from pathlib import Path
path = Path('prediction.json')
prediction = json.loads(path.read_text())
prediction['events'][0]['end'] = 1
path.write_text(json.dumps(prediction))
"""
)


def test_scripted_attempt_can_repair_and_submit(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "synthetic-controller-secret")
    (tmp_path / "reference.json").write_text("private-reference-label")
    sandbox = LocalTestSandbox(tmp_path / "sandbox")
    model = ScriptedModel([WRITE_INVALID, Submit(), REPAIR, Submit()])
    result, path = run_attempt(
        JOB,
        synthetic_wav(),
        model,
        lambda: sandbox,
        trace_root=tmp_path / "runs",
        trial_id="trial",
        limits=AgentLimits(max_turns=4, max_output_tokens=64),
    )
    metadata, events, saved_result = read_attempt(path)
    assert isinstance(result, CompletedResult)
    assert result == saved_result
    assert result.prediction.events[0].end == 1
    assert metadata.model == "scripted"
    assert metadata.input_mode == AgentInputMode.TOOLS_ONLY
    assert sandbox.terminated and sandbox.commands == 2
    assert [request[2] for request in model.requests] == [64, 48, 32, 16]
    assert "event end exceeds clip duration" in model.requests[2][1]
    assert "analysis complete" in model.requests[1][1]
    assert [event.kind for event in events].count(TraceEventKind.VALIDATION_ERROR) == 1
    assert [event.kind for event in events].count(TraceEventKind.SUBMISSION) == 2
    assert [event.kind for event in events].count(TraceEventKind.TOOL_CALL) == 4
    assert [event.kind for event in events].count(TraceEventKind.TOOL_RESULT) == 4
    assert events[-2].kind == TraceEventKind.SANDBOX_TERMINATED
    assert events[-1].kind == TraceEventKind.FINISHED
    assert sum(event.usage.output_tokens or 0 for event in events if event.usage) == 64
    assert "private-reference-label" not in str(model.requests)
    assert "synthetic-controller-secret" not in str(model.requests)
    journal = (path / "events.jsonl").read_text()
    assert "private-reference-label" not in journal
    assert "synthetic-controller-secret" not in journal
    assert '"submit"' in json.dumps(build_payload(metadata, events, result))


@pytest.mark.parametrize(
    "name,provider,input_mode",
    [
        (DEFAULT_MODEL, "openai", AgentInputMode.TOOLS_ONLY),
        (AUDIO_MODEL, "openai", AgentInputMode.TOOLS_ONLY),
        (AUDIO_MODEL, "openai", AgentInputMode.AUDIO_AND_TOOLS),
        (GEMINI_AUDIO_MODEL, "google-ai-studio", AgentInputMode.TOOLS_ONLY),
        (GEMINI_AUDIO_MODEL, "google-ai-studio", AgentInputMode.AUDIO_AND_TOOLS),
    ],
)
def test_openrouter_adapter_uses_same_controller_and_prediction_contract(
    tmp_path, monkeypatch, name, provider, input_mode
):
    monkeypatch.setenv("OPENROUTER_API_KEY", "synthetic-api-key")
    sandbox = LocalTestSandbox(tmp_path / "sandbox")
    clip = synthetic_wav()
    encoded_audio = base64.b64encode(clip).decode("ascii")
    actions = [WRITE_INVALID, Submit(), REPAIR, Submit()]
    connection = MagicMock()
    connection.getresponse.return_value.status = 200
    connection.getresponse.return_value.read.side_effect = [
        json.dumps(
            {
                "status": "completed",
                "id": f"gen-{index}",
                "model": name,
                "usage": {
                    "input_tokens": 100,
                    "output_tokens": 16,
                    "cost": 0.0125,
                },
                "openrouter_metadata": {
                    "endpoints": {
                        "available": [
                            {"provider": "Other provider", "selected": False},
                            {"provider": provider, "selected": True},
                        ]
                    }
                },
                "output": [
                    {"type": "reasoning"},
                    {
                        "type": "function_call",
                        "name": action.name,
                        "arguments": action.model_dump_json(exclude={"name"}),
                    },
                ],
            }
        ).encode()
        for index, action in enumerate(actions)
    ]
    with patch("runner.models.HTTPSConnection", return_value=connection) as connect:
        result, path = run_attempt(
            JOB,
            clip,
            OpenRouterModel(name),
            lambda: sandbox,
            trace_root=tmp_path / "runs",
            trial_id="trial",
            limits=AgentLimits(max_turns=4, max_output_tokens=64),
            input_mode=input_mode,
        )
    metadata, events, saved = read_attempt(path)
    assert isinstance(result, CompletedResult) and saved == result
    assert metadata.model == name
    assert metadata.input_mode == input_mode
    assert sandbox.commands == 2 and sandbox.terminated
    assert connect.call_count == 4
    connect.assert_called_with("openrouter.ai", timeout=60)
    requests = connection.request.call_args_list
    assert all(request.args == ("POST", "/api/v1/responses") for request in requests)
    bodies = [json.loads(request.kwargs["body"]) for request in requests]
    assert [body["max_output_tokens"] for body in bodies] == [64, 48, 32, 16]
    assert all(body["store"] is False for body in bodies)
    if provider == "openai":
        assert all("parallel_tool_calls" not in body for body in bodies)
    else:
        assert all(body["parallel_tool_calls"] is False for body in bodies)
    assert all(
        body["model"] == name
        and body["provider"]
        == {
            "only": [provider],
            "allow_fallbacks": False,
            "require_parameters": True,
            "data_collection": "deny",
        }
        and body["tool_choice"] == "required"
        and body["reasoning"] == {"effort": "low"}
        for body in bodies
    )
    assert all(
        [tool["name"] for tool in body["tools"]] == ["run_python", "submit"]
        for body in bodies
    )
    assert requests[0].kwargs["headers"]["Authorization"] == "Bearer synthetic-api-key"
    assert requests[0].kwargs["headers"]["X-OpenRouter-Metadata"] == "enabled"
    assert "synthetic-api-key" not in str(bodies)
    if input_mode == AgentInputMode.AUDIO_AND_TOOLS:
        for body in bodies:
            assert body["input"][0]["content"][0] == {
                "type": "input_audio",
                "audio_url": f"data:audio/wav;base64,{encoded_audio}",
            }
            assert "Listen to the attached WAV directly" in body["instructions"]
        history = bodies[2]["input"][0]["content"][1]["text"]
    else:
        assert all(isinstance(body["input"], str) for body in bodies)
        history = bodies[2]["input"]
    assert "event end exceeds clip duration" in history
    assert encoded_audio not in (path / "events.jsonl").read_text()
    assert encoded_audio not in (path / "attempt.json").read_text()
    payload = build_payload(metadata, events, result)
    spans = payload["resourceSpans"][0]["scopeSpans"][0]["spans"]
    attributes = {
        item["key"]: item["value"]["stringValue"] for item in spans[0]["attributes"]
    }
    assert attributes["langfuse.trace.metadata.input_mode"] == input_mode.value
    assert attributes["langfuse.trace.metadata.audio_duration_s"] == "1.0"
    model_events = [
        event for event in events if event.kind == TraceEventKind.MODEL_RESPONSE
    ]
    assert len(model_events) == 4
    for index, event in enumerate(model_events):
        assert event.usage is not None and event.usage.cost_usd == 0.0125
        assert event.model_response is not None
        assert event.model_response.generation_id == f"gen-{index}"
    for span in (span for span in spans if span["name"] == "model"):
        generation = {
            item["key"]: item["value"]["stringValue"] for item in span["attributes"]
        }
        assert generation["langfuse.observation.model.name"] == name
        assert generation["langfuse.observation.metadata.provider"] == provider
        assert generation["langfuse.observation.metadata.generation_id"].startswith(
            "gen-"
        )
        assert json.loads(generation["langfuse.observation.cost_details"]) == {
            "total": 0.0125
        }
    assert encoded_audio not in json.dumps(payload)
    assert events[-1].kind == TraceEventKind.FINISHED


def test_native_audio_rejects_unsupported_model_before_creating_sandbox(tmp_path):
    create_sandbox = MagicMock()
    result, path = run_attempt(
        JOB,
        synthetic_wav(),
        OpenRouterModel(),
        create_sandbox,
        trace_root=tmp_path / "runs",
        trial_id="trial",
        input_mode=AgentInputMode.AUDIO_AND_TOOLS,
    )
    assert isinstance(result, FailedResult)
    assert result.error.code == ErrorCode.MODEL_ERROR
    assert "does not support native audio" in result.error.message
    create_sandbox.assert_not_called()
    metadata, events, saved = read_attempt(path)
    assert metadata.input_mode == AgentInputMode.AUDIO_AND_TOOLS
    assert saved == result
    assert [event.kind for event in events] == [TraceEventKind.FINISHED]


@pytest.mark.parametrize("audio", [b"", b"\x00" * 100])
def test_openrouter_rejects_invalid_inline_audio_before_network(monkeypatch, audio):
    monkeypatch.setattr("runner.models.MAX_INLINE_AUDIO_BYTES", 64)
    with (
        patch("runner.models.HTTPSConnection") as connect,
        pytest.raises(ValueError, match="inline audio size limit"),
    ):
        OpenRouterModel(AUDIO_MODEL).respond(
            "listen", "[]", max_output_tokens=32, audio=audio
        )
    connect.assert_not_called()


def test_openrouter_allows_additional_model_configuration(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "synthetic-api-key")
    connection = MagicMock()
    connection.getresponse.return_value.status = 200
    connection.getresponse.return_value.read.return_value = json.dumps(
        {
            "id": "gen-custom",
            "model": "vendor/audio-model",
            "status": "completed",
            "usage": {"input_tokens": 10, "output_tokens": 16, "cost": 0},
            "output": [{"type": "function_call", "name": "submit", "arguments": "{}"}],
        }
    ).encode()
    with patch("runner.models.HTTPSConnection", return_value=connection):
        response = OpenRouterModel(
            "vendor/audio-model",
            provider="custom",
            supports_audio=True,
            reasoning_effort=None,
        ).respond("listen", "[]", max_output_tokens=32, audio=synthetic_wav())
    body = json.loads(connection.request.call_args.kwargs["body"])
    assert body["provider"]["only"] == ["custom"]
    assert body["parallel_tool_calls"] is False
    assert body["model"] == "vendor/audio-model"
    assert "reasoning" not in body
    assert body["input"][0]["content"][0]["type"] == "input_audio"
    assert response.action == Submit()
    assert response.usage.cost_usd == 0
    assert response.model_response is not None
    assert response.model_response.provider is None


def test_audio_adapter_failure_does_not_archive_request_body(tmp_path):
    clip = synthetic_wav()
    sandbox = LocalTestSandbox(tmp_path / "sandbox")
    model = ScriptedModel([])
    model.supports_audio = True
    leaked_bytes = repr(clip[:40])
    model.respond = MagicMock(side_effect=RuntimeError(leaked_bytes))
    result, path = run_attempt(
        JOB,
        clip,
        model,
        lambda: sandbox,
        trace_root=tmp_path / "runs",
        trial_id="trial",
        input_mode=AgentInputMode.AUDIO_AND_TOOLS,
    )
    model.respond.assert_called_once()
    assert model.respond.call_args.kwargs["audio"] == clip
    assert isinstance(result, FailedResult) and sandbox.terminated
    _, events, saved = read_attempt(path)
    assert result == saved
    assert all(leaked_bytes not in (event.text or "") for event in events)


@pytest.mark.parametrize(
    "status,calls",
    [
        ("incomplete", [{"name": "submit", "arguments": "{}"}]),
        ("completed", []),
        ("completed", [{"name": "unknown", "arguments": "{}"}]),
        ("completed", [{"name": "submit", "arguments": '{"path":"reference.json"}'}]),
        ("completed", [{"name": "run_python", "arguments": '{"name":"submit"}'}]),
        ("completed", [{"name": "run_python", "arguments": "not json"}]),
        ("completed", [{"name": "submit", "arguments": "{}"}] * 2),
    ],
)
def test_invalid_model_responses_do_not_dispatch_actions(status, calls):
    response = parse_openrouter_turn(
        json.dumps(
            {
                "status": status,
                "usage": {"input_tokens": 10, "output_tokens": 16},
                "output": [{"type": "function_call", **call} for call in calls],
            }
        ).encode()
    )
    assert response.action is None and response.error is not None
    assert response.usage.output_tokens == 16


def test_openrouter_error_envelope_does_not_dispatch_or_expose_provider_text():
    response = parse_openrouter_turn(
        json.dumps(
            {
                "status": "completed",
                "error": {"message": "private provider error with request body"},
                "usage": {"input_tokens": 10, "output_tokens": 16, "cost": 0.1},
                "output": [
                    {"type": "function_call", "name": "submit", "arguments": "{}"}
                ],
            }
        ).encode()
    )
    assert response.action is None
    assert response.error == "model response incomplete"
    assert response.usage.cost_usd == 0.1


def test_melody_job_uses_existing_melody_schema(tmp_path):
    job = TranscriptionJob(
        v=1, id="opaque-melody", task=TranscriptionTask.MELODY, duration_s=1.0
    )
    sandbox = LocalTestSandbox(tmp_path / "sandbox")
    model = ScriptedModel(
        [
            RunPython(
                code='from pathlib import Path; Path(\'prediction.json\').write_text(\'{"v":1,"task":"melody","events":[{"start":0,"end":1,"midi":69}]}\')'
            ),
            Submit(),
        ]
    )
    result, path = run_attempt(
        job,
        synthetic_wav(),
        model,
        lambda: sandbox,
        trace_root=tmp_path / "runs",
        trial_id="trial",
    )
    assert isinstance(result, CompletedResult)
    assert isinstance(result.prediction, MelodyPrediction)
    assert result.prediction.events[0].midi == 69
    assert "MIDI note spans" in model.requests[0][0]
    assert read_attempt(path)[2] == result


@pytest.mark.parametrize(
    "limits,tokens,expected_calls,expected_error",
    [
        (AgentLimits(max_turns=1, max_output_tokens=64), 16, 1, ErrorCode.TIMEOUT),
        (AgentLimits(max_turns=4, max_output_tokens=16), 16, 1, ErrorCode.TIMEOUT),
        (AgentLimits(max_turns=4, max_output_tokens=16), 17, 0, ErrorCode.MODEL_ERROR),
    ],
)
def test_controller_enforces_limits(
    tmp_path, limits, tokens, expected_calls, expected_error
):
    sandbox = LocalTestSandbox(tmp_path / "sandbox")
    model = ScriptedModel([RunPython(code="print('hello')")], tokens=tokens)
    result, path = run_attempt(
        JOB,
        synthetic_wav(),
        model,
        lambda: sandbox,
        trace_root=tmp_path / "runs",
        trial_id="trial",
        limits=limits,
    )
    assert isinstance(result, FailedResult) and result.error.code == expected_error
    assert len(model.requests) == 1
    assert sandbox.commands == expected_calls and sandbox.terminated
    assert read_attempt(path)[2] == result


def test_output_is_bounded_and_python_errors_are_repairable(tmp_path):
    sandbox = LocalTestSandbox(tmp_path / "sandbox")
    noisy = RunPython(
        code="import sys; print('a ' * 10000); print('error', file=sys.stderr); sys.exit(7)"
    )
    model = ScriptedModel([noisy, Submit(), WRITE_INVALID, REPAIR, Submit()])
    result, path = run_attempt(
        JOB,
        synthetic_wav(),
        model,
        lambda: sandbox,
        trace_root=tmp_path / "runs",
        trial_id="trial",
    )
    assert isinstance(result, CompletedResult)
    first_tool = next(
        event
        for event in read_attempt(path)[1]
        if event.kind == TraceEventKind.TOOL_RESULT
    )
    assert first_tool.exit_code == 7
    assert first_tool.text is not None and first_tool.text.endswith(
        "[output truncated]"
    )
    assert len(first_tool.text) <= MAX_OUTPUT_BYTES + len("\n[output truncated]")
    assert "prediction file missing" in model.requests[2][1]


@pytest.mark.parametrize("failure", ["model", "tool", "teardown"])
def test_terminal_failures_close_attempt(tmp_path, failure):
    sandbox = LocalTestSandbox(tmp_path / "sandbox")
    model = ScriptedModel([WRITE_INVALID, REPAIR, Submit()])
    if failure == "model":
        model.respond = MagicMock(side_effect=RuntimeError("provider failure"))
    elif failure == "tool":
        sandbox.run = MagicMock(side_effect=TimeoutError("tool timeout"))
    else:
        sandbox.terminate = MagicMock(side_effect=RuntimeError("teardown failed"))
    result, path = run_attempt(
        JOB,
        synthetic_wav(),
        model,
        lambda: sandbox,
        trace_root=tmp_path / "runs",
        trial_id="trial",
    )
    assert isinstance(result, FailedResult)
    expected = {
        "model": ErrorCode.MODEL_ERROR,
        "tool": ErrorCode.TIMEOUT,
        "teardown": ErrorCode.EXECUTION_ERROR,
    }
    assert result.error.code == expected[failure]
    _, events, saved = read_attempt(path)
    assert saved == result and events[-1].kind == TraceEventKind.FINISHED
    assert events[-2].kind == TraceEventKind.SANDBOX_TERMINATED
    assert sandbox.terminated or failure == "teardown"
    assert len(model.requests) <= (3 if failure == "teardown" else 1)
