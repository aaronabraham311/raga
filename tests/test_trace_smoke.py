import subprocess
import sys
from pathlib import Path

from runner.enums import ErrorCode, TraceEventKind
from runner.schemas import CompletedResult, FailedResult
from runner.tracing import read_attempt


def test_reconstruct_after_worker_exits(tmp_path, monkeypatch):
    monkeypatch.delenv("RAGA_ENVIRONMENT", raising=False)
    completed = subprocess.run(
        [sys.executable, "-m", "scripts.trace_smoke", "--root", str(tmp_path)],
        check=True,
        capture_output=True,
        text=True,
    )
    paths = [Path(line) for line in completed.stdout.splitlines()]
    timeout, repair, success = (read_attempt(path) for path in paths)
    assert timeout[0].trial_id == repair[0].trial_id
    assert len({item[0].attempt_id for item in (timeout, repair, success)}) == 3
    assert isinstance(timeout[2], FailedResult)
    assert timeout[2].error.code == ErrorCode.TIMEOUT
    assert any(
        event.kind == TraceEventKind.VALIDATION_ERROR
        and "exceeds clip duration" in (event.text or "")
        for event in repair[1]
    )
    for metadata, events, result in (repair, success):
        assert isinstance(result, CompletedResult)
        assert result.prediction.events[0].end == metadata.job.duration_s
        assert events[-1].kind == TraceEventKind.FINISHED
        assert any(
            event.kind == TraceEventKind.TOOL_CALL and event.text == "print(440)"
            for event in events
        )
