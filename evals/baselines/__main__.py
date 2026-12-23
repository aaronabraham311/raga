import argparse
import json
from pathlib import Path

from evals.baselines.parsers import parse_baselines
from evals.baselines.planning import freeze_baselines
from evals.baselines.reporting import summarize
from evals.baselines.runtime import BaselineExecutor
from evals.baselines.study5 import import_study5
from evals.enums import ExecutionKind, ExperimentMode
from evals.experiment import run_experiment
from evals.experiment_plan import build_experiment_plan, frozen_file
from evals.parsers import parse_experiment_config, parse_experiment_plan
from runner.tracing import write_private_file


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Pin and compare audio-only local chord baselines using the shared experiment runner. Private references remain in the scorer."
    )
    commands = parser.add_subparsers(dest="command", required=True)
    freeze = commands.add_parser(
        "freeze",
        help="Pin source files, checkpoints, runtime and dependency locks from local settings.",
    )
    freeze.add_argument("config", type=Path)
    freeze.add_argument("output", type=Path)
    plan_command = commands.add_parser(
        "plan",
        help="Freeze a configured local experiment together with all baseline assets.",
    )
    plan_command.add_argument("config", type=Path)
    plan_command.add_argument("baselines", type=Path)
    plan_command.add_argument("output", type=Path)
    study5 = commands.add_parser(
        "import-study5",
        help="Verify original crops and import all 180 archived local predictions without executing archived programs.",
    )
    study5.add_argument("repo", type=Path)
    study5.add_argument("output", type=Path)
    run = commands.add_parser(
        "run",
        help="Execute a frozen local_baseline experiment; replay and score-only never initialize model workers.",
    )
    run.add_argument("plan", type=Path)
    run.add_argument("baselines", type=Path)
    run.add_argument("root", type=Path)
    run.add_argument(
        "--mode",
        choices=[mode.value for mode in ExperimentMode],
        default=ExperimentMode.PREVIEW.value,
    )
    run.add_argument("--stop-after", type=int)
    run.add_argument("--retry-failed", action="store_true")
    summary = commands.add_parser(
        "report",
        help="Report coverage, failures, macro harmony/timing metrics and measured latency by audio group.",
    )
    summary.add_argument("root", type=Path)
    summary.add_argument("baselines", type=Path)
    args = parser.parse_args()
    if args.command == "import-study5":
        result = import_study5(args.repo, args.output)
        print(
            f"Imported {len(result.expectations)} predictions on {len(result.cases)} excerpts."
        )
        return
    if args.command == "freeze":
        result = freeze_baselines(args.config)
        write_private_file(args.output, result.model_dump_json(indent=2))
        print(args.output)
        return
    settings = parse_baselines(args.baselines.read_bytes())
    if args.command == "plan":
        config = parse_experiment_config(args.config.read_bytes())
        if config.execution != ExecutionKind.LOCAL_BASELINE:
            parser.error("baseline plan requires local_baseline execution")
        assets = {
            frozen_file(args.config),
            frozen_file(args.baselines),
            *(asset for system in settings.systems for asset in system.assets),
        }
        plan = build_experiment_plan(
            config,
            args.config.resolve().parent,
            inputs=tuple(sorted(assets, key=lambda asset: asset.path)),
        )
        write_private_file(args.output, plan.model_dump_json(indent=2))
        print(args.output)
        return
    if args.command == "report":
        print(
            json.dumps(
                [row.model_dump(mode="json") for row in summarize(args.root, settings)],
                indent=2,
            )
        )
        return
    plan = parse_experiment_plan(args.plan.read_bytes())
    if plan.execution != ExecutionKind.LOCAL_BASELINE:
        parser.error("baseline runner requires a frozen local_baseline execution plan")
    if any(
        route.provider != "local"
        or route.model not in {system.name for system in settings.systems}
        for route in plan.routes
    ):
        parser.error("plan routes must select configured local baselines")
    required = {
        frozen_file(args.baselines),
        *(asset for system in settings.systems for asset in system.assets),
    }
    if not required.issubset(set(plan.inputs)):
        parser.error(
            "freeze the baseline settings and all their assets in the experiment inputs"
        )
    mode = ExperimentMode(args.mode)
    executor = (
        BaselineExecutor(settings, args.root / "baselines")
        if mode == ExperimentMode.RUN
        else None
    )
    try:
        report = run_experiment(
            args.root,
            plan,
            mode=mode,
            executor=executor,
            max_trials=args.stop_after,
            retry_failed=args.retry_failed,
        )
    finally:
        if executor is not None:
            executor.close()
    print(report.model_dump_json(indent=2))


if __name__ == "__main__":
    main()
