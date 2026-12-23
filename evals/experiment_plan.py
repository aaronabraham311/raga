import hashlib
import json
import subprocess
from collections.abc import Sequence
from pathlib import Path

from pydantic import TypeAdapter

from evals.enums import ExecutionKind
from evals.manifest import _prepare_case, prepare_job, validate_manifest
from evals.parsers import parse_manifest
from evals.schemas import (
    ExperimentClip,
    ExperimentPlan,
    ExperimentTrial,
    FrozenFile,
    ModelRoute,
    PilotPromptSet,
    PilotSelection,
    TrialPrompt,
)
from evals.score import scorer_config
from runner.tracing import current_environment

PROJECT_ROOT = Path(__file__).resolve().parents[1]
PILOT_RECORDINGS = {"0004", "0005", "1005", "1006", "2006", "2007"}
PILOT_CONDITIONS = "ATLFWSM"


def sha256(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _git(*args: str) -> bytes:
    return subprocess.check_output(["git", *args], cwd=PROJECT_ROOT)


def code_identity() -> tuple[str, str]:
    # Include tracked assets and new, nonignored source files, including dirty edits.
    names = _git("ls-files", "--cached", "--others", "--exclude-standard", "-z")
    files = []
    for name in sorted(set(names.split(b"\0")) - {b""}):
        path = PROJECT_ROOT / name.decode()
        content = sha256(path.read_bytes()) if path.is_file() else "deleted"
        files.append((name.decode(), content))
    return _git("rev-parse", "HEAD").decode().strip(), sha256(
        json.dumps(files, separators=(",", ":")).encode()
    )


def frozen_file(path: Path) -> FrozenFile:
    return FrozenFile(
        path=str(path.resolve(strict=True)), sha256=sha256(path.read_bytes())
    )


def _rank(text: str) -> str:
    return sha256(f"raga-guidance-v1|{text}".encode())


def trial_ledger(plan: ExperimentPlan) -> tuple[ExperimentTrial, ...]:
    # This is also the execution order. No separately maintained job list.
    trials = []
    for repeat in plan.repeats:
        clips = sorted(
            plan.clips,
            key=lambda clip: (
                _rank(f"{plan.stage}|{repeat}|{clip.case.recording_id}"),
                clip.dataset,
            ),
        )
        for clip in clips:
            prompts = sorted(
                clip.prompts,
                key=lambda prompt: _rank(
                    f"{plan.stage}|{repeat}|{clip.case.recording_id}|{prompt.condition}"
                ),
            )
            for route in plan.routes:
                for prompt in prompts:
                    identity = (
                        plan.protocol,
                        plan.stage,
                        clip.dataset,
                        clip.case.recording_id,
                        route.model,
                        prompt.condition,
                        repeat,
                    )
                    trials.append(
                        ExperimentTrial(
                            id=sha256(
                                json.dumps(identity, separators=(",", ":")).encode()
                            ),
                            sequence=len(trials) + 1,
                            protocol=plan.protocol,
                            stage=plan.stage,
                            dataset=clip.dataset,
                            recording_id=clip.case.recording_id,
                            case_id=clip.case.id,
                            model=route.model,
                            condition=prompt.condition,
                            repeat=repeat,
                        )
                    )
    if len({trial.id for trial in trials}) != len(trials):
        raise ValueError("duplicate trial identity")
    return tuple(trials)


def validate_experiment(plan: ExperimentPlan) -> None:
    if (plan.code_revision, plan.code_sha256) != code_identity():
        raise ValueError("code revision or working files changed")
    if plan.environment != current_environment():
        raise ValueError("experiment environment changed")
    for asset in plan.inputs:
        if sha256(Path(asset.path).read_bytes()) != asset.sha256:
            raise ValueError(f"frozen input changed: {asset.path}")
    if len(set(plan.repeats)) != len(plan.repeats):
        raise ValueError("duplicate repeat")
    if len({route.model for route in plan.routes}) != len(plan.routes):
        raise ValueError("duplicate model route")
    identities = set()
    datasets = {}
    splits = {}
    for clip in plan.clips:
        root = Path(clip.root)
        raw = (root / "manifest.json").read_bytes()
        if sha256(raw) != clip.manifest_sha256:
            raise ValueError(f"manifest changed: {clip.dataset}")
        if clip.root not in datasets:
            manifest = parse_manifest(raw)
            validate_manifest(root, manifest)
            datasets[clip.root] = manifest
            for case in manifest.cases:
                audio = _prepare_case(root, case)
                for kind, identity in (
                    (f"{manifest.dataset}:recording", case.recording_id),
                    (f"{manifest.dataset}:group", case.group_id),
                    ("source audio", case.source_sha256),
                    ("source PCM", audio.source_pcm_sha256),
                    ("prepared audio", case.prepared_pcm_sha256),
                ):
                    previous = splits.setdefault((kind, identity), case.split)
                    if previous != case.split:
                        raise ValueError(f"cross-split duplicate {kind}")
        manifest = datasets[clip.root]
        if manifest.dataset != clip.dataset or clip.case not in manifest.cases:
            raise ValueError("clip differs from frozen manifest")
        identity = (clip.dataset, clip.case.recording_id)
        if identity in identities:
            raise ValueError("duplicate recording in experiment")
        identities.add(identity)
        if len({prompt.condition for prompt in clip.prompts}) != len(clip.prompts):
            raise ValueError("duplicate condition")
        job, wav = prepare_job(root, clip.case)
        if job != clip.job or sha256(wav) != clip.wav_sha256:
            raise ValueError("prepared audio or crop changed")
        if clip.scorer != scorer_config(job.task, clip.dataset):
            raise ValueError("scorer settings changed")
    trial_ledger(plan)


def create_pilot_plan(
    outputs: Path,
    dataset_root: Path,
    *,
    route: ModelRoute,
    repeats: Sequence[int] = (1,),
    protocol: str = "raga-guidance-v1",
    execution: ExecutionKind = ExecutionKind.PROVIDER,
) -> ExperimentPlan:
    prompt_path = outputs / "pilot-prompts.json"
    selection_path = outputs / "selection.jsonl"
    prompts = TypeAdapter(dict[str, PilotPromptSet]).validate_json(
        prompt_path.read_bytes()
    )
    selection = [
        PilotSelection.model_validate_json(line)
        for line in selection_path.read_bytes().splitlines()
        if line.strip()
    ]
    selected = set()
    for entry in selection:
        if entry.recording in selected or entry.recording in PILOT_RECORDINGS:
            raise ValueError("duplicate recording across selection panels or pilot")
        selected.add(entry.recording)
    if (
        len(prompts) != 6
        or {item.recording for item in prompts.values()} != PILOT_RECORDINGS
        or any(set(item.prompts) != set(PILOT_CONDITIONS) for item in prompts.values())
    ):
        raise ValueError("pilot requires six reused AAM clips and seven conditions")
    dataset_root = dataset_root.resolve(strict=True)
    raw = (dataset_root / "manifest.json").read_bytes()
    manifest = parse_manifest(raw)
    if manifest.dataset != "AAM":
        raise ValueError("pilot requires AAM")
    clips = []
    for item in prompts.values():
        cases = [case for case in manifest.cases if case.recording_id == item.recording]
        if len(cases) != 1:
            raise ValueError("pilot recording must match one existing case")
        case = cases[0]
        job, wav = prepare_job(dataset_root, case)
        if sha256(wav) != item.wav_sha256:
            raise ValueError("pilot WAV hash differs from saved prompt specification")
        clips.append(
            ExperimentClip(
                dataset=manifest.dataset,
                root=str(dataset_root),
                manifest_sha256=sha256(raw),
                case=case,
                job=job,
                wav_sha256=item.wav_sha256,
                prompts=tuple(
                    TrialPrompt(
                        condition=arm, text=item.prompts[arm], mute_audio=arm == "M"
                    )
                    for arm in PILOT_CONDITIONS
                ),
                scorer=scorer_config(case.task, manifest.dataset),
            )
        )
    revision, digest = code_identity()
    plan = ExperimentPlan(
        v=1,
        protocol=protocol,
        stage="P",
        execution=execution,
        code_revision=revision,
        code_sha256=digest,
        environment=current_environment(),
        inputs=(frozen_file(prompt_path), frozen_file(selection_path)),
        clips=tuple(clips),
        routes=(route,),
        repeats=tuple(repeats),
    )
    validate_experiment(plan)
    return plan
