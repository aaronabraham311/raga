import argparse
import hashlib
import io
import json
import re
import wave
from pathlib import Path
from zipfile import BadZipFile, ZipFile

from evals.budget_plan import build_budget_plans
from evals.enums import DatasetSplit, ExecutionKind, InferenceBudgetLevel, PilotSystem
from evals.experiment_plan import sha256, trial_ledger
from evals.guitarset import KNOWN_TIMING_ERRORS, ingest_guitarset
from evals.manifest import load_manifest, prepare_job
from evals.parsers import parse_manifest
from evals.persistence import save_bytes, save_private
from evals.schemas import (
    ExperimentCondition,
    ExperimentConfig,
    ExperimentDatasetConfig,
    ExperimentQueue,
    FrozenFile,
    ModelRoute,
    PilotExclusion,
    PilotOutput,
    PreparedPilot,
    SourceCrop,
)
from runner.enums import TranscriptionMode, TranscriptionTask

PILOT_EXCLUSIONS = KNOWN_TIMING_ERRORS | {"02_Funk2-119-G_comp"}
RECORDING_PATTERN = re.compile(
    r"\d{2}_((?:BN|Funk|Jazz|Rock|SS)[123])-\d+-[A-G][#b]?_comp"
)


def _fingerprint(path: Path) -> FrozenFile:
    with path.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    return FrozenFile(path=str(path.resolve(strict=True)), sha256=digest)


def _history(paths: tuple[Path, ...]) -> tuple[str, ...]:
    groups = set()
    for path in paths:
        manifest = parse_manifest(path.read_bytes())
        if manifest.dataset.lower() != "guitarset":
            continue
        groups.update(case.group_id for case in manifest.cases)
    return tuple(sorted(groups))


def _zip_members(archive: ZipFile) -> set[str]:
    names = archive.namelist()
    if len(names) != len(set(names)):
        raise ValueError("duplicate ZIP member names")
    return set(names)


def _write_recording(
    audio: ZipFile,
    annotations: ZipFile,
    recording: str,
    destination: Path,
) -> None:
    wav = audio.read(f"{recording}_mic.wav")
    jams = annotations.read(f"{recording}.jams")
    with wave.open(io.BytesIO(wav), "rb") as stream:
        rate = stream.getframerate()
    crop = SourceCrop(start_frame=2 * rate, end_frame=12 * rate)
    for task in (TranscriptionTask.CHORDS, TranscriptionTask.NOTES):
        root = destination / task.value
        save_bytes(root / f"{recording}_mic.wav", wav)
        save_bytes(root / f"{recording}.jams", jams)
        ingest_guitarset(root, recording, crop, DatasetSplit.DEVELOPMENT, task=task)


def _preview(destination: Path, recordings: tuple[str, ...]) -> tuple[PilotOutput, ...]:
    outputs = []
    plan_names = []
    plans_dir = destination / "plans"
    plans_dir.mkdir(mode=0o700)
    for task in (TranscriptionTask.CHORDS, TranscriptionTask.NOTES):
        config = ExperimentConfig(
            v=1,
            experiment_id="paper-calibration-preview-v1",
            protocol="raga-notes-v1",
            stage="development-preview",
            execution=ExecutionKind.OFFLINE_MOCK,
            datasets=(
                ExperimentDatasetConfig(
                    dataset="GuitarSet",
                    root=str(destination / task.value),
                    split=DatasetSplit.DEVELOPMENT,
                    recording_ids=recordings,
                ),
            ),
            conditions=tuple(
                ExperimentCondition(
                    condition=mode.value, mode=mode, text="Transcribe the recording."
                )
                for mode in (
                    TranscriptionMode.DIRECT_MULTITURN,
                    TranscriptionMode.AUTONOMOUS,
                )
            ),
            routes=(
                ModelRoute(
                    model="offline-preview", provider="offline", reasoning_effort="low"
                ),
            ),
        )
        config_path = plans_dir / f"{task}-config.json"
        save_private(config_path, config.model_dump_json(indent=2) + "\n")
        plans = build_budget_plans(
            config_path,
            task=task,
            levels=(InferenceBudgetLevel.LOW, InferenceBudgetLevel.HIGH),
        )
        for plan, level in zip(
            plans, (InferenceBudgetLevel.LOW, InferenceBudgetLevel.HIGH), strict=True
        ):
            name = f"{plan.experiment_id}.json"
            save_private(plans_dir / name, plan.model_dump_json(indent=2) + "\n")
            plan_names.append(name)
            for trial in trial_ledger(plan):
                outputs.append(
                    PilotOutput(
                        id=trial.id,
                        recording_id=trial.recording_id,
                        case_id=trial.case_id,
                        task=task,
                        system=PilotSystem.MODEL,
                        mode=TranscriptionMode(trial.condition),
                        budget=level,
                    )
                )
        manifest = load_manifest(destination / task.value)
        systems = (
            (PilotSystem.BTC, PilotSystem.CHORDFORMER)
            if task == TranscriptionTask.CHORDS
            else (PilotSystem.NOTE_BASELINE,)
        )
        clips_dir = destination / task.value / "clips"
        clips_dir.mkdir(mode=0o700)
        for case in manifest.cases:
            _, wav = prepare_job(destination / task.value, case)
            save_bytes(clips_dir / f"{case.id}.wav", wav)
            for system in systems:
                outputs.append(
                    PilotOutput(
                        id=sha256(f"raga-notes-v1|{case.id}|{system}|1".encode()),
                        recording_id=case.recording_id,
                        case_id=case.id,
                        task=task,
                        system=system,
                    )
                )
    save_private(
        plans_dir / "queue.json",
        ExperimentQueue(v=1, plans=tuple(plan_names)).model_dump_json(indent=2) + "\n",
    )
    if len(outputs) != 66 or len({output.id for output in outputs}) != 66:
        raise ValueError("pilot preview must have 66 distinct outputs")
    return tuple(outputs)


def prepare_pilot(
    audio_zip: Path,
    annotation_zip: Path,
    destination: Path,
    *,
    history_manifests: tuple[Path, ...] = (),
    selection_seed: str = "raga-paper-development-v1",
) -> PreparedPilot:
    historical = _history(history_manifests)
    archives = (_fingerprint(audio_zip), _fingerprint(annotation_zip))
    histories = tuple(_fingerprint(path) for path in history_manifests)
    destination = destination.resolve()
    destination.mkdir(mode=0o700, parents=True, exist_ok=False)
    for task in (TranscriptionTask.CHORDS, TranscriptionTask.NOTES):
        (destination / task.value).mkdir(mode=0o700)
    groups: dict[str, list[str]] = {}
    exclusions = []
    with ZipFile(audio_zip) as audio, ZipFile(annotation_zip) as annotations:
        audio_names = _zip_members(audio)
        annotation_names = _zip_members(annotations)
        for name in sorted(annotation_names):
            if not name.endswith(".jams"):
                continue
            recording = name.removesuffix(".jams")
            match = RECORDING_PATTERN.fullmatch(recording)
            if match is None:
                continue
            if recording in PILOT_EXCLUSIONS:
                exclusions.append(
                    PilotExclusion(
                        recording_id=recording, reason="known annotation erratum"
                    )
                )
            elif f"{recording}_mic.wav" not in audio_names:
                exclusions.append(
                    PilotExclusion(
                        recording_id=recording, reason="missing microphone audio"
                    )
                )
            else:
                groups.setdefault(match[1], []).append(recording)
        ordered = sorted(
            groups,
            key=lambda group: (
                group not in historical,
                sha256(f"{selection_seed}|{group}".encode()),
            ),
        )
        selected = []
        selected_groups = []
        for group in ordered:
            candidates = sorted(
                groups[group],
                key=lambda name: sha256(f"{selection_seed}|{name}".encode()),
            )
            for recording in candidates:
                try:
                    _write_recording(audio, annotations, recording, destination)
                except (
                    ValueError,
                    KeyError,
                    TypeError,
                    EOFError,
                    wave.Error,
                    BadZipFile,
                ) as exc:
                    raise ValueError(
                        f"candidate validation failed before preview: {recording}: {exc}"
                    ) from exc
                selected.append(recording)
                selected_groups.append(group)
                break
            if len(selected) == 6:
                break
    if len(selected) != 6:
        raise ValueError("six eligible distinct progression groups are required")
    chord_manifest = load_manifest(destination / "chords")
    note_manifest = load_manifest(destination / "notes")
    chord_hashes = {
        case.recording_id: case.prepared_pcm_sha256 for case in chord_manifest.cases
    }
    note_hashes = {
        case.recording_id: case.prepared_pcm_sha256 for case in note_manifest.cases
    }
    if chord_hashes != note_hashes or len(set(chord_hashes.values())) != 6:
        raise ValueError("pilot crops differ by task or contain duplicate PCM")
    result = PreparedPilot(
        v=1,
        selection_seed=selection_seed,
        source_archives=archives,
        history_manifests=histories,
        selected_recordings=tuple(selected),
        selected_groups=tuple(selected_groups),
        historical_groups=historical,
        reserve_candidate_groups=tuple(
            sorted(set(groups) - set(historical) - set(selected_groups))
        ),
        exclusions=tuple(exclusions),
        manifests={
            task: _fingerprint(destination / task.value / "manifest.json")
            for task in (TranscriptionTask.CHORDS, TranscriptionTask.NOTES)
        },
        outputs=_preview(destination, tuple(selected)),
    )
    save_private(
        destination / "preparation.json", result.model_dump_json(indent=2) + "\n"
    )
    return result


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description="Prepare six matched local GuitarSet crops and a 66-output offline-only preview."
    )
    parser.add_argument("audio_zip", type=Path)
    parser.add_argument("annotation_zip", type=Path)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--history-manifest", type=Path, action="append", default=[])
    parser.add_argument("--seed", default="raga-paper-development-v1")
    args = parser.parse_args(argv)
    try:
        result = prepare_pilot(
            args.audio_zip,
            args.annotation_zip,
            args.destination,
            history_manifests=tuple(args.history_manifest),
            selection_seed=args.seed,
        )
    except (ValueError, OSError, BadZipFile) as exc:
        parser.error(str(exc))
    print(
        json.dumps(
            {
                "clips": len(result.selected_recordings),
                "outputs": len(result.outputs),
                "dispatched": result.dispatched,
                "reserve_candidate_groups": len(result.reserve_candidate_groups),
            }
        )
    )


if __name__ == "__main__":
    main()
