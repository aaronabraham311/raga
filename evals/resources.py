from decimal import Decimal
from pathlib import Path

from evals.enums import InferenceLimit
from evals.persistence import replace_private
from evals.requests import RequestArchive
from evals.schemas import InferenceCall, InferenceResources, TrialRequest
from runner.enums import TraceEventKind, TranscriptionMode
from runner.modal_sandbox import CPU_LIMIT, MEMORY_LIMIT_MIB
from runner.schemas import ModelUsage
from runner.tracing import read_attempt


def _usage(calls: tuple[InferenceCall, ...]) -> ModelUsage:
    totals = {}
    for name in ModelUsage.model_fields:
        values = [getattr(call.usage, name) if call.usage else None for call in calls]
        totals[name] = (
            None
            if any(value is None for value in values)
            else float(sum((Decimal(str(value)) for value in values), Decimal(0)))
            if name == "cost_usd"
            else sum(value for value in values if value is not None)
        )
    return ModelUsage.model_validate(totals)


def collect_resources(
    path: Path,
    request: TrialRequest,
    *,
    elapsed_s: float | None = None,
    interrupted: bool | None = None,
) -> InferenceResources:
    metadata, events, result = read_attempt(path)
    previous = path / "resources.json"
    saved = (
        InferenceResources.model_validate_json(previous.read_bytes())
        if previous.exists()
        else None
    )
    elapsed_complete = elapsed_s is not None or bool(saved and saved.elapsed_complete)
    if elapsed_s is None:
        elapsed_s = (
            saved.elapsed_s
            if saved
            else (events[-1].at - metadata.started_at).total_seconds()
            if events
            else 0.0
        )
    if interrupted is None:
        interrupted = saved.interrupted if saved else result is None
    requested = {
        event.call_id
        for event in events
        if event.kind == TraceEventKind.MODEL_REQUEST and event.call_id is not None
    }
    responses = {
        event.call_id: event
        for event in events
        if event.kind == TraceEventKind.MODEL_RESPONSE
    }
    archives = {}
    for intent in path.glob("requests/*/intent.json"):
        archive = RequestArchive(intent.parent)
        archive.validate(request, path)
        archives[archive.intent.call_id] = archive
    calls = []
    for call_id in sorted(
        requested | archives.keys(),
        key=lambda name: int(name.split("-")[-1]),
    ):
        event = responses.get(call_id)
        archive = archives.get(call_id)
        turn = archive.load_turn() if archive else None
        calls.append(
            InferenceCall(
                call_id=call_id,
                usage=turn.usage if turn else event.usage if event else None,
                response=turn.model_response
                if turn
                else event.model_response
                if event
                else None,
                latency_s=max(0, (event.at - archive.intent.started_at).total_seconds())
                if event and archive
                else None,
            )
        )
    ordered = tuple(calls)
    usage = _usage(ordered)
    tools = sum(event.kind == TraceEventKind.TOOL_CALL for event in events)
    unused = (
        max(0, request.route.max_output_tokens - usage.output_tokens)
        if usage.output_tokens is not None
        else None
    )
    reached = []
    if unused is not None and unused < 16:
        reached.append(InferenceLimit.OUTPUT_TOKENS)
    if len(calls) >= request.route.max_turns:
        reached.append(InferenceLimit.TURNS)
    if tools >= request.route.max_tool_calls:
        reached.append(InferenceLimit.TOOL_CALLS)
    if elapsed_s >= request.route.wall_time_s:
        reached.append(InferenceLimit.WALL_TIME)
    truncated = any(
        call.response
        and (
            call.response.incomplete_reason == "max_output_tokens"
            or call.response.finish_reason
            in ("length", "max_tokens", "max_output_tokens")
        )
        for call in calls
    )
    statuses_known = all(
        call.response and call.response.status == "completed" for call in calls
    )
    python = request.mode == TranscriptionMode.AUTONOMOUS
    return InferenceResources(
        v=1,
        mode=request.mode,
        route=request.route,
        elapsed_s=elapsed_s,
        elapsed_complete=elapsed_complete,
        interrupted=interrupted,
        calls=ordered,
        usage=usage,
        reported_cost_usd=float(
            sum(
                (
                    Decimal(str(call.usage.cost_usd))
                    for call in calls
                    if call.usage and call.usage.cost_usd is not None
                ),
                Decimal(0),
            )
        ),
        model_requests=len(calls),
        tool_calls=tools,
        unanswered_requests=sum(call.usage is None for call in calls),
        sandbox_cpu_s=None if python else 0.0,
        sandbox_cpu_unavailable=python,
        sandbox_cpu_limit=CPU_LIMIT if python else None,
        sandbox_memory_mib=MEMORY_LIMIT_MIB if python else None,
        unused_output_tokens=unused,
        unused_turns=max(0, request.route.max_turns - len(calls)),
        output_truncated=True if truncated else False if statuses_known else None,
        reached_limits=tuple(reached),
    )


def save_resources(
    path: Path, request: TrialRequest, elapsed_s: float, *, interrupted: bool
) -> None:
    report = collect_resources(
        path, request, elapsed_s=elapsed_s, interrupted=interrupted
    )
    replace_private(path / "resources.json", report.model_dump_json(indent=2))
