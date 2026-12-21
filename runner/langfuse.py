import hashlib
import json
import os
from datetime import datetime, timedelta
from http.client import HTTPSConnection
from pathlib import Path
from urllib.parse import urlencode, urlsplit

from runner.enums import ResultStatus, RunEnvironment, TraceEventKind
from runner.schemas import (
    AttemptMetadata,
    FailedResult,
    Submit,
    TraceEvent,
    TranscriptionResult,
)
from runner.tracing import current_environment, read_attempt, redact, write_private_file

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
        if end.model_response is not None:
            if end.model_response.model is not None:
                attrs["langfuse.observation.model.name"] = end.model_response.model
            if end.model_response.provider is not None:
                attrs["langfuse.observation.metadata.provider"] = (
                    end.model_response.provider
                )
            if end.model_response.generation_id is not None:
                attrs["langfuse.observation.metadata.generation_id"] = (
                    end.model_response.generation_id
                )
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
        "name": "model"
        if is_model
        else ("submit" if start.text == Submit().model_dump_json() else "run_python"),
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
    values.extend(
        value
        for event in events
        if event.model_response is not None
        for value in event.model_response.model_dump().values()
        if value is not None
    )
    if any(redact(value, truncate=False) != value for value in values):
        raise ValueError(
            "attempt contains sensitive data; review the local archive before publishing"
        )
    common = {
        "langfuse.trace.name": "raga.transcription",
        "langfuse.environment": metadata.environment.value,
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
    if metadata.input_mode is not None:
        common["langfuse.trace.metadata.input_mode"] = metadata.input_mode.value
        common["langfuse.trace.metadata.audio_duration_s"] = str(
            metadata.job.duration_s
        )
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


class LangfuseHTTPError(RuntimeError):
    def __init__(self, status: int) -> None:
        self.status = status
        super().__init__(f"Langfuse returned HTTP {status}")


def _configuration() -> tuple[str, dict[str, str]]:
    public_key = os.environ.get("LANGFUSE_PUBLIC_KEY")
    secret_key = os.environ.get("LANGFUSE_SECRET_KEY")
    if not public_key or not secret_key:
        raise ValueError(
            "LANGFUSE_PUBLIC_KEY and LANGFUSE_SECRET_KEY are required to publish"
        )
    url = urlsplit(os.environ.get("LANGFUSE_BASE_URL", "https://cloud.langfuse.com"))
    if (
        url.scheme != "https"
        or url.netloc not in _CLOUD_HOSTS
        or url.path not in ("", "/")
        or url.query
        or url.fragment
    ):
        raise ValueError(
            "LANGFUSE_BASE_URL must be a supported Langfuse Cloud HTTPS origin"
        )
    headers = {
        "Authorization": f"Bearer {secret_key}",
        "langfuse-project-id": public_key,
        "Content-Type": "application/json",
        "x-langfuse-ingestion-version": "4",
    }
    return url.netloc, headers


def _request(
    host: str,
    headers: dict[str, str],
    method: str,
    target: str,
    payload: dict | None = None,
) -> dict:
    connection = HTTPSConnection(host, timeout=15)
    try:
        body = json.dumps(payload, allow_nan=False) if payload is not None else None
        connection.request(method, target, body, headers)
        response = connection.getresponse()
        if response.status != 200:
            raise LangfuseHTTPError(response.status)
        data = response.read(2 * 1024 * 1024 + 1)
        if len(data) > 2 * 1024 * 1024:
            raise RuntimeError("Langfuse returned an oversized response")
        return json.loads(data) if data else {}
    finally:
        connection.close()


def _require_environment(metadata: AttemptMetadata) -> None:
    if metadata.environment != current_environment():
        raise ValueError("attempt environment does not match RAGA_ENVIRONMENT")


def _project(host: str, headers: dict[str, str], environment: RunEnvironment) -> dict:
    projects = _request(host, headers, "GET", "/api/public/projects")["data"]
    expected = "raga-dev" if environment == RunEnvironment.DEVELOPMENT else "raga-prod"
    if len(projects) != 1 or projects[0]["name"] != expected:
        raise ValueError(
            f"{environment.value} traces require a project-scoped key for {expected}"
        )
    return projects[0]


def _observation_ids(
    host: str, headers: dict[str, str], metadata: AttemptMetadata, end: datetime
) -> list[str]:
    params = {
        "traceId": metadata.attempt_id,
        "fields": "core",
        "limit": "1000",
        "fromStartTime": (metadata.started_at - timedelta(minutes=1)).isoformat(),
        "toStartTime": (end + timedelta(minutes=1)).isoformat(),
    }
    ids: list[str] = []
    while True:
        response = _request(
            host, headers, "GET", "/api/public/v2/observations?" + urlencode(params)
        )
        ids.extend(row["id"] for row in response["data"])
        cursor = response["meta"].get("cursor")
        if not cursor:
            return ids
        params["cursor"] = cursor


def _expected_ids(payload: dict) -> set[str]:
    return {
        span["spanId"] for span in payload["resourceSpans"][0]["scopeSpans"][0]["spans"]
    }


def verify_attempt(path: Path) -> bool:
    metadata, events, result = read_attempt(path)
    _require_environment(metadata)
    payload = build_payload(metadata, events, result)
    host, headers = _configuration()
    _project(host, headers, metadata.environment)
    ids = _observation_ids(host, headers, metadata, events[-1].at)
    return len(ids) == len(set(ids)) and set(ids) == _expected_ids(payload)


def _is_published(receipt: Path, attempt_id: str) -> bool:
    try:
        content = receipt.read_text(encoding="utf-8")
    except FileNotFoundError:
        return False
    if content != attempt_id:
        raise ValueError("publication receipt does not match the attempt")
    return True


def _mark_published(receipt: Path, pending: Path, attempt_id: str) -> None:
    try:
        write_private_file(receipt, attempt_id)
    except FileExistsError:
        _is_published(receipt, attempt_id)
    pending.unlink(missing_ok=True)


def publish_attempt(path: Path) -> str:
    metadata, events, result = read_attempt(path)
    _require_environment(metadata)
    payload = build_payload(metadata, events, result)
    host, headers = _configuration()
    project = _project(host, headers, metadata.environment)
    destination = hashlib.sha256(f"{host}:{project['id']}".encode()).hexdigest()[:16]
    receipt = path / f"langfuse-{destination}.published"
    pending = path / f"langfuse-{destination}.pending"
    if _is_published(receipt, metadata.attempt_id):
        return metadata.attempt_id

    # Claim before checking the remote state. A stale pre-claim GET can otherwise cause a duplicate POST.
    try:
        write_private_file(pending, metadata.attempt_id)
        claimed = True
    except FileExistsError:
        claimed = False
    if _is_published(receipt, metadata.attempt_id):
        if claimed:
            pending.unlink(missing_ok=True)
        return metadata.attempt_id

    try:
        existing = _observation_ids(host, headers, metadata, events[-1].at)
    except Exception:
        if claimed:
            pending.unlink(missing_ok=True)
        raise
    expected = _expected_ids(payload)
    if len(existing) == len(expected) and set(existing) == expected:
        _mark_published(receipt, pending, metadata.attempt_id)
        return metadata.attempt_id
    if (
        existing
        or not claimed
        or any(marker != pending for marker in path.glob("langfuse-*.pending"))
    ):
        raise RuntimeError(
            "Langfuse publication is partial or uncertain; check the existing trace before resending"
        )
    if _is_published(receipt, metadata.attempt_id):
        pending.unlink(missing_ok=True)
        return metadata.attempt_id
    try:
        response = _request(
            host, headers, "POST", "/api/public/otel/v1/traces", payload
        )
        if response.get("partialSuccess", {}).get("rejectedSpans", 0) not in (0, "0"):
            raise RuntimeError("Langfuse rejected one or more trace spans")
    except LangfuseHTTPError as error:
        if 400 <= error.status < 500 and error.status not in (408, 409):
            pending.unlink(missing_ok=True)
        raise
    _mark_published(receipt, pending, metadata.attempt_id)
    return metadata.attempt_id
