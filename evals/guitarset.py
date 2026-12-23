import argparse
import io
import json
import re
import wave
from pathlib import Path

from evals.enums import DatasetSplit
from evals.manifest import (
    _dataset_file,
    _sha256,
    load_manifest,
    prepare_audio,
    validate_manifest,
)
from evals.parsers import parse_guitarset_notes, parse_guitarset_reference
from evals.schemas import DatasetCase, DatasetManifest, ReferenceFile, SourceCrop
from runner.enums import TranscriptionTask
from runner.tracing import write_private_file

RELEASE = "1.1.0 (Zenodo 3371780)"
PROVENANCE = (
    "https://doi.org/10.5281/zenodo.3371780; mono microphone WAV and matching JAMS; "
    "performed chords inferred from notes with lead-sheet roots and segmentation; "
    "https://guitarset.weebly.com/"
)
USAGE_RIGHTS = "CC BY 4.0; Xi, Bittner, Pauwels, Ye and Bello (ISMIR 2018)"
KNOWN_TIMING_ERRORS = {"04_BN3-154-E_comp", "04_Jazz1-200-B_comp"}


def ingest_guitarset(
    root: Path,
    recording_id: str,
    crop: SourceCrop,
    split: DatasetSplit,
    *,
    task: TranscriptionTask = TranscriptionTask.CHORDS,
) -> DatasetManifest:
    if task not in (TranscriptionTask.CHORDS, TranscriptionTask.NOTES):
        raise ValueError("GuitarSet supports chords and notes")
    match = re.fullmatch(
        r"\d{2}_((?:BN|Funk|Jazz|Rock|SS)[123])-\d+-[A-G][#b]?_(?:comp|solo)",
        recording_id,
    )
    if match is None:
        raise ValueError("invalid GuitarSet recording ID")
    if recording_id in KNOWN_TIMING_ERRORS:
        raise ValueError(
            "recording excluded: known GuitarSet annotation timing error (issue #5)"
        )

    manifest_path = root / "manifest.json"
    existing = load_manifest(root) if manifest_path.exists() else None
    if existing is not None and (
        existing.dataset != "GuitarSet" or existing.release != RELEASE
    ):
        raise ValueError("existing manifest is for a different dataset or release")

    source_path = f"{recording_id}_mic.wav"
    source = _dataset_file(root, source_path).read_bytes()
    jams = _dataset_file(root, f"{recording_id}.jams").read_bytes()
    with wave.open(io.BytesIO(source), "rb") as wav:
        if wav.getnchannels() != 1:
            raise ValueError("GuitarSet microphone recording must be mono")
        rate = wav.getframerate()
        source_duration = wav.getnframes() / rate
    audio = prepare_audio(source, crop)
    parser = (
        parse_guitarset_notes
        if task == TranscriptionTask.NOTES
        else parse_guitarset_reference
    )
    reference = parser(
        jams, recording_id, source_duration, crop.start_frame / rate, audio.duration_s
    )
    prefix = "notes" if task == TranscriptionTask.NOTES else "performed"
    reference_id = f"{prefix}-jams-sha256-{_sha256(jams)}"
    cases = existing.cases if existing is not None else ()
    for case in cases:
        if case.recording_id != recording_id or case.task != task:
            continue
        if case.split != split or case.references[0].id != reference_id:
            raise ValueError("existing recording has a different split or JAMS source")
        if case.crop == crop:
            assert existing is not None
            return existing

    case_id = _sha256(
        json.dumps(
            {
                "source": _sha256(source),
                "jams": _sha256(jams),
                "crop": crop.model_dump(),
                "split": split,
                "task": task,
                "release": RELEASE,
            },
            sort_keys=True,
        ).encode()
    )[:32]
    reference_path = f"{case_id}.reference.json"
    raw_reference = reference.model_dump_json(indent=2) + "\n"
    case = DatasetCase(
        id=case_id,
        recording_id=recording_id,
        # Group all takes, players, and tempo/key variants of the progression/style.
        group_id=match.group(1),
        split=split,
        source_path=source_path,
        source_sha256=_sha256(source),
        crop=crop,
        task=task,
        prepared_pcm_sha256=audio.pcm_sha256,
        references=(
            ReferenceFile(
                id=reference_id,
                path=reference_path,
                sha256=_sha256(raw_reference.encode()),
            ),
        ),
    )
    manifest = DatasetManifest(
        v=1,
        dataset="GuitarSet",
        release=RELEASE,
        manifest_version=_sha256(
            json.dumps(
                [c.model_dump(mode="json") for c in (*cases, case)], sort_keys=True
            ).encode()
        )[:32],
        provenance=PROVENANCE,
        usage_rights=USAGE_RIGHTS,
        preprocessing_version=1,
        cases=(*cases, case),
    )
    reference_file = root / reference_path
    write_private_file(reference_file, raw_reference)
    pending_manifest = root / f".manifest-{manifest.manifest_version}.tmp"
    try:
        validate_manifest(root, manifest)
        write_private_file(pending_manifest, manifest.model_dump_json(indent=2) + "\n")
        pending_manifest.replace(manifest_path)
    except Exception:
        reference_file.unlink()
        raise
    finally:
        pending_manifest.unlink(missing_ok=True)
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Ingest one GuitarSet microphone/JAMS pair into a private manifest."
    )
    parser.add_argument("root", type=Path)
    parser.add_argument("recording_id")
    parser.add_argument("--start-frame", type=int, required=True)
    parser.add_argument("--end-frame", type=int, required=True)
    parser.add_argument(
        "--task",
        type=TranscriptionTask,
        choices=(TranscriptionTask.CHORDS, TranscriptionTask.NOTES),
        default=TranscriptionTask.CHORDS,
    )
    parser.add_argument(
        "--split",
        type=DatasetSplit,
        choices=list(DatasetSplit),
        default=DatasetSplit.DEVELOPMENT,
    )
    args = parser.parse_args()
    crop = SourceCrop(start_frame=args.start_frame, end_frame=args.end_frame)
    manifest = ingest_guitarset(
        args.root, args.recording_id, crop, args.split, task=args.task
    )
    print(f"Validated {len(manifest.cases)} case(s) in {args.root / 'manifest.json'}")


if __name__ == "__main__":
    main()
