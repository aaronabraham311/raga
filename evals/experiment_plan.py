import hashlib
import json
import subprocess
from pathlib import Path

from evals.enums import ExecutionKind
from evals.manifest import _prepare_case, prepare_job, validate_manifest
from evals.parsers import (
    parse_experiment_config,
    parse_manifest,
    parse_recording_prompts,
)
from evals.schemas import (
    ExperimentClip,
    ExperimentConfig,
    ExperimentPlan,
    ExperimentTrial,
    FrozenFile,
    RecordingPrompts,
    TrialPrompt,
)
from evals.score import scorer_config
from runner.enums import TranscriptionMode
from runner.routing import validate_route
from runner.tracing import current_environment

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def sha256(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _git(*args: str) -> bytes:
    return subprocess.check_output(["git", *args], cwd=PROJECT_ROOT)


def code_identity() -> tuple[str, str]:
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


def _rank(seed: str, text: str) -> str:
    return sha256(f"{seed}|{text}".encode())


def trial_ledger(plan: ExperimentPlan) -> tuple[ExperimentTrial, ...]:
    trials = []
    for repeat in plan.repeats:
        clips = sorted(
            plan.clips,
            key=lambda clip: (
                _rank(
                    plan.order_seed, f"{plan.stage}|{repeat}|{clip.case.recording_id}"
                ),
                clip.dataset,
            ),
        )
        for clip in clips:
            prompts = sorted(
                clip.prompts,
                key=lambda prompt: _rank(
                    plan.order_seed,
                    f"{plan.stage}|{repeat}|{clip.case.recording_id}|{prompt.condition}",
                ),
            )
            for route in plan.routes:
                for prompt in prompts:
                    identity = (
                        plan.experiment_id,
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
                            experiment_id=plan.experiment_id,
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
    if plan.execution == ExecutionKind.PROVIDER:
        for route in plan.routes:
            for clip in plan.clips:
                for prompt in clip.prompts:
                    if (
                        prompt.mute_audio
                        and not prompt.include_audio
                        and prompt.mode == TranscriptionMode.DIRECT
                    ):
                        raise ValueError("muting requires an audio input")
                    if prompt.mode == TranscriptionMode.DIRECT_MULTITURN and (
                        not prompt.include_audio or prompt.mute_audio
                    ):
                        raise ValueError(
                            "multi-turn direct control requires original native audio"
                        )
                    validate_route(
                        route.model,
                        route.provider,
                        route.capabilities,
                        native_audio=prompt.include_audio
                        or prompt.mode == TranscriptionMode.PYTHON_LISTEN,
                        tools=prompt.mode
                        not in (
                            TranscriptionMode.DIRECT,
                            TranscriptionMode.DIRECT_MULTITURN,
                        ),
                        reasoning_effort=route.reasoning_effort,
                        max_output_tokens=route.max_output_tokens,
                        permit_audio_transfer=route.permit_audio_transfer,
                        permit_sandbox_transfer=route.permit_sandbox_transfer,
                    )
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


def _prompts_by_recording(raw: bytes) -> dict[str, RecordingPrompts]:
    entries = parse_recording_prompts(raw)
    result = {}
    for entry in entries.values():
        if entry.recording in result:
            raise ValueError("duplicate recording in prompt file")
        result[entry.recording] = entry
    return result


def _add_asset(assets: dict[str, FrozenFile], asset: FrozenFile) -> None:
    if assets.setdefault(asset.path, asset) != asset:
        raise ValueError(f"frozen input changed while planning: {asset.path}")


def build_experiment_plan(
    config: ExperimentConfig,
    base_dir: Path,
    *,
    inputs: tuple[FrozenFile, ...] = (),
) -> ExperimentPlan:
    if len({item.condition for item in config.conditions}) != len(config.conditions):
        raise ValueError("duplicate condition in configuration")
    assets: dict[str, FrozenFile] = {}
    for asset in inputs:
        _add_asset(assets, asset)
    for name in config.inputs:
        asset = frozen_file(base_dir / name)
        _add_asset(assets, asset)
    clips = []
    for dataset in config.datasets:
        if len(set(dataset.recording_ids)) != len(dataset.recording_ids):
            raise ValueError("duplicate recording in dataset selection")
        root = (base_dir / dataset.root).resolve(strict=True)
        raw = (root / "manifest.json").read_bytes()
        manifest = parse_manifest(raw)
        if manifest.dataset != dataset.dataset:
            raise ValueError("configured dataset name differs from manifest")
        recordings = None
        if dataset.prompts is not None:
            path = (base_dir / dataset.prompts).resolve(strict=True)
            prompt_bytes = path.read_bytes()
            recordings = _prompts_by_recording(prompt_bytes)
            asset = FrozenFile(path=str(path), sha256=sha256(prompt_bytes))
            _add_asset(assets, asset)
        for recording_id in dataset.recording_ids:
            cases = [
                case for case in manifest.cases if case.recording_id == recording_id
            ]
            if len(cases) != 1 or cases[0].split != dataset.split:
                raise ValueError(
                    f"recording must match one case in configured split: {recording_id}"
                )
            case = cases[0]
            job, wav = prepare_job(root, case)
            entry = None
            if recordings is not None:
                entry = recordings.get(recording_id)
                if entry is None:
                    raise ValueError(
                        f"missing recording in prompt file: {recording_id}"
                    )
                if sha256(wav) != entry.wav_sha256:
                    raise ValueError(
                        "prepared WAV hash differs from saved prompt specification"
                    )
            prompts = []
            for condition in config.conditions:
                text = (
                    entry.prompts.get(
                        condition.prompt_condition or condition.condition,
                        condition.text,
                    )
                    if entry
                    else condition.text
                )
                if text is None:
                    raise ValueError(
                        f"missing prompt for {recording_id}/{condition.condition}"
                    )
                prompts.append(
                    TrialPrompt(
                        condition=condition.condition,
                        text=text,
                        mute_audio=condition.mute_audio,
                        include_audio=condition.include_audio,
                        mode=condition.mode,
                    )
                )
            clips.append(
                ExperimentClip(
                    dataset=manifest.dataset,
                    root=str(root),
                    manifest_sha256=sha256(raw),
                    case=case,
                    job=job,
                    wav_sha256=sha256(wav),
                    prompts=tuple(prompts),
                    scorer=scorer_config(case.task, manifest.dataset),
                )
            )
    revision, digest = code_identity()
    plan = ExperimentPlan(
        v=1,
        experiment_id=config.experiment_id,
        protocol=config.protocol,
        stage=config.stage,
        order_seed=config.order_seed or config.protocol,
        execution=config.execution,
        code_revision=revision,
        code_sha256=digest,
        environment=current_environment(),
        inputs=tuple(assets.values()),
        clips=tuple(clips),
        routes=config.routes,
        repeats=config.repeats,
    )
    validate_experiment(plan)
    return plan


def create_experiment_plan(config_path: Path) -> ExperimentPlan:
    config_path = config_path.resolve(strict=True)
    raw = config_path.read_bytes()
    config = parse_experiment_config(raw)
    return build_experiment_plan(
        config,
        config_path.parent,
        inputs=(FrozenFile(path=str(config_path), sha256=sha256(raw)),),
    )
