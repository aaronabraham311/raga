import hashlib
import json
from datetime import datetime

from runner.enums import ResultStatus, TraceEventKind
from runner.schemas import (
    AttemptMetadata,
    FailedResult,
    TraceEvent,
    TranscriptionResult,
)
from runner.tracing import redact

_CLOUD_HOSTS = {
    "cloud.langfuse.com",
    "us.cloud.langfuse.com",
    "jp.cloud.langfuse.com",
    "hipaa.cloud.langfuse.com",
}
_START_KINDS = {
    TraceEventKind.MODEL_REQUEST: TraceEventKind.MODEL_RESPONSE,
    TraceEventKind.TOOL_CALL: TraceEventKind.TOOL_RESULT,
}


def _span_id(attempt_id: str, seq: int) -> str:
    return hashlib.sha256(f"{attempt_id}:{seq}".encode()).hexdigest()[:16]


def _attributes(values: dict[str, str]) -> list[dict]:
    return [
        {"key": key, "value": {"stringValue": value}} for key, value in values.items()
    ]


def _timestamps(start: datetime, end: datetime) -> dict[str, str]:
    return {
        "startTimeUnixNano": str(int(start.timestamp() * 1_000_000_000)),
        "endTimeUnixNano": str(int(max(start, end).timestamp() * 1_000_000_000)),
    }


def _call_span(
    start: TraceEvent,
    end: TraceEvent | None,
    finish: TraceEvent,
    metadata: AttemptMetadata,
    common: dict[str, str],
) -> dict:
    is_model = start.kind == TraceEventKind.MODEL_REQUEST
    attrs = common | {
        "langfuse.observation.type": "generation" if is_model else "tool",
        "langfuse.observation.input": json.dumps(start.text),
        "langfuse.observation.metadata.call_id": start.call_id or "",
        "langfuse.observation.metadata.sequence": str(start.seq),
    }
    if is_model:
        attrs["langfuse.observation.model.name"] = metadata.model
    failed = end is None or (end.exit_code is not None and end.exit_code != 0)
    if end is not None:
        attrs["langfuse.observation.output"] = json.dumps(
            {"text": end.text, "exit_code": end.exit_code}
        )
        attrs["langfuse.observation.metadata.end_sequence"] = str(end.seq)
        if end.usage is not None:
            token_counts = {
                key: value
                for key, value in {
                    "input": end.usage.input_tokens,
                    "output": end.usage.output_tokens,
                }.items()
                if value is not None
            }
            if token_counts:
                attrs["langfuse.observation.usage_details"] = json.dumps(token_counts)
            if end.usage.cost_usd is not None:
                attrs["langfuse.observation.cost_details"] = json.dumps(
                    {"total": end.usage.cost_usd}
                )
    else:
        attrs["langfuse.observation.status_message"] = (
            "Call did not return before the attempt ended"
        )
    return {
        "traceId": metadata.attempt_id,
        "spanId": _span_id(metadata.attempt_id, start.seq),
        "parentSpanId": _span_id(metadata.attempt_id, 0),
        "name": "model" if is_model else "run_python",
        **_timestamps(start.at, (end or finish).at),
        "attributes": _attributes(attrs),
        "status": {"code": 2 if failed else 1},
    }


def _event_span(
    event: TraceEvent, metadata: AttemptMetadata, common: dict[str, str]
) -> dict:
    attrs = common | {
        "langfuse.observation.type": "event",
        "langfuse.observation.output": json.dumps(
            {"text": event.text, "exit_code": event.exit_code}
        ),
        "langfuse.observation.metadata.sequence": str(event.seq),
    }
    if event.call_id is not None:
        attrs["langfuse.observation.metadata.call_id"] = event.call_id
    if event.kind == TraceEventKind.VALIDATION_ERROR:
        attrs["langfuse.observation.level"] = "WARNING"
    return {
        "traceId": metadata.attempt_id,
        "spanId": _span_id(metadata.attempt_id, event.seq),
        "parentSpanId": _span_id(metadata.attempt_id, 0),
        "name": event.kind.value,
        **_timestamps(event.at, event.at),
        "attributes": _attributes(attrs),
    }


def build_payload(
    metadata: AttemptMetadata,
    events: tuple[TraceEvent, ...],
    result: TranscriptionResult | None,
) -> dict:
    if result is None or not events or events[-1].kind != TraceEventKind.FINISHED:
        raise ValueError("only finished attempts can be published")
    values = [
        metadata.trial_id,
        metadata.job.id,
        metadata.model,
        metadata.dataset or "",
        result.model_dump_json(),
    ]
    values.extend(event.text or "" for event in events)
    values.extend(event.call_id or "" for event in events)
    if any(redact(value, truncate=False) != value for value in values):
        raise ValueError(
            "attempt contains sensitive data; review the local archive before publishing"
        )
    common = {
        "langfuse.trace.name": "raga.transcription",
        "langfuse.session.id": metadata.trial_id,
        "langfuse.trace.metadata.trial_id": metadata.trial_id,
        "langfuse.trace.metadata.attempt_id": metadata.attempt_id,
        "langfuse.trace.metadata.model": metadata.model,
        "langfuse.trace.metadata.task": metadata.job.task.value,
        "langfuse.trace.metadata.terminal_status": result.status.value,
    }
    if isinstance(result, FailedResult):
        common["langfuse.trace.metadata.error_code"] = result.error.code.value
    if metadata.dataset is not None:
        common["langfuse.trace.metadata.dataset"] = metadata.dataset
    attrs = common | {
        "langfuse.observation.type": "agent",
        "langfuse.observation.input": metadata.job.model_dump_json(),
        "langfuse.observation.output": result.model_dump_json(),
    }
    root = {
        "traceId": metadata.attempt_id,
        "spanId": _span_id(metadata.attempt_id, 0),
        "name": "raga.transcription",
        **_timestamps(metadata.started_at, events[-1].at),
        "attributes": _attributes(attrs),
        "status": {"code": 1 if result.status == ResultStatus.COMPLETE else 2},
    }
    spans = [root]
    completed = {
        event.call_id: event
        for event in events
        if event.kind in _START_KINDS.values() and event.call_id is not None
    }
    matched: set[int] = set()
    for event in events[:-1]:
        if event.kind in _START_KINDS:
            end = completed.get(event.call_id)
            if (
                end is not None
                and end.kind == _START_KINDS[event.kind]
                and end.seq > event.seq
            ):
                matched.add(end.seq)
            else:
                end = None
            spans.append(_call_span(event, end, events[-1], metadata, common))
        elif event.seq not in matched:
            spans.append(_event_span(event, metadata, common))
    return {
        "resourceSpans": [
            {
                "resource": {"attributes": _attributes({"service.name": "raga"})},
                "scopeSpans": [{"scope": {"name": "raga.tracing"}, "spans": spans}],
            }
        ]
    }
