import json
from itertools import pairwise

from pydantic import TypeAdapter

from runner.enums import TraceEventKind, TranscriptionTask
from runner.schemas import (
    AgentAction,
    AttemptMetadata,
    ChordEvent,
    ChordOnsets,
    ChordPrediction,
    CompletedResult,
    Grade,
    ModelResponseMetadata,
    ModelTurn,
    ModelUsage,
    NotesPrediction,
    Prediction,
    TraceEvent,
    TranscriptionJob,
    TranscriptionResult,
    TranscriptionTurn,
)

_prediction_adapter = TypeAdapter[Prediction](Prediction)
_result_adapter = TypeAdapter[TranscriptionResult](TranscriptionResult)
_action_adapter = TypeAdapter[AgentAction](AgentAction)


def parse_openrouter_turn(raw_json: bytes) -> ModelTurn:
    response = json.loads(raw_json)
    reported_usage = response.get("usage") or {}
    usage = ModelUsage(
        input_tokens=reported_usage.get("input_tokens"),
        output_tokens=reported_usage.get("output_tokens"),
        cost_usd=reported_usage.get("cost"),
        reasoning_tokens=(reported_usage.get("output_tokens_details") or {}).get(
            "reasoning_tokens"
        ),
    )
    routing = response.get("openrouter_metadata") or {}
    endpoints = routing.get("endpoints") or {}
    provider = next(
        (
            endpoint.get("provider")
            for endpoint in endpoints.get("available", [])
            if endpoint.get("selected") is True
        ),
        None,
    )
    model_response = ModelResponseMetadata(
        status=response.get("status"),
        incomplete_reason=(response.get("incomplete_details") or {}).get("reason"),
        finish_reason=response.get("finish_reason"),
        model=response.get("model"),
        provider=provider,
        generation_id=response.get("id"),
    )
    turn = ModelTurn(action=None, usage=usage, model_response=model_response)
    if response.get("status") != "completed" or response.get("error") is not None:
        return turn.model_copy(update={"error": "model response incomplete"})
    calls = [
        item
        for item in response.get("output", [])
        if item.get("type") == "function_call"
    ]
    if len(calls) != 1:
        return turn.model_copy(update={"error": "expected one tool call"})
    try:
        arguments = json.loads(calls[0]["arguments"])
        # The function name comes from the response envelope, never the arguments.
        if not isinstance(arguments, dict) or "name" in arguments:
            raise ValueError("invalid tool arguments")
        action = _action_adapter.validate_json(
            json.dumps({"name": calls[0]["name"], **arguments}), strict=True
        )
    except KeyError, TypeError, ValueError:
        return turn.model_copy(update={"error": "invalid model tool call"})
    return turn.model_copy(update={"action": action})


def parse_transcription_turn(raw_json: bytes, *, direct: bool) -> TranscriptionTurn:
    response = json.loads(raw_json)
    receipt = parse_openrouter_turn(raw_json)
    turn = TranscriptionTurn(usage=receipt.usage, model_response=receipt.model_response)
    if response.get("status") != "completed" or response.get("error") is not None:
        return turn.model_copy(update={"error": "model response incomplete"})
    outputs = response.get("output", [])
    calls = [item for item in outputs if item.get("type") == "function_call"]
    if direct:
        texts = [
            part.get("text", "")
            for item in outputs
            if item.get("type") == "message"
            for part in item.get("content", [])
            if part.get("type") == "output_text"
        ]
        if calls or len(texts) != 1 or not isinstance(texts[0], str):
            return turn.model_copy(
                update={"error": "expected one JSON text response without tools"}
            )
        return turn.model_copy(update={"text": texts[0]})
    if len(calls) != 1:
        return turn.model_copy(update={"error": "expected one tool call"})
    try:
        arguments = json.loads(calls[0]["arguments"])
        if not isinstance(arguments, dict) or "name" in arguments:
            raise ValueError("invalid tool arguments")
        return TranscriptionTurn.model_validate_json(
            json.dumps(
                {
                    "usage": turn.usage.model_dump(mode="json"),
                    "model_response": turn.model_response.model_dump(mode="json")
                    if turn.model_response
                    else None,
                    "action": {"name": calls[0]["name"], **arguments},
                }
            )
        )
    except KeyError, TypeError, ValueError:
        return turn.model_copy(update={"error": "invalid model tool call"})


def validate_prediction(job: TranscriptionJob, prediction: Prediction) -> None:
    if prediction.task != job.task:
        raise ValueError("prediction task does not match job task")
    if any(event.end > job.duration_s for event in prediction.events):
        raise ValueError("event end exceeds clip duration")
    if isinstance(prediction, ChordPrediction):
        if prediction.events[-1].end != job.duration_s:
            raise ValueError(
                "chord events must cover the entire clip; use N for silence"
            )


def parse_prediction(job: TranscriptionJob, raw_json: str | bytes) -> Prediction:
    prediction = _prediction_adapter.validate_json(raw_json, strict=True)
    validate_prediction(job, prediction)
    if isinstance(prediction, NotesPrediction):
        prediction = prediction.model_copy(
            update={
                "events": tuple(
                    sorted(
                        prediction.events,
                        key=lambda event: (event.start, event.midi, event.end),
                    )
                )
            }
        )
    return prediction


def parse_direct_prediction(job: TranscriptionJob, raw_json: str | bytes) -> Prediction:
    try:
        return parse_prediction(job, raw_json)
    except ValueError:
        if job.task != TranscriptionTask.CHORDS:
            raise
    onsets = ChordOnsets.model_validate_json(raw_json).root
    prediction = ChordPrediction(
        v=1,
        task=TranscriptionTask.CHORDS,
        events=tuple(
            ChordEvent(start=start, end=end, chord=chord)
            for (start, chord), (end, _) in pairwise((*onsets, (job.duration_s, "N")))
        ),
    )
    validate_prediction(job, prediction)
    return prediction


def parse_result(job: TranscriptionJob, raw_json: str | bytes) -> TranscriptionResult:
    result = _result_adapter.validate_json(raw_json, strict=True)
    if result.id != job.id:
        raise ValueError("result ID does not match job ID")
    if isinstance(result, CompletedResult):
        validate_prediction(job, result.prediction)
        if isinstance(result.prediction, NotesPrediction):
            result = result.model_copy(
                update={
                    "prediction": parse_prediction(
                        job, result.prediction.model_dump_json()
                    )
                }
            )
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
