import json
from pathlib import Path

from evals.schemas import SharedTrialEvent, SharedTrialTrace
from runner.enums import AgentTool, TraceEventKind
from runner.parsers import parse_prediction
from runner.tracing import read_attempt


def shareable_trace(path: Path) -> SharedTrialTrace:
    metadata, events, result = read_attempt(path)
    shared = []
    for event in events:
        tool = None
        prediction = None
        if event.kind == TraceEventKind.TOOL_CALL:
            tool = AgentTool(json.loads(event.text or "{}")["name"])
        elif event.kind == TraceEventKind.SUBMISSION:
            try:
                prediction = parse_prediction(metadata.job, event.text or "")
            except ValueError:
                pass
        shared.append(
            SharedTrialEvent(
                elapsed_s=(event.at - metadata.started_at).total_seconds(),
                kind=event.kind,
                call_id=event.call_id,
                tool=tool,
                usage=event.usage,
                exit_code=event.exit_code,
                prediction=prediction,
            )
        )
    return SharedTrialTrace(
        v=1,
        trial_id=metadata.trial_id,
        attempt_id=metadata.attempt_id,
        model=metadata.model,
        job=metadata.job,
        events=tuple(shared),
        result=result,
    )
