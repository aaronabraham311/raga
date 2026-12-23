from collections.abc import Sequence
from pathlib import Path

from evals.enums import ExecutionKind
from evals.experiment_plan import build_experiment_plan, frozen_file
from evals.parsers import (
    parse_experiment_config,
    parse_manifest,
    parse_recording_prompts,
)
from evals.schemas import ExperimentPlan, ModelRoute, PilotSelection

PILOT_EXAMPLE = Path(__file__).parent / "examples" / "guidance-pilot.json"


def create_pilot_plan(
    outputs: Path,
    dataset_root: Path,
    *,
    route: ModelRoute,
    repeats: Sequence[int] = (1,),
    protocol: str = "raga-guidance-v1",
    execution: ExecutionKind = ExecutionKind.PROVIDER,
) -> ExperimentPlan:
    # Convenience importer for the existing private study; all planning is shared.
    config = parse_experiment_config(PILOT_EXAMPLE.read_bytes())
    expected = set(config.datasets[0].recording_ids)
    conditions = {item.condition for item in config.conditions}
    outputs = outputs.resolve(strict=True)
    prompt_path = outputs / "pilot-prompts.json"
    selection_path = outputs / "selection.jsonl"
    prompts = parse_recording_prompts(prompt_path.read_bytes())
    selected = set()
    for line in selection_path.read_bytes().splitlines():
        if not line.strip():
            continue
        entry = PilotSelection.model_validate_json(line)
        if entry.recording in selected or entry.recording in expected:
            raise ValueError("duplicate recording across selection panels or pilot")
        selected.add(entry.recording)
    if (
        len(prompts) != len(expected)
        or {entry.recording for entry in prompts.values()} != expected
        or any(set(entry.prompts) != conditions for entry in prompts.values())
    ):
        raise ValueError("pilot requires six reused AAM clips and seven conditions")
    dataset_root = dataset_root.resolve(strict=True)
    manifest = parse_manifest((dataset_root / "manifest.json").read_bytes())
    datasets = []
    # Preserve historical splits, including synthetic fixtures with both splits.
    for split in dict.fromkeys(case.split for case in manifest.cases):
        recordings = tuple(
            case.recording_id
            for case in manifest.cases
            if case.split == split and case.recording_id in expected
        )
        if recordings:
            datasets.append(
                config.datasets[0].model_copy(
                    update={
                        "root": str(dataset_root),
                        "split": split,
                        "recording_ids": recordings,
                        "prompts": str(prompt_path),
                    }
                )
            )
    if {
        recording for dataset in datasets for recording in dataset.recording_ids
    } != expected:
        raise ValueError("pilot recording must match one existing case")
    config = config.model_copy(
        update={
            "protocol": protocol,
            "execution": execution,
            "datasets": tuple(datasets),
            "routes": (route,),
            "repeats": tuple(repeats),
            "inputs": (),
        }
    )
    return build_experiment_plan(
        config,
        outputs,
        inputs=(frozen_file(PILOT_EXAMPLE), frozen_file(selection_path)),
    )
