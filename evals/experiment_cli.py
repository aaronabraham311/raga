import argparse
import json
from pathlib import Path

from modal.exception import Error as ModalError

from evals.enums import ExecutionKind, ExperimentMode
from evals.experiment import run_experiment
from evals.experiment_plan import create_experiment_plan, trial_ledger
from evals.experiment_queue import run_queue
from evals.parsers import parse_experiment_plan
from evals.pilot import create_pilot_plan
from evals.schemas import ModelRoute, TrialRequest, TrialResponse
from evals.spending.authority import FileBudgetAuthority
from evals.spending.modal_costs import print_sandbox_costs
from evals.spending.parsers import parse_spending_policy
from evals.transcription import TranscriptionExecutor
from runner.enums import ResultStatus, TranscriptionTask
from runner.schemas import (
    ChordEvent,
    ChordPrediction,
    CompletedResult,
    MelodyPrediction,
    ModelUsage,
    NotesPrediction,
)
from runner.tracing import write_private_file


class OfflineMock:
    execution = ExecutionKind.OFFLINE_MOCK

    def __call__(self, request: TrialRequest) -> TrialResponse:
        if request.job.task == TranscriptionTask.CHORDS:
            prediction = ChordPrediction(
                v=1,
                task=TranscriptionTask.CHORDS,
                events=(ChordEvent(start=0, end=request.job.duration_s, chord="N"),),
            )
        elif request.job.task == TranscriptionTask.NOTES:
            prediction = NotesPrediction(v=1, task=TranscriptionTask.NOTES, events=())
        else:
            prediction = MelodyPrediction(v=1, task=TranscriptionTask.MELODY, events=())
        return TrialResponse(
            result=CompletedResult(
                v=1,
                id=request.job.id,
                status=ResultStatus.COMPLETE,
                prediction=prediction,
            ),
            usage=ModelUsage(input_tokens=0, output_tokens=0, cost_usd=0.0),
        )


def _execution_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "plan",
        type=Path,
        help="Frozen plan, or JSON queue configuration for the queue command.",
    )
    parser.add_argument("root", type=Path)
    parser.add_argument(
        "--mode",
        choices=["preview", "run", "mock", "replay", "score-only"],
        default="preview",
        help="run dispatches provider requests with explicit budget and transfer permissions; preview makes no inference; mock uses constant zero-cost responses; replay reads saved grades; score-only rebuilds grades from saved predictions.",
    )
    parser.add_argument(
        "--budget-usd",
        type=float,
        help="Approved model limit: aggregate for a queue, per experiment for standalone execution. Sandbox allowance is separate.",
    )
    parser.add_argument(
        "--estimated-attempt-cost-usd",
        type=float,
        help="Legacy per-trial estimate for unguarded experiments/mocks. Provider queues require a policy and current bounded authority instead.",
    )
    parser.add_argument(
        "--stop-after", type=int, help="Maximum new attempts this invocation."
    )
    parser.add_argument(
        "--retry-failed",
        action="store_true",
        help="Explicitly retry failed/interrupted trials after any unknown charges are reconciled.",
    )
    parser.add_argument(
        "--reconcile",
        action="append",
        default=[],
        metavar="ATTEMPT_ID=TOTAL_USD",
        help="Record the verified total cost of an attempt with missing billing data.",
    )


def main(argv: list[str]) -> None:
    parser = argparse.ArgumentParser(
        description="Freeze, preview, execute and replay private experiment trials."
    )
    commands = parser.add_subparsers(dest="command", required=True)
    configure = commands.add_parser(
        "plan",
        help="Freeze a configurable experiment from JSON.",
        description="Validate local manifests, audio and prompts, then freeze one experiment. Paths resolve relative to the config file.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Example configs (adapt paths, recordings and model routes):\n"
            "  evals/examples/guidance-pilot.json\n"
            "  evals/examples/chord-repeatability.json\n"
            "  evals/examples/autonomous-chords.json\n  evals/examples/matched-budgets.json\n\n"
            "Use a distinct experiment_id and run directory for each experiment:\n"
            "  python -m evals.batch plan runs/one.json runs/one/plan.json\n"
            "  python -m evals.batch experiment runs/one/plan.json runs/one --mode preview\n\n"
            "Condition text in a recording prompt file overrides common text.\n"
            "Autonomous and direct_multiturn modes ignore custom prompt text and use fixed task/schema/limits instructions.\n"
            "Freeze after editing or committing. Changes to frozen inputs or code\n"
            "require a new plan, explicit new experiment_id and run directory. Keep private files under runs/\n"
            "and datasets/. Provider routes require a capability snapshot and explicit transfer permissions."
        ),
    )
    configure.add_argument("config", type=Path, help="JSON ExperimentConfig.")
    configure.add_argument(
        "plan", type=Path, help="Private destination under ignored runs/."
    )
    pilot = commands.add_parser(
        "pilot", help="Freeze the six-clip pilot from its saved specification."
    )
    pilot.add_argument(
        "outputs",
        type=Path,
        help="Directory containing pilot-prompts.json and selection.jsonl.",
    )
    pilot.add_argument(
        "dataset", type=Path, help="Prepared AAM dataset root containing manifest.json."
    )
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
        "experiment",
        help="Preview, execute, mock, replay or score a frozen plan.",
        description="Use the original local audio, references and source revision. Completed predictions are never dispatched again, including after grading failures.",
    )
    queue = commands.add_parser(
        "queue",
        help="Run an ordered collection of frozen experiments serially and resume it safely.",
        description='JSON: {"v": 1, "plans": ["guidance-plan.json", "repeatability-plan.json"]}. Paths resolve from the queue file. Experiments bind to one archive across all worktrees of this repository. RAGA_EXPERIMENT_REGISTRY explicitly selects a separate registry scope.',
    )
    costs = commands.add_parser(
        "sandbox-costs",
        help="Read observed Modal costs grouped by trial and reservation. Does not settle charges.",
    )
    costs.add_argument("experiment_id")
    costs.add_argument(
        "--hours",
        type=int,
        default=24,
        help="UTC hour buckets, including the current partial hour (1–168).",
    )
    _execution_arguments(experiment)
    _execution_arguments(queue)
    queue.add_argument(
        "--spending-policy",
        type=Path,
        help="Frozen JSON SpendingPolicy with queue, experiment and separate sandbox allowances.",
    )
    queue.add_argument(
        "--spending-snapshot",
        type=Path,
        help="Externally verified, refreshed JSON AuthoritySnapshot. Read before each dispatch; missing/stale/unbounded data blocks spending. Does not fetch billing or prices automatically.",
    )
    try:
        args = parser.parse_args(argv)
        if args.command == "sandbox-costs":
            print_sandbox_costs(args.experiment_id, args.hours)
            return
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
        reconciliations = {}
        for item in args.reconcile:
            attempt_id, cost = item.split("=", 1)
            if attempt_id in reconciliations:
                raise ValueError("duplicate reconciliation")
            reconciliations[attempt_id] = float(cost)
        mock = args.mode == "mock"
        provider = args.mode == "run"
        if args.command == "queue" and reconciliations:
            raise ValueError(
                "reconcile the individual experiment archive, then resume the queue"
            )
        if args.command == "queue":
            report = run_queue(
                args.plan,
                args.root,
                mode=ExperimentMode.RUN
                if mock or provider
                else ExperimentMode(args.mode),
                executor=OfflineMock()
                if mock
                else TranscriptionExecutor()
                if provider
                else None,
                budget_usd=1.0 if mock else args.budget_usd,
                estimated_attempt_cost_usd=0.01
                if mock
                else args.estimated_attempt_cost_usd,
                max_trials=args.stop_after,
                retry_failed=args.retry_failed,
                spending_policy=parse_spending_policy(args.spending_policy.read_bytes())
                if args.spending_policy
                else None,
                spending_authority=FileBudgetAuthority(args.spending_snapshot)
                if args.spending_snapshot
                else None,
            )
            print(report.model_dump_json(indent=2))
            return
        plan = parse_experiment_plan(args.plan.read_bytes())
        report = run_experiment(
            args.root,
            plan,
            mode=ExperimentMode.RUN if mock or provider else ExperimentMode(args.mode),
            executor=OfflineMock()
            if mock
            else TranscriptionExecutor()
            if provider
            else None,
            budget_usd=1.0 if mock else args.budget_usd,
            estimated_attempt_cost_usd=0.01
            if mock
            else args.estimated_attempt_cost_usd,
            max_trials=args.stop_after,
            retry_failed=args.retry_failed,
            reconciliations=reconciliations,
        )
        print(report.model_dump_json(indent=2))
    except (ValueError, OSError, ModalError) as exc:
        parser.error(str(exc))
