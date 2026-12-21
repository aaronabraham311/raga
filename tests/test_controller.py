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
from runner.enums import ErrorCode, TraceEventKind, TranscriptionTask
from runner.langfuse import build_payload
from runner.models import OpenAIModel
from runner.parsers import parse_openai_turn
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

    def __init__(self, actions: list[AgentAction], tokens: int = 16) -> None:
        self.actions = iter(actions)
        self.tokens = tokens
        self.requests: list[tuple[str, str, int]] = []

    def respond(
        self, instructions: str, history: str, *, max_output_tokens: int
    ) -> ModelTurn:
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
assert 'OPENAI_API_KEY' not in os.environ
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
    monkeypatch.setenv("OPENAI_API_KEY", "synthetic-controller-secret")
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


def test_openai_adapter_uses_same_controller_and_prediction_contract(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("OPENAI_API_KEY", "synthetic-api-key")
    sandbox = LocalTestSandbox(tmp_path / "sandbox")
    actions = [WRITE_INVALID, Submit(), REPAIR, Submit()]
    connection = MagicMock()
    connection.getresponse.return_value.status = 200
    connection.getresponse.return_value.read.side_effect = [
        json.dumps(
            {
                "status": "completed",
                "usage": {"input_tokens": 100, "output_tokens": 16},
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
        for action in actions
    ]
    with patch("runner.models.HTTPSConnection", return_value=connection) as connect:
        result, path = run_attempt(
            JOB,
            synthetic_wav(),
            OpenAIModel(),
            lambda: sandbox,
            trace_root=tmp_path / "runs",
            trial_id="trial",
            limits=AgentLimits(max_turns=4, max_output_tokens=64),
        )
    metadata, events, saved = read_attempt(path)
    assert isinstance(result, CompletedResult) and saved == result
    assert metadata.model == OpenAIModel().name
    assert sandbox.commands == 2 and sandbox.terminated
    assert connect.call_count == 4
    connect.assert_called_with("api.openai.com", timeout=60)
    requests = connection.request.call_args_list
    bodies = [json.loads(request.kwargs["body"]) for request in requests]
    assert [body["max_output_tokens"] for body in bodies] == [64, 48, 32, 16]
    assert all(
        body["store"] is False and body["parallel_tool_calls"] is False
        for body in bodies
    )
    assert all(
        [tool["name"] for tool in body["tools"]] == ["run_python", "submit"]
        for body in bodies
    )
    assert requests[0].kwargs["headers"]["Authorization"] == "Bearer synthetic-api-key"
    assert "synthetic-api-key" not in str(bodies)
    assert "event end exceeds clip duration" in bodies[2]["input"]
    assert events[-1].kind == TraceEventKind.FINISHED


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
    response = parse_openai_turn(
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
