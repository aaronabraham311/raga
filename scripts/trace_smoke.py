import argparse
import time
from pathlib import Path
from uuid import uuid4

from runner.enums import ResultStatus, RunEnvironment, TraceEventKind, TranscriptionTask
from runner.langfuse import publish_attempt, verify_attempt
from runner.parsers import parse_prediction
from runner.schemas import (
    ChordEvent,
    ChordPrediction,
    CompletedResult,
    ModelUsage,
    TranscriptionJob,
)
from runner.tracing import AttemptTrace, current_environment


def create_fixture_attempts(root: Path) -> tuple[Path, ...]:
    if current_environment() != RunEnvironment.DEVELOPMENT:
        raise ValueError(
            "synthetic trace smoke tests require the development environment"
        )
    job = TranscriptionJob(
        v=1, id="synthetic-clip", task=TranscriptionTask.CHORDS, duration_s=1.0
    )
    trial = f"smoke-{uuid4().hex}"
    result = CompletedResult(
        v=1,
        id=job.id,
        status=ResultStatus.COMPLETE,
        prediction=ChordPrediction(
            v=1,
            task=TranscriptionTask.CHORDS,
            events=(ChordEvent(start=0.0, end=1.0, chord="A"),),
        ),
    )
    paths = []
    for scenario in ("timeout", "repair", "success"):
        try:
            with AttemptTrace(
                root,
                trial if scenario != "success" else f"smoke-{uuid4().hex}",
                job,
                "synthetic-model",
                dataset="synthetic",
            ) as trace:
                paths.append(trace.path)
                trace.record(TraceEventKind.SANDBOX_CREATED, text="synthetic sandbox")
                trace.record(
                    TraceEventKind.MODEL_REQUEST,
                    call_id="call-1",
                    text="Transcribe one second of synthetic audio",
                )
                trace.record(
                    TraceEventKind.MODEL_RESPONSE,
                    call_id="call-1",
                    text="Analyze the clip with Python",
                    usage=ModelUsage(input_tokens=10, output_tokens=5, cost_usd=0.0),
                )
                trace.record(
                    TraceEventKind.TOOL_CALL, call_id="tool-1", text="print(440)"
                )
                if scenario == "timeout":
                    trace.record(TraceEventKind.SANDBOX_TERMINATED, text="confirmed")
                    raise TimeoutError("synthetic sandbox timeout")
                trace.record(
                    TraceEventKind.TOOL_RESULT,
                    call_id="tool-1",
                    text="440",
                    exit_code=0,
                )
                if scenario == "repair":
                    invalid = '{"v":1,"task":"chords","events":[{"start":0,"end":2,"chord":"A"}]}'
                    trace.record(TraceEventKind.SUBMISSION, text=invalid)
                    try:
                        parse_prediction(job, invalid)
                    except ValueError as error:
                        trace.record(TraceEventKind.VALIDATION_ERROR, text=str(error))
                    trace.record(
                        TraceEventKind.MODEL_REQUEST,
                        call_id="call-2",
                        text="Repair the prediction",
                    )
                    trace.record(
                        TraceEventKind.MODEL_RESPONSE,
                        call_id="call-2",
                        text="Corrected the clip duration",
                        usage=ModelUsage(input_tokens=8, output_tokens=4, cost_usd=0.0),
                    )
                trace.record(
                    TraceEventKind.SUBMISSION, text=result.prediction.model_dump_json()
                )
                trace.record(TraceEventKind.SANDBOX_TERMINATED, text="confirmed")
                trace.finish(result)
        except TimeoutError:
            if scenario != "timeout":
                raise
    return tuple(paths)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Create synthetic Raga attempts and optionally publish them to Langfuse."
    )
    parser.add_argument("--root", type=Path, default=Path("runs"))
    parser.add_argument("--publish", action="store_true")
    parser.add_argument(
        "--attempt",
        type=Path,
        help="Publish an existing attempt instead of creating fixture events",
    )
    args = parser.parse_args()
    if args.attempt is not None and not args.publish:
        parser.error("--attempt requires --publish")
    paths = (
        (args.attempt,)
        if args.attempt is not None
        else create_fixture_attempts(args.root)
    )
    for path in paths:
        if not args.publish:
            print(path)
            continue
        trace_id = publish_attempt(path)
        for _ in range(15):
            if verify_attempt(path):
                print(f"Published and verified trace {trace_id}")
                break
            time.sleep(2)
        else:
            raise RuntimeError(
                f"Langfuse has not returned all observations for trace {trace_id}"
            )


if __name__ == "__main__":
    main()
