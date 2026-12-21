from pathlib import Path
from unittest.mock import patch

import pytest

from runner.enums import ErrorCode, ResultStatus, TraceEventKind, TranscriptionTask
from runner.schemas import (
    ChordEvent,
    ChordPrediction,
    CompletedResult,
    FailedResult,
    TranscriptionJob,
)
from runner.tracing import AttemptTrace, read_attempt, redact, save_grade


def _job():
    return TranscriptionJob(v=1, id="j1", task=TranscriptionTask.CHORDS, duration_s=1.0)


def _result(job):
    return CompletedResult(
        v=1,
        id=job.id,
        status=ResultStatus.COMPLETE,
        prediction=ChordPrediction(
            v=1,
            task=TranscriptionTask.CHORDS,
            events=(ChordEvent(start=0.0, end=1.0, chord="A"),),
        ),
    )


def test_redaction_before_disk(tmp_path, monkeypatch):
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "fake-sensitive-value")
    secrets = [
        "fake-sensitive-value",
        "sk-lf-1234567890abc",
        "super-secret-password",
        "/Users/example/private/recording.wav",
        "abc" * 100,
    ]
    with AttemptTrace(tmp_path, "trial", _job(), "fake-model") as trace:
        trace.record(
            TraceEventKind.TOOL_CALL,
            call_id="tool-1",
            text=f'print("{secrets[0]}") {secrets[1]} "password":"{secrets[2]}" {secrets[3]} data:audio/wav;base64,{secrets[4]}',
        )
        trace.record(
            TraceEventKind.TOOL_RESULT, call_id="tool-1", text="." * 40000, exit_code=1
        )
    files = "\n".join(
        path.read_text() for path in trace.path.iterdir() if path.is_file()
    )
    _, events, result = read_attempt(trace.path)
    for secret in secrets:
        assert secret not in files
    assert "[redacted" in files
    assert any(event.text and "truncated" in event.text for event in events)
    assert isinstance(result, FailedResult)
    assert (trace.path.stat().st_mode & 0o777) == 0o700
    assert (trace.path / "events.jsonl").stat().st_mode & 0o777 == 0o600


@pytest.mark.parametrize(
    "source, secret",
    [
        ("/Users/Firstname Lastname/private/report.txt", "Lastname/private/report.txt"),
        ('"password":"secret\\"tail"', "tail"),
        ("postgresql://account:shortpassword@host/database", "shortpassword"),
        (
            "data:audio/wav;base64," + "\n".join(["A" * 76, "B" * 76, "C" * 76]),
            "C" * 76,
        ),
        ("read My Private Song.wav", "My Private Song"),
        (
            "data:audio/wav;base64," + "A" * 76 + "\n    " + "B" * 76 + "\nshortTail",
            "shortTail",
        ),
    ],
)
def test_redaction_does_not_leave_sensitive_suffixes(source, secret):
    assert secret not in redact(source)


def test_grade_versions_and_immutable_result(tmp_path):
    job = _job()
    with AttemptTrace(tmp_path, "trial", job, "fake-model") as trace:
        trace.finish(_result(job))
    path = trace.path
    original = (path / "result.json").read_bytes()
    first = save_grade(
        path, scorer="harmony", scorer_version="1", metrics={"accuracy": 0.5}
    )
    second = save_grade(
        path, scorer="harmony", scorer_version="2", metrics={"accuracy": 0.8}
    )
    assert (
        save_grade(
            path, scorer="harmony", scorer_version="1", metrics={"accuracy": 0.5}
        )
        == first
    )
    with pytest.raises(ValueError, match="already exists"):
        save_grade(
            path, scorer="harmony", scorer_version="1", metrics={"accuracy": 1.0}
        )
    assert first.prediction_sha256 == second.prediction_sha256
    assert (path / "result.json").read_bytes() == original
    assert sorted(p.name for p in (path / "grades/harmony").iterdir()) == [
        "1.json",
        "2.json",
    ]


def test_interrupted_attempt_preserves_committed_events(tmp_path):
    trace = AttemptTrace(tmp_path, "trial", _job(), "fake-model")
    trace.record(TraceEventKind.MODEL_REQUEST, call_id="m1", text="Analyze")
    with (trace.path / "events.jsonl").open("a", encoding="utf-8") as file:
        file.write('{"v":1,"seq":2')
    _, events, result = read_attempt(trace.path)
    assert result is None
    assert len(events) == 1


def test_unicode_line_separators_round_trip(tmp_path):
    job = _job()
    text = "first\u0085second\u2028third\u2029fourth"
    with AttemptTrace(tmp_path, "trial", job, "fake-model") as trace:
        trace.record(TraceEventKind.MODEL_REQUEST, call_id="m1", text=text)
        trace.record(TraceEventKind.MODEL_RESPONSE, call_id="m1", text=text)
        trace.finish(_result(job))
    _, events, _ = read_attempt(trace.path)
    assert events[0].text == events[1].text == text


def test_failed_append_cannot_corrupt_call_state(tmp_path):
    trace = AttemptTrace(tmp_path, "trial", _job(), "fake-model")
    with (
        patch.object(Path, "open", side_effect=OSError("disk error")),
        pytest.raises(OSError, match="disk error"),
    ):
        trace.record(TraceEventKind.MODEL_REQUEST, call_id="m1")
    with pytest.raises(OSError, match="append failure"):
        trace.record(TraceEventKind.MODEL_RESPONSE, call_id="m1")
    _, events, result = read_attempt(trace.path)
    assert events == () and result is None


def test_durable_result_recovers_interrupted_terminal_marker(tmp_path):
    job = _job()
    trace = AttemptTrace(tmp_path, "trial", job, "fake-model")
    with (
        patch.object(trace, "_append", side_effect=OSError("disk error")),
        pytest.raises(OSError),
    ):
        trace.finish(_result(job))
    _, events, result = read_attempt(trace.path)
    assert result == _result(job)
    assert events[-1].kind == TraceEventKind.FINISHED
    assert events[-1].text == "terminal marker recovered from saved result"
    assert save_grade(
        trace.path, scorer="harmony", scorer_version="1", metrics={"accuracy": 1.0}
    )


def test_completed_result_cannot_have_unfinished_calls(tmp_path):
    job = _job()
    trace = AttemptTrace(tmp_path, "trial", job, "fake-model")
    trace.record(TraceEventKind.MODEL_REQUEST, call_id="m1")
    with pytest.raises(ValueError, match="unfinished calls"):
        trace.finish(_result(job))
    (trace.path / "result.json").write_text(_result(job).model_dump_json())
    with pytest.raises(ValueError, match="unfinished calls"):
        read_attempt(trace.path)


def test_call_identifiers_must_match(tmp_path):
    with AttemptTrace(tmp_path, "trial", _job(), "fake-model") as trace:
        with pytest.raises(ValueError, match="matching request"):
            trace.record(TraceEventKind.MODEL_RESPONSE, call_id="m1")
        trace.record(TraceEventKind.MODEL_REQUEST, call_id="m1")
        with pytest.raises(ValueError, match="unique ID"):
            trace.record(TraceEventKind.TOOL_CALL, call_id="m1")
        trace.record(TraceEventKind.MODEL_RESPONSE, call_id="m1")


def test_timeout_records_failure(tmp_path):
    with (
        pytest.raises(TimeoutError),
        AttemptTrace(tmp_path, "trial", _job(), "fake-model") as trace,
    ):
        trace.record(TraceEventKind.TOOL_CALL, call_id="t1", text="print(1)")
        raise TimeoutError("tool timed out")
    _, events, result = read_attempt(trace.path)
    assert isinstance(result, FailedResult)
    assert result.error.code == ErrorCode.TIMEOUT
    assert events[-1].kind == TraceEventKind.FINISHED
