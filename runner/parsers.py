import json

from pydantic import TypeAdapter

from runner.enums import TraceEventKind
from runner.schemas import (
    AgentAction,
    AttemptMetadata,
    ChordPrediction,
    CompletedResult,
    Grade,
    ModelResponseMetadata,
    ModelTurn,
    ModelUsage,
    Prediction,
    TraceEvent,
    TranscriptionJob,
    TranscriptionResult,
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
        model=response.get("model"),
        provider=provider,
        generation_id=response.get("id"),
    )
    turn = ModelTurn(action=None, usage=usage, model_response=model_response)
    if response.get("status") != "completed" or response.get("error") is not None:
        return turn.model_copy(update={"error": "model response incomplete"})
    calls = [item for item in response["output"] if item["type"] == "function_call"]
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


def parse_listening_action(reply: str) -> dict:
    """Extract one command without interpreting arbitrary program text."""
    text = reply.strip()
    if text.startswith("```") and text.endswith("```"):
        text = text[3:-3].removeprefix("json").strip()

    def fields(entries: list[tuple[str, object]]) -> dict:
        result = {}
        for key, value in entries:
            key = key.strip()
            if key in result:
                raise ValueError(f"Duplicate command field {key!r}")
            result[key] = value
        return result

    action = json.loads(text, object_pairs_hook=fields)
    # Check nested arguments too, including exponent overflow, before logging.
    json.dumps(action, allow_nan=False)
    if not isinstance(action, dict) or not isinstance(action.get("tool"), str):
        raise ValueError("Return one JSON object with a tool name")
    return action


def parse_chord_starts(job: TranscriptionJob, pairs: list) -> list[dict]:
    if (
        not isinstance(pairs, list)
        or not pairs
        or not all(
            isinstance(pair, list)
            and len(pair) == 2
            and type(pair[0]) in (int, float)
            and isinstance(pair[1], str)
            for pair in pairs
        )
    ):
        raise ValueError("Use [[0, chord], [time, chord], ...] with numeric seconds")
    events = [
        dict(start=start, end=end, chord=label)
        for (start, label), (end, _) in zip(
            pairs, pairs[1:] + [[job.duration_s, None]], strict=True
        )
    ]
    parse_prediction(job, json.dumps(dict(v=1, task="chords", events=events)))
    return events


def parse_revision(
    job: TranscriptionJob, current: list[dict], action: dict, *, native: bool
) -> list[dict]:
    """Apply a full replacement or a set of disjoint interval edits atomically."""
    tool = action["tool"]
    if tool not in ("review", "submit"):
        raise ValueError("Use review with checks, or submit")
    checks = action.get("checks", [])
    if not isinstance(checks, list) or not all(
        isinstance(c, dict) and isinstance(c.get("tool"), str) for c in checks
    ):
        raise ValueError("checks must be a list of tool objects")
    if (tool == "review") != bool(checks):
        raise ValueError("Review requires checks. Submit takes no checks")
    if native and sum(c["tool"] in ("listen", "mix", "ab") for c in checks) > 1:
        raise ValueError(
            "One audio attachment per turn. Combine a listen or mix with other measurements"
        )
    decisions = {"chart", "edits", "keep"}.intersection(action)
    if not decisions and tool == "submit":
        return current
    if len(decisions) != 1 or ("keep" in decisions and action["keep"] is not True):
        raise ValueError("Choose one of chart, edits, or keep:true")
    if "keep" in decisions:
        return current
    if "chart" in decisions:
        return parse_chord_starts(job, action["chart"])
    edits = action["edits"]
    if not isinstance(edits, list) or not edits:
        raise ValueError("Use nonempty edits or keep:true")
    starts = {e["start"]: e["chord"] for e in current}
    last = 0
    for edit in edits:
        if not isinstance(edit, list) or len(edit) != 3:
            raise ValueError("Each edit is [start,end,chord]")
        start, end, label = edit
        if (
            type(start) not in (int, float)
            or type(end) not in (int, float)
            or not isinstance(label, str)
        ):
            raise ValueError("Use numeric seconds and a chord name")
        if job.duration_s < end <= job.duration_s + 0.0000051:
            end = job.duration_s
        if not last <= start < end <= job.duration_s:
            raise ValueError("Use ordered, nonoverlapping intervals within the clip")
        last = end
        starts = {s: c for s, c in starts.items() if not start <= s < end}
        starts[start] = label
        if end < job.duration_s:
            starts[end] = next(
                e["chord"] for e in current if e["start"] <= end < e["end"]
            )
    pairs = []
    for time, label in sorted(starts.items()):
        if not pairs or label != pairs[-1][1]:
            pairs.append([time, label])
    return parse_chord_starts(job, pairs)


def parse_review_action(reply: str, *, flexible: bool = False) -> dict:
    """Support direct checks, including JSON lines, as an implicit keep decision."""
    tools = {
        "ab",
        "help",
        "feedback",
        "listen",
        "mix",
        "consult",
        "pitch",
        "bass",
        "compare",
        "beats",
        "spectrum",
    }
    try:
        action = parse_listening_action(reply)
    except json.JSONDecodeError as exc:
        lines = [line for line in reply.splitlines() if line.strip()]
        if len(lines) < 2:
            raise
        checks = [parse_listening_action(line) for line in lines]
        if any(check["tool"] not in tools for check in checks):
            raise exc
        return dict(tool="review", keep=True, checks=checks)
    if action["tool"] in tools:
        if flexible and "checks" not in action:
            decisions = {
                k: action.pop(k) for k in ("chart", "edits", "keep") if k in action
            }
            if not decisions or decisions == {"edits": []}:
                decisions = {"keep": True}
            return dict(
                tool="review",
                checks=[action],
                heard=action.get("heard", ""),
                **decisions,
            )
        if {"chart", "edits", "checks", "keep"}.intersection(action):
            raise ValueError("Use review to combine checks with chart decisions")
        return dict(
            tool="review", keep=True, checks=[action], heard=action.get("heard", "")
        )
    if (
        action["tool"] == "review"
        and action.get("checks")
        and "chart" not in action
        and "keep" not in action
        and action.get("edits", []) == []
    ):
        action.pop("edits", None)
        action["keep"] = True
    return action
