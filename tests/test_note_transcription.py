import io
import json
import wave
from dataclasses import dataclass, field
from unittest.mock import MagicMock

import pytest

from evals.schemas import ModelRoute, TrialRequest
from evals.transcription import TranscriptionExecutor
from runner.controller import PREDICTION_PATH
from runner.enums import ResultStatus, TranscriptionMode, TranscriptionTask
from runner.sandbox import MAX_READ_BYTES
from runner.schemas import (
    CompletedResult,
    ModelUsage,
    NotesPrediction,
    RouteCapabilities,
    RunPython,
    Submit,
    TranscriptionJob,
    TranscriptionTurn,
)
from runner.tracing import AttemptTrace

NOTES = {
    "v": 1,
    "task": "notes",
    "events": [
        {"start": 0.2, "end": 0.9, "midi": 60.2},
        {"start": 0.2, "end": 0.7, "midi": 64.0},
    ],
}


@dataclass
class NoteSandbox:
    files: dict[str, bytes] = field(default_factory=dict)
    terminated: bool = False
    sandbox_id: str = "notes-fixture"
    image_revision: str = "notes-fixture-v1"

    def upload(self, path: str, data: bytes) -> None:
        self.files[path] = data

    def run(self, *command: str) -> int:
        raise AssertionError("persistent cell protocol required")

    def run_cell(self, code: str, output: str, limit: int) -> int:
        self.files[PREDICTION_PATH] = json.dumps(NOTES).encode()
        self.files[output] = b"fixture cell executed"
        return 0

    def read(self, path: str, *, max_bytes: int = MAX_READ_BYTES) -> bytes:
        raw = self.files[path]
        if len(raw) > max_bytes:
            raise ValueError("oversized fixture output")
        return raw

    def terminate(self) -> None:
        self.terminated = True


@pytest.mark.parametrize(
    "mode", [TranscriptionMode.DIRECT_MULTITURN, TranscriptionMode.AUTONOMOUS]
)
def test_note_tasks_run_through_actual_executor_and_save_matching_audio(tmp_path, mode):
    stream = io.BytesIO()
    with wave.open(stream, "wb") as wav:
        wav.setparams((1, 2, 1000, 0, "NONE", "not compressed"))
        wav.writeframes(b"\x00\x01" * 1000)
    audio = stream.getvalue()
    capabilities = RouteCapabilities(
        model="fixture",
        provider="fixture",
        native_audio=True,
        tools=True,
        reasoning_efforts=("low",),
        max_output_tokens=4000,
        source="offline fixture",
    )
    request = TrialRequest(
        trial_id="a" * 64,
        job=TranscriptionJob(
            v=1, id="notes-fixture", task=TranscriptionTask.NOTES, duration_s=1.0
        ),
        audio=audio,
        sandbox_audio=audio,
        prompt="PRIVATE_LABEL_MUST_NOT_APPEAR",
        mode=mode,
        route=ModelRoute(
            model="fixture",
            provider="fixture",
            capabilities=capabilities,
            permit_audio_transfer=True,
            permit_sandbox_transfer=True,
        ),
    )
    usage = ModelUsage(input_tokens=20, output_tokens=16, cost_usd=0.0)
    replies = (
        [
            TranscriptionTurn(
                text=json.dumps({"final": False, "prediction": NOTES}), usage=usage
            ),
            TranscriptionTurn(
                text=json.dumps({"final": True, "prediction": NOTES}), usage=usage
            ),
        ]
        if mode == TranscriptionMode.DIRECT_MULTITURN
        else [
            TranscriptionTurn(action=RunPython(code="pass"), usage=usage),
            TranscriptionTurn(action=Submit(), usage=usage),
        ]
    )
    transport = MagicMock(side_effect=replies)
    sandbox = NoteSandbox()
    factory = MagicMock(return_value=sandbox)
    trace = AttemptTrace(tmp_path, request.trial_id, request.job, "fixture")
    with trace:
        result = TranscriptionExecutor(transport=transport, create_sandbox=factory).run(
            request, trace
        )
        trace.finish(result)
    assert (
        isinstance(result, CompletedResult) and result.status == ResultStatus.COMPLETE
    )
    assert isinstance(result.prediction, NotesPrediction)
    assert len(result.prediction.events) == 2
    bodies = [call.args[0] for call in transport.call_args_list]
    assert len(bodies) == 2
    assert bodies[0]["input"][0]["content"][0] == bodies[1]["input"][0]["content"][0]
    assert "PRIVATE_LABEL" not in json.dumps(bodies)
    assert all("notes" in json.dumps(body) for body in bodies)
    assert (trace.path / "resources.json").exists()
    if mode == TranscriptionMode.DIRECT_MULTITURN:
        factory.assert_not_called()
    else:
        assert sandbox.terminated
        assert (trace.path / "program" / "program.json").exists()
