import argparse
import csv
import hashlib
import io
import os
import wave
from pathlib import Path
from uuid import uuid4
from zipfile import ZipFile

from evals.enums import DatasetSplit
from evals.manifest import (
    _dataset_file,
    _sha256,
    load_manifest,
    prepare_audio,
    validate_manifest,
)
from evals.parsers import parse_vocadito_reference
from evals.schemas import DatasetCase, DatasetManifest, ReferenceFile, SourceCrop
from runner.enums import TranscriptionTask
from runner.tracing import write_private_file

RELEASE = "vocadito v2 (Zenodo 5578807)"
ARCHIVE_MD5 = "dea40fd18f14d899643c4ba221b33a46"
PROVENANCE = (
    "https://doi.org/10.5281/zenodo.5578807; vocadito.zip MD5 "
    f"{ARCHIVE_MD5}; original PCM WAV and both human note tracks A1/A2; "
    "singer_id from vocadito_metadata.csv"
)
USAGE_RIGHTS = (
    "CC BY 4.0; Rachel Bittner, Katherine Pasalo, Juan José Bosch, "
    "Gabriel Meseguer Brocal and David Rubinstein (2021)"
)


def _load_singers(archive: ZipFile) -> dict[str, str]:
    rows = csv.DictReader(archive.read("vocadito_metadata.csv").decode().splitlines())
    singers: dict[str, str] = {}
    for row in rows:
        recording_id, singer_id = row["track_id"], row["singer_id"]
        if not recording_id.isdecimal() or not singer_id or recording_id in singers:
            raise ValueError("invalid vocadito track metadata")
        singers[recording_id] = singer_id
    if not singers:
        raise ValueError("missing vocadito track metadata")
    return singers


def ingest_vocadito(
    root: Path,
    development_singers: set[str],
    recording_id: str | None = None,
    crop: SourceCrop | None = None,
) -> DatasetManifest:
    """Ingest the official archive, using whole recordings unless a crop is supplied."""
    if recording_id is None and crop is not None:
        raise ValueError("a crop requires a recording ID")
    archive_path = _dataset_file(root, "vocadito.zip")
    with archive_path.open("rb") as file:
        if hashlib.file_digest(file, "md5").hexdigest() != ARCHIVE_MD5:
            raise ValueError("archive does not match official vocadito checksum")

    manifest_path = root / "manifest.json"
    existing = load_manifest(root) if manifest_path.exists() else None
    if existing is not None and (
        existing.dataset != "vocadito" or existing.release != RELEASE
    ):
        raise ValueError("existing manifest is for a different dataset or release")
    cases = list(existing.cases) if existing is not None else []
    created_files: list[Path] = []
    pending_manifest = root / f".manifest-{uuid4().hex}.tmp"
    try:
        with ZipFile(archive_path) as archive:
            singers = _load_singers(archive)
            if not development_singers <= set(singers.values()):
                raise ValueError("unknown vocadito development singer")
            if recording_id is not None and recording_id not in singers:
                raise ValueError("unknown vocadito recording ID")
            for case in cases:
                if singers.get(case.recording_id) != case.group_id or (
                    case.group_id in development_singers
                ) != (case.split == DatasetSplit.DEVELOPMENT):
                    raise ValueError(
                        "existing vocadito case has a different singer or split"
                    )
            selected = (
                [recording_id] if recording_id is not None else sorted(singers, key=int)
            )
            for track_id in selected:
                singer = singers[track_id]
                split = (
                    DatasetSplit.DEVELOPMENT
                    if singer in development_singers
                    else DatasetSplit.HELD_OUT
                )
                case = _ingest_track(
                    root, archive, track_id, singer, split, crop, cases, created_files
                )
                if case is not None:
                    cases.append(case)
        if existing is not None and tuple(cases) == existing.cases:
            return existing
        manifest = DatasetManifest(
            v=1,
            dataset="vocadito",
            release=RELEASE,
            manifest_version=uuid4().hex,
            provenance=PROVENANCE,
            usage_rights=USAGE_RIGHTS,
            preprocessing_version=1,
            cases=tuple(cases),
        )
        validate_manifest(root, manifest)
        write_private_file(pending_manifest, manifest.model_dump_json(indent=2) + "\n")
        pending_manifest.replace(manifest_path)
    except Exception:
        for path in reversed(created_files):
            path.unlink(missing_ok=True)
        raise
    finally:
        pending_manifest.unlink(missing_ok=True)
    return manifest


def _ingest_track(
    root: Path,
    archive: ZipFile,
    track_id: str,
    singer: str,
    split: DatasetSplit,
    crop: SourceCrop | None,
    cases: list[DatasetCase],
    created_files: list[Path],
) -> DatasetCase | None:
    source_path = f"vocadito_{track_id}.wav"
    source = archive.read(f"Audio/{source_path}")
    with wave.open(io.BytesIO(source), "rb") as wav:
        rate = wav.getframerate()
        frame_count = wav.getnframes()
        if (wav.getnchannels(), wav.getsampwidth(), rate) != (1, 2, 44100):
            raise ValueError("vocadito source must be mono 44.1 kHz 16-bit PCM")
    crop = crop or SourceCrop(start_frame=0, end_frame=frame_count)
    audio = prepare_audio(source, crop)
    source_sha256 = _sha256(source)
    references: list[ReferenceFile] = []
    raw_references: list[str] = []
    case_id = uuid4().hex
    for annotator in ("A1", "A2"):
        raw = archive.read(
            f"Annotations/Notes/vocadito_{track_id}_notes{annotator}.csv"
        )
        reference = parse_vocadito_reference(
            raw, frame_count / rate, crop.start_frame / rate, audio.duration_s
        )
        content = reference.model_dump_json(indent=2) + "\n"
        raw_references.append(content)
        references.append(
            ReferenceFile(
                id=f"{annotator}-sha256-{_sha256(raw)}",
                path=f"{case_id}.{annotator}.reference.json",
                sha256=_sha256(content.encode()),
            )
        )
    for case in cases:
        if case.recording_id != track_id:
            continue
        if case.source_sha256 != source_sha256 or tuple(
            ref.id for ref in case.references
        ) != tuple(ref.id for ref in references):
            raise ValueError(
                "existing vocadito recording has a different source or annotations"
            )
        if case.crop == crop:
            return None

    source_file = root / source_path
    if source_file.exists():
        if _dataset_file(root, source_path).read_bytes() != source:
            raise ValueError("stored vocadito WAV differs from official archive")
    else:
        with os.fdopen(
            os.open(source_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb"
        ) as file:
            created_files.append(source_file)
            file.write(source)
    for reference_file, content in zip(references, raw_references, strict=True):
        path = root / reference_file.path
        write_private_file(path, content)
        created_files.append(path)
    return DatasetCase(
        id=case_id,
        recording_id=track_id,
        group_id=singer,
        split=split,
        source_path=source_path,
        source_sha256=source_sha256,
        crop=crop,
        task=TranscriptionTask.MELODY,
        prepared_pcm_sha256=audio.pcm_sha256,
        references=tuple(references),
    )


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Ingest vocadito.zip into a private singer-grouped melody manifest."
    )
    parser.add_argument("root", type=Path)
    parser.add_argument("--development-singers", nargs="+", required=True)
    parser.add_argument("--recording-id")
    parser.add_argument("--start-frame", type=int)
    parser.add_argument("--end-frame", type=int)
    args = parser.parse_args()
    if (args.start_frame is None) != (args.end_frame is None):
        parser.error("both crop frame boundaries are required")
    crop = None
    if args.start_frame is not None:
        crop = SourceCrop(start_frame=args.start_frame, end_frame=args.end_frame)
    manifest = ingest_vocadito(
        args.root, set(args.development_singers), args.recording_id, crop
    )
    for split in DatasetSplit:
        print(
            f"{split.value}: {sum(case.split == split for case in manifest.cases)} cases"
        )


if __name__ == "__main__":
    main()
