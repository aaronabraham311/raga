from __future__ import annotations

import hashlib
import os
import re
from datetime import UTC, datetime
from pathlib import Path
from types import TracebackType
from uuid import uuid4

from pydantic import TypeAdapter

from runner.enums import (
    AgentInputMode,
    ErrorCode,
    ResultStatus,
    RunEnvironment,
    TraceEventKind,
)
from runner.parsers import (
    parse_attempt,
    parse_grade,
    parse_result,
    parse_trace_events,
    validate_call_event,
)
from runner.schemas import (
    AttemptMetadata,
    CompletedResult,
    FailedResult,
    Grade,
    JobId,
    ModelResponseMetadata,
    ModelUsage,
    TraceEvent,
    TranscriptionError,
    TranscriptionJob,
    TranscriptionResult,
)

_MAX_TEXT = 32768
_SECRET_NAME = re.compile(
    r"(?:^|_)(?:KEY|TOKEN|SECRET|PASSWORD|CREDENTIALS)(?:_|$)", re.I
)
_SECRET_TEXT = re.compile(
    r"(?i)(?:\b(?:sk|pk)-(?:lf-)?[\w-]{8,}|\b(?:Bearer|Basic)\s+[\w./+=-]+|"
    r"\b(?:gh[pousr]_[A-Za-z0-9_]{8,}|AKIA[A-Z0-9]{16})|"
    r"(?<![\w-])(?=[\w-]+[\"']?\s*[:=])(?:[\w-]*(?:api[_-]?key|token|secret|password|credential)[\w-]*)[\"']?\s*[:=]\s*"
    r"(?:\"(?:\\.|[^\"\\\n])*\"|'(?:\\.|[^'\\\n])*'|[^\s,;]+))"
)
_URL_CREDENTIALS = re.compile(r"(?i)(?<![\w+.-])[a-z][a-z0-9+.-]*://[^/\s@]+@")
_MEDIA = re.compile(
    r"(?i)data:[^\s;,]+(?:;[^\s;,]+)*,[ \t\r\n]*[A-Za-z0-9+/=_-]+"
    r"(?:[ \t]*\r?\n[ \t]*[A-Za-z0-9+/=_-]+)*|(?<![A-Za-z0-9+/_-])[A-Za-z0-9+/_-]{128,}={0,2}"
)
_QUOTED_PATH = re.compile(r"(?i)([\"'])(?:[A-Z]:\\|/|~/)[^\"'\n]+\1")
_PATH = re.compile(r"(?i)(?:[A-Z]:\\|(?<![\w/])/(?:[\w.-]+/)+|~/)[^\r\n\"'<>]+")
_AUDIO_FILENAME = re.compile(
    r"(?im)^[^\r\n]*\.(?:wav|mp3|m4a|flac|ogg|aac|aiff|opus)\b[^\r\n]*"
)


def current_environment() -> RunEnvironment:
    try:
        return RunEnvironment(
            os.environ.get("RAGA_ENVIRONMENT", RunEnvironment.DEVELOPMENT.value)
        )
    except ValueError:
        raise ValueError("RAGA_ENVIRONMENT must be development or production") from None


def redact(text: str, *, truncate: bool = True) -> str:
    if truncate and len(text) > _MAX_TEXT:
        return "[oversized trace text truncated]"
    for key, value in os.environ.items():
        if value and len(value) >= 4 and _SECRET_NAME.search(key):
            text = text.replace(value, "[redacted]")
    text = _SECRET_TEXT.sub("[redacted]", text)
    text = _URL_CREDENTIALS.sub("[redacted URL credentials]", text)
    text = _MEDIA.sub("[redacted media]", text)
    text = _QUOTED_PATH.sub("[redacted path]", text)
    text = _PATH.sub("[redacted path]", text)
    text = _AUDIO_FILENAME.sub("[redacted audio filename]", text)
    if truncate and len(text) > _MAX_TEXT:
        suffix = "\n[truncated]"
        text = text[: _MAX_TEXT - len(suffix)] + suffix
    return text


def write_private_file(path: Path, content: str) -> None:
    temp = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    try:
        with os.fdopen(
            os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600),
            "w",
            encoding="utf-8",
        ) as file:
            file.write(content)
            file.flush()
            os.fsync(file.fileno())
        os.link(temp, path)
    finally:
        temp.unlink(missing_ok=True)


class AttemptTrace:
    @classmethod
    def resume(cls, path: Path) -> AttemptTrace:
        metadata, events, result = read_attempt(path)
        if result is not None:
            raise ValueError("cannot resume an attempt with a saved result")
        raw = (path / "events.jsonl").read_bytes()
        committed = raw[: raw.rfind(b"\n") + 1]
        if raw != committed:
            tail = raw[len(committed) :]
            target = path / f"journal-tail-{hashlib.sha256(tail).hexdigest()}.txt"
            if not target.exists():
                write_private_file(target, tail.decode(errors="backslashreplace"))
            with (path / "events.jsonl").open("r+b") as file:
                file.truncate(len(committed))
                file.flush()
                os.fsync(file.fileno())
        trace = cls.__new__(cls)
        trace.metadata, trace.path = metadata, path
        trace._seq = len(events)
        trace._finished = False
        trace._journal_failed = False
        trace._sandbox_open = False
        trace._calls = {}
        for event in events:
            validate_call_event(event, trace._calls)
            if event.kind == TraceEventKind.SANDBOX_CREATED:
                trace._sandbox_open = True
            elif event.kind == TraceEventKind.SANDBOX_TERMINATED:
                trace._sandbox_open = False
        return trace

    def __init__(
        self,
        root: Path,
        trial_id: str,
        job: TranscriptionJob,
        model: str,
        *,
        dataset: str | None = None,
        input_mode: AgentInputMode | None = None,
    ) -> None:
        if any(redact(value) != value for value in (trial_id, job.id)):
            raise ValueError("use opaque, non-sensitive job and trial IDs")
        self.metadata = AttemptMetadata(
            v=1,
            trial_id=TypeAdapter(JobId).validate_python(trial_id),
            attempt_id=uuid4().hex,
            job=job,
            model=redact(model)[:200],
            dataset=redact(dataset)[:200] if dataset is not None else None,
            started_at=datetime.now(UTC),
            environment=current_environment(),
            input_mode=input_mode,
        )
        self.path = root / self.metadata.trial_id / self.metadata.attempt_id
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.path.parent.mkdir(mode=0o700, exist_ok=True)
        self.path.mkdir(mode=0o700)
        write_private_file(self.path / "attempt.json", self.metadata.model_dump_json())
        write_private_file(self.path / "events.jsonl", "")
        self._seq = 0
        self._finished = False
        self._journal_failed = False
        self._sandbox_open = False
        self._calls: dict[str, TraceEventKind | None] = {}

    def __enter__(self) -> AttemptTrace:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        if self._sandbox_open:
            if exc is None:
                raise ValueError("terminate the sandbox before finishing the attempt")
            return
        if (
            not self._finished
            and not self._journal_failed
            and not (self.path / "result.json").exists()
        ):
            code = (
                ErrorCode.TIMEOUT
                if isinstance(exc, TimeoutError)
                else ErrorCode.EXECUTION_ERROR
            )
            message = str(exc) if exc is not None else "attempt exited without a result"
            self.finish(
                FailedResult(
                    v=1,
                    id=self.metadata.job.id,
                    status=ResultStatus.FAILED,
                    error=TranscriptionError(
                        code=code, message=redact(message) or code.value
                    ),
                )
            )

    def record(
        self,
        kind: TraceEventKind,
        *,
        call_id: str | None = None,
        text: str | None = None,
        usage: ModelUsage | None = None,
        exit_code: int | None = None,
        model_response: ModelResponseMetadata | None = None,
    ) -> None:
        if self._journal_failed:
            raise OSError("journal is unavailable after an append failure")
        if self._finished or kind == TraceEventKind.FINISHED:
            raise ValueError("attempt must be open; use finish for a terminal result")
        if kind == TraceEventKind.SANDBOX_CREATED and self._sandbox_open:
            raise ValueError("attempt already has an open sandbox")
        if kind == TraceEventKind.SANDBOX_TERMINATED and not self._sandbox_open:
            raise ValueError("attempt has no open sandbox")
        self._append(
            kind,
            call_id=call_id,
            text=redact(text) if text is not None else None,
            usage=usage,
            exit_code=exit_code,
            model_response=ModelResponseMetadata.model_validate(
                {
                    key: redact(value)[:200] if value is not None else None
                    for key, value in model_response.model_dump().items()
                }
            )
            if model_response is not None
            else None,
        )
        if kind == TraceEventKind.SANDBOX_CREATED:
            self._sandbox_open = True
        elif kind == TraceEventKind.SANDBOX_TERMINATED:
            self._sandbox_open = False

    def _append(
        self,
        kind: TraceEventKind,
        *,
        call_id: str | None = None,
        text: str | None = None,
        usage: ModelUsage | None = None,
        exit_code: int | None = None,
        model_response: ModelResponseMetadata | None = None,
    ) -> None:
        if call_id is not None and redact(call_id) != call_id:
            raise ValueError("use an opaque, non-sensitive call ID")
        event = TraceEvent(
            v=1,
            seq=self._seq + 1,
            at=datetime.now(UTC),
            kind=kind,
            call_id=call_id,
            text=text,
            usage=usage,
            exit_code=exit_code,
            model_response=model_response,
        )
        calls = self._calls.copy()
        validate_call_event(event, calls)
        try:
            with (self.path / "events.jsonl").open("a", encoding="utf-8") as file:
                file.write(event.model_dump_json() + "\n")
                file.flush()
                os.fsync(file.fileno())
        except OSError:
            self._journal_failed = True
            raise
        self._calls = calls
        self._seq = event.seq

    def finish(self, result: TranscriptionResult) -> None:
        if self._journal_failed:
            raise OSError("journal is unavailable after an append failure")
        if self._finished:
            raise ValueError("attempt is already finished")
        if self._sandbox_open:
            raise ValueError("terminate the sandbox before finishing the attempt")
        result = parse_result(self.metadata.job, result.model_dump_json())
        if isinstance(result, CompletedResult) and any(self._calls.values()):
            raise ValueError("a completed attempt cannot have unfinished calls")
        if (
            isinstance(result, CompletedResult)
            and redact(result.model_dump_json(), truncate=False)
            != result.model_dump_json()
        ):
            raise ValueError("prediction contains sensitive data")
        if isinstance(result, FailedResult):
            error = result.error.model_copy(
                update={"message": redact(result.error.message)}
            )
            result = result.model_copy(update={"error": error})
        write_private_file(self.path / "result.json", result.model_dump_json())
        self._append(TraceEventKind.FINISHED)
        self._finished = True


def read_attempt(
    path: Path,
) -> tuple[AttemptMetadata, tuple[TraceEvent, ...], TranscriptionResult | None]:
    metadata = parse_attempt((path / "attempt.json").read_bytes())
    result_path = path / "result.json"
    result = (
        parse_result(metadata.job, result_path.read_bytes())
        if result_path.exists()
        else None
    )
    raw_events = (path / "events.jsonl").read_bytes()
    events = parse_trace_events(
        raw_events[: raw_events.rfind(b"\n") + 1].decode(),
        completed=isinstance(result, CompletedResult),
    )
    if events and events[-1].kind == TraceEventKind.FINISHED:
        if result is None:
            raise ValueError("terminal event is missing its result")
    elif result is not None:
        # The atomic result write is the commit point even if the final marker was interrupted.
        last_at = events[-1].at if events else metadata.started_at
        recovered = TraceEvent(
            v=1,
            seq=len(events) + 1,
            kind=TraceEventKind.FINISHED,
            at=max(last_at, datetime.fromtimestamp(result_path.stat().st_mtime, UTC)),
            text="terminal marker recovered from saved result",
        )
        events += (recovered,)
    return metadata, events, result


def save_grade(
    path: Path, *, scorer: str, scorer_version: str, metrics: dict[str, float]
) -> Grade:
    metadata, _, result = read_attempt(path)
    if not isinstance(result, CompletedResult):
        raise ValueError("attempt has no completed prediction to score")
    grade = Grade(
        v=1,
        attempt_id=metadata.attempt_id,
        prediction_sha256=hashlib.sha256(
            result.prediction.model_dump_json().encode()
        ).hexdigest(),
        scorer=scorer,
        scorer_version=scorer_version,
        metrics=metrics,
    )
    directory = path / "grades" / grade.scorer
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    target = directory / f"{grade.scorer_version}.json"
    try:
        write_private_file(target, grade.model_dump_json())
    except FileExistsError:
        if parse_grade(target.read_bytes()) != grade:
            raise ValueError(
                "grade version already exists with different values"
            ) from None
    return grade
