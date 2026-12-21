from pydantic import TypeAdapter

from runner.enums import TraceEventKind
from runner.schemas import (
    AttemptMetadata,
    ChordPrediction,
    CompletedResult,
    Grade,
    Prediction,
    TraceEvent,
    TranscriptionJob,
    TranscriptionResult,
)

_prediction_adapter = TypeAdapter[Prediction](Prediction)
_result_adapter = TypeAdapter[TranscriptionResult](TranscriptionResult)


def validate_prediction(job: TranscriptionJob, prediction: Prediction) -> None:
    if prediction.task != job.task:
        raise ValueError("prediction task does not match job task")
    if prediction.events and prediction.events[-1].end > job.duration_s:
        raise ValueError("event end exceeds clip duration")
    if isinstance(prediction, ChordPrediction):
        if prediction.events[-1].end != job.duration_s:
            raise ValueError(
                "chord events must cover the entire clip; use N for silence"
            )


def parse_prediction(job: TranscriptionJob, raw_json: str | bytes) -> Prediction:
    prediction = _prediction_adapter.validate_json(raw_json, strict=True)
    validate_prediction(job, prediction)
    return prediction


def parse_result(job: TranscriptionJob, raw_json: str | bytes) -> TranscriptionResult:
    result = _result_adapter.validate_json(raw_json, strict=True)
    if result.id != job.id:
        raise ValueError("result ID does not match job ID")
    if isinstance(result, CompletedResult):
        validate_prediction(job, result.prediction)
    return result


def parse_attempt(raw_json: str | bytes) -> AttemptMetadata:
    return AttemptMetadata.model_validate_json(raw_json)


def validate_call_event(
    event: TraceEvent, calls: dict[str, TraceEventKind | None]
) -> None:
    if event.kind in (TraceEventKind.MODEL_REQUEST, TraceEventKind.TOOL_CALL):
        if event.call_id is None or event.call_id in calls:
            raise ValueError("a call must have a unique ID")
        calls[event.call_id] = (
            TraceEventKind.MODEL_RESPONSE
            if event.kind == TraceEventKind.MODEL_REQUEST
            else TraceEventKind.TOOL_RESULT
        )
    elif event.kind in (TraceEventKind.MODEL_RESPONSE, TraceEventKind.TOOL_RESULT):
        if event.call_id is None or calls.get(event.call_id) != event.kind:
            raise ValueError("call result has no matching request")
        calls[event.call_id] = None


def parse_trace_events(
    raw_jsonl: str, *, completed: bool = False
) -> tuple[TraceEvent, ...]:
    # A controller may be killed during the last append. Only complete lines are committed.
    committed = raw_jsonl[: raw_jsonl.rfind("\n") + 1]
    events = tuple(
        TraceEvent.model_validate_json(line) for line in committed.split("\n")[:-1]
    )
    if any(event.seq != seq for seq, event in enumerate(events, 1)):
        raise ValueError("trace event sequence is invalid")
    if any(event.kind == TraceEventKind.FINISHED for event in events[:-1]):
        raise ValueError("trace contains events after completion")
    calls: dict[str, TraceEventKind | None] = {}
    sandbox_open = False
    for event in events:
        validate_call_event(event, calls)
        if event.kind == TraceEventKind.SANDBOX_CREATED:
            if sandbox_open:
                raise ValueError("attempt already has an open sandbox")
            sandbox_open = True
        elif event.kind == TraceEventKind.SANDBOX_TERMINATED:
            if not sandbox_open:
                raise ValueError("attempt has no open sandbox")
            sandbox_open = False
    if completed and sandbox_open:
        raise ValueError("a completed attempt cannot have an open sandbox")
    if completed and any(calls.values()):
        raise ValueError("a completed attempt cannot have unfinished calls")
    return events


def parse_grade(raw_json: str | bytes) -> Grade:
    return Grade.model_validate_json(raw_json)
