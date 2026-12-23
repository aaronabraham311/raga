import argparse
import json
from pathlib import Path

from evals.enums import InferenceBudgetLevel
from evals.experiment_plan import build_experiment_plan, sha256, trial_ledger
from evals.parsers import parse_experiment_config
from evals.persistence import save_private
from evals.schemas import ExperimentPlan, ExperimentQueue, FrozenFile, InferenceBudget
from runner.enums import TranscriptionMode, TranscriptionTask

DEVELOPMENT_BUDGETS = (
    InferenceBudget(
        level=InferenceBudgetLevel.LOW, output_tokens=4000, wall_time_s=75, turns=4
    ),
    InferenceBudget(
        level=InferenceBudgetLevel.MIDDLE, output_tokens=8000, wall_time_s=150, turns=8
    ),
    InferenceBudget(
        level=InferenceBudgetLevel.HIGH, output_tokens=16000, wall_time_s=300, turns=16
    ),
)


def build_budget_plans(
    config_path: Path,
    *,
    task: TranscriptionTask,
    levels: tuple[InferenceBudgetLevel, ...] = tuple(InferenceBudgetLevel),
) -> tuple[ExperimentPlan, ...]:
    if not levels or len(set(levels)) != len(levels):
        raise ValueError("select distinct budget levels")
    config_path = config_path.resolve(strict=True)
    raw = config_path.read_bytes()
    config = parse_experiment_config(raw)
    if any(not item.include_audio or item.mute_audio for item in config.conditions):
        raise ValueError(
            "budget comparisons require original native audio in every condition"
        )
    if len(config.conditions) != 2 or {item.mode for item in config.conditions} != {
        TranscriptionMode.DIRECT_MULTITURN,
        TranscriptionMode.AUTONOMOUS,
    }:
        raise ValueError(
            "budget comparisons require a multi-turn direct and autonomous pair"
        )
    if any(dataset.prompts is not None for dataset in config.datasets):
        raise ValueError("matched comparisons exclude recording-specific prompt files")
    plans = []
    audio_identity = None
    presets = {budget.level: budget for budget in DEVELOPMENT_BUDGETS}
    for level in levels:
        budget = presets[level]
        routes = tuple(
            route.model_copy(
                update={
                    "max_output_tokens": budget.output_tokens,
                    "wall_time_s": budget.wall_time_s,
                    "max_turns": budget.turns,
                    "max_tool_calls": budget.turns,
                }
            )
            for route in config.routes
        )
        budget_config = config.model_copy(
            update={
                "experiment_id": f"{config.experiment_id}-{task}-{level}",
                "routes": routes,
            }
        )
        plan = build_experiment_plan(
            budget_config,
            config_path.parent,
            inputs=(FrozenFile(path=str(config_path), sha256=sha256(raw)),),
        )
        if any(clip.job.task != task or clip.case.task != task for clip in plan.clips):
            raise ValueError("use a separate configuration for each transcription task")
        prepared = tuple(
            (clip.dataset, clip.case.id, clip.case.prepared_pcm_sha256, clip.wav_sha256)
            for clip in plan.clips
        )
        if audio_identity is not None and prepared != audio_identity:
            raise ValueError("prepared audio differs across inference budgets")
        audio_identity = prepared
        plans.append(plan)
    return tuple(plans)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description="Freeze separate development plans per task and inference budget without dispatching requests.",
        epilog="Requires a direct_multiturn/autonomous pair. Planning makes no provider or sandbox requests. Settings are for development calibration; legacy single-turn direct remains available through the generic experiment planner.",
    )
    parser.add_argument("config", type=Path)
    parser.add_argument(
        "destination",
        type=Path,
        help="New private directory, preferably under ignored runs/.",
    )
    parser.add_argument(
        "--task", type=TranscriptionTask, choices=list(TranscriptionTask), required=True
    )
    parser.add_argument(
        "--budget",
        type=InferenceBudgetLevel,
        choices=list(InferenceBudgetLevel),
        action="append",
    )
    args = parser.parse_args(argv)
    try:
        plans = build_budget_plans(
            args.config,
            task=args.task,
            levels=tuple(args.budget or InferenceBudgetLevel),
        )
        args.destination.mkdir(mode=0o700, parents=True, exist_ok=False)
        names = tuple(f"{plan.experiment_id}.json" for plan in plans)
        for name, plan in zip(names, plans, strict=True):
            save_private(args.destination / name, plan.model_dump_json(indent=2))
        save_private(
            args.destination / "queue.json",
            ExperimentQueue(v=1, plans=names).model_dump_json(indent=2),
        )
        print(
            json.dumps(
                {
                    "queue": str(args.destination / "queue.json"),
                    "plans": len(plans),
                    "trials": sum(len(trial_ledger(plan)) for plan in plans),
                    "dispatched": 0,
                }
            )
        )
    except (ValueError, OSError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
