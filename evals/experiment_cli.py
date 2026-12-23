import argparse
import json
from pathlib import Path

from evals.enums import ExecutionKind, ExperimentMode
from evals.experiment import run_experiment
from evals.experiment_plan import create_experiment_plan, trial_ledger
from evals.parsers import parse_experiment_plan
from evals.pilot import create_pilot_plan
from evals.schemas import ModelRoute, TrialRequest, TrialResponse
from runner.enums import ResultStatus, TranscriptionTask
from runner.schemas import (
    ChordEvent,
    ChordPrediction,
    CompletedResult,
    MelodyPrediction,
    ModelUsage,
)
from runner.tracing import write_private_file


class OfflineMock:
    # Deliberately uninformative: exercise the ledger and scorer without labels.
    execution = ExecutionKind.OFFLINE_MOCK

    def __call__(self, request: TrialRequest) -> TrialResponse:
        prediction = (
            ChordPrediction(
                v=1,
                task=TranscriptionTask.CHORDS,
                events=(ChordEvent(start=0, end=request.job.duration_s, chord="N"),),
            )
            if request.job.task == TranscriptionTask.CHORDS
            else MelodyPrediction(v=1, task=TranscriptionTask.MELODY, events=())
        )
        return TrialResponse(
            result=CompletedResult(
                v=1,
                id=request.job.id,
                status=ResultStatus.COMPLETE,
                prediction=prediction,
            ),
            usage=ModelUsage(input_tokens=0, output_tokens=0, cost_usd=0.0),
        )


def main(argv: list[str]) -> None:
    parser = argparse.ArgumentParser(
        description="Freeze and replay private experiment trials; no live provider dispatch."
    )
    commands = parser.add_subparsers(dest="command", required=True)
    configure = commands.add_parser(
        "plan", help="Freeze a configurable experiment from JSON."
    )
    configure.add_argument("config", type=Path)
    configure.add_argument(
        "plan", type=Path, help="Private destination under ignored runs/."
    )
    pilot = commands.add_parser(
        "pilot", help="Freeze the six-clip pilot from its saved specification."
    )
    pilot.add_argument("outputs", type=Path)
    pilot.add_argument("dataset", type=Path)
    pilot.add_argument(
        "plan", type=Path, help="Private destination, preferably under ignored runs/."
    )
    pilot.add_argument("--model", default="google/gemini-4-carbon")
    pilot.add_argument("--provider", default="Google")
    pilot.add_argument("--reasoning-effort", default="low")
    pilot.add_argument("--max-output-tokens", type=int, default=3000)
    pilot.add_argument("--repeat", type=int, action="append")
    pilot.add_argument(
        "--mock",
        action="store_true",
        help="Freeze as an offline mock; cannot be resumed with a provider executor.",
    )
    experiment = commands.add_parser(
        "experiment", help="Preview, mock, replay or score a frozen plan offline."
    )
    experiment.add_argument("plan", type=Path)
    experiment.add_argument("root", type=Path)
    experiment.add_argument(
        "--mode", choices=["preview", "mock", "replay", "score-only"], default="preview"
    )
    experiment.add_argument(
        "--stop-after", type=int, help="Maximum new mock attempts this invocation."
    )
    experiment.add_argument("--retry-failed", action="store_true")
    experiment.add_argument(
        "--reconcile", action="append", default=[], metavar="ATTEMPT_ID=TOTAL_USD"
    )
    try:
        args = parser.parse_args(argv)
        if args.command in ("plan", "pilot"):
            plan = (
                create_experiment_plan(args.config)
                if args.command == "plan"
                else create_pilot_plan(
                    args.outputs,
                    args.dataset,
                    route=ModelRoute(
                        model=args.model,
                        provider=args.provider,
                        reasoning_effort=args.reasoning_effort,
                        max_output_tokens=args.max_output_tokens,
                    ),
                    repeats=args.repeat or (1,),
                    execution=ExecutionKind.OFFLINE_MOCK
                    if args.mock
                    else ExecutionKind.PROVIDER,
                )
            )
            args.plan.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            write_private_file(args.plan, plan.model_dump_json(indent=2))
            print(
                json.dumps(
                    {
                        "plan": str(args.plan),
                        "experiment_id": plan.experiment_id,
                        "execution": plan.execution,
                        "trials": len(trial_ledger(plan)),
                    }
                )
            )
            return
        plan = parse_experiment_plan(args.plan.read_bytes())
        reconciliations = {}
        for item in args.reconcile:
            attempt_id, cost = item.split("=", 1)
            if attempt_id in reconciliations:
                raise ValueError("duplicate reconciliation")
            reconciliations[attempt_id] = float(cost)
        mock = args.mode == "mock"
        report = run_experiment(
            args.root,
            plan,
            mode=ExperimentMode.RUN if mock else ExperimentMode(args.mode),
            executor=OfflineMock() if mock else None,
            budget_usd=1.0 if mock else None,
            estimated_attempt_cost_usd=0.01 if mock else None,
            max_trials=args.stop_after,
            retry_failed=args.retry_failed,
            reconciliations=reconciliations,
        )
        print(report.model_dump_json(indent=2))
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
