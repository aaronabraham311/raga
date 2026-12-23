import argparse
import json
from pathlib import Path

from evals.baselines.bootstrap import setup_baselines
from evals.baselines.parsers import parse_baselines, parse_report_groups
from evals.baselines.planning import freeze_baselines
from evals.baselines.reporting import summarize
from evals.baselines.runtime import BaselineExecutor
from evals.enums import ExecutionKind, ExperimentMode
from evals.experiment import run_experiment
from evals.experiment_plan import build_experiment_plan, frozen_file
from evals.parsers import parse_experiment_config, parse_experiment_plan
from runner.tracing import write_private_file


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Pin and compare audio-only local chord and polyphonic note baselines using the shared experiment runner. Private references remain in the scorer."
    )
    commands = parser.add_subparsers(dest="command", required=True)
    setup = commands.add_parser(
        "setup",
        help="Create pinned CPU specialist checkouts/environments on macOS arm64; defaults to Signal and BTC.",
        description="Downloads pinned upstream code/checkpoints and installs exact dependencies in separate Python 3.10.13 environments. Existing differing files/environments are refused. Use ../raga-baselines or ./raga-baselines; generated assets stay local.",
    )
    setup.add_argument("root", type=Path)
    setup.add_argument(
        "--notes-only",
        action="store_true",
        help="Set up note baselines only (Basic Pitch by default).",
    )
    setup.add_argument(
        "--with-riley",
        action="store_true",
        help="Add riley_fl and riley_gaps (paper checkpoint) to --notes-only.",
    )
    setup.add_argument(
        "--with-chordformer",
        action="store_true",
        help="Opt into the five-checkpoint local diagnostic; redistribution terms remain unresolved.",
    )
    setup.add_argument(
        "--local-weights",
        type=Path,
        help="Optional existing bundle containing fitted.npy, sparse.npz and transition.npy with the shipped hashes. Enables Fitted/Sparse; their weights have no public download configured.",
    )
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
    summary.add_argument(
        "--groups",
        type=Path,
        help="JSON with v=1 and assignments of dataset, recording_id and group. Must cover every selected recording exactly. Default groups by dataset without inferring performance type from filenames.",
    )
    args = parser.parse_args()
    if args.command == "setup":
        result = setup_baselines(
            args.root,
            with_chordformer=args.with_chordformer,
            local_weights=args.local_weights,
            notes_only=args.notes_only,
            with_riley=args.with_riley,
        )
        print(result.model_dump_json(indent=2))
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
                [
                    row.model_dump(mode="json")
                    for row in summarize(
                        args.root,
                        settings,
                        parse_report_groups(args.groups.read_bytes())
                        if args.groups
                        else None,
                    )
                ],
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
