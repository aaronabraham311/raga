import argparse
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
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
from evals.parsers import parse_aam_reference
from evals.schemas import (
    ChordReference,
    DatasetCase,
    DatasetManifest,
    ReferenceFile,
    SourceCrop,
)
from runner.enums import TranscriptionTask
from runner.tracing import write_private_file

RELEASE = "Tiny AAM v1.1.0 (Zenodo 6771120)"
ARCHIVE_MD5 = "9121d5ae106747e67721bde0d55f9e00"
PROVENANCE = (
    "https://doi.org/10.5281/zenodo.6771120; tinyAAM.zip MD5 "
    + ARCHIVE_MD5
    + "; full mix MP3 decoded at native sample rate to PCM16 WAV; "
    "beatinfo chord labels and segments end marker; "
    "https://doi.org/10.1186/s13636-023-00278-7"
)
USAGE_RIGHTS = "CC BY 4.0; Fabian Ostermann and Igor Vatolkin"


def _open_archive(root: Path) -> ZipFile:
    path = _dataset_file(root, "tinyAAM.zip")
    with path.open("rb") as file:
        digest = hashlib.file_digest(file, "md5").hexdigest()
    if digest != ARCHIVE_MD5:
        raise ValueError("archive does not match official Tiny AAM v1.1.0 checksum")
    return ZipFile(path)


def _decode_mix(mp3: bytes, mpg123_library: Path | None) -> bytes:
    with tempfile.TemporaryDirectory(prefix="raga-aam-") as scratch:
        source = Path(scratch) / "mix.mp3"
        output = Path(scratch) / "mix.wav"
        source.write_bytes(mp3)
        if mpg123_library is None:
            command = [
                "ffmpeg",
                "-nostdin",
                "-v",
                "error",
                "-i",
                str(source),
                "-map",
                "0:a:0",
                "-c:a",
                "pcm_s16le",
                str(output),
            ]
        else:
            decoder = (
                Path(__file__).resolve().parents[1]
                / "experiments/audio-guitar/examples/decode_mp3.py"
            )
            command = [
                sys.executable,
                str(decoder),
                str(source),
                str(output),
                "--library",
                str(mpg123_library.resolve()),
            ]
        subprocess.run(command, check=True, capture_output=True, timeout=120)
        return output.read_bytes()


def _members(recording_id: str) -> tuple[str, str, str]:
    if (
        re.fullmatch(r"[0-9]{4}", recording_id) is None
        or not 1 <= int(recording_id) <= 3000
    ):
        raise ValueError("invalid AAM recording ID")
    return (
        f"audio-mixes-mp3/{recording_id}_mix.mp3",
        f"annotations/{recording_id}_beatinfo.arff",
        f"annotations/{recording_id}_segments.arff",
    )


def _read_track(
    archive: ZipFile,
    recording_id: str,
    mpg123_library: Path | None,
    crop: SourceCrop | None = None,
) -> tuple[bytes, SourceCrop, ChordReference, str]:
    mix_path, beat_path, segment_path = _members(recording_id)
    try:
        mix = archive.read(mix_path)
        beats = archive.read(beat_path)
        segments = archive.read(segment_path)
    except KeyError as exc:
        raise ValueError(
            f"missing Tiny AAM mix or annotation for {recording_id}"
        ) from exc
    decoded = _decode_mix(mix, mpg123_library)
    with wave.open(io.BytesIO(decoded), "rb") as wav:
        rate = wav.getframerate()
        frames = wav.getnframes()
        if wav.getsampwidth() != 2:
            raise ValueError("AAM mix must decode to 16-bit PCM")
    full_crop = SourceCrop(start_frame=0, end_frame=frames)
    source = prepare_audio(decoded, full_crop).wav
    crop = crop if crop is not None else full_crop
    audio = prepare_audio(source, crop)
    reference = parse_aam_reference(
        beats,
        segments,
        recording_id,
        frames / rate,
        crop.start_frame / rate,
        audio.duration_s,
    )
    reference_id = (
        f"mix-{_sha256(mix)}-beats-{_sha256(beats)}-segments-{_sha256(segments)}"
    )
    return source, crop, reference, reference_id


def inventory_aam(root: Path, mpg123_library: Path | None = None) -> dict:
    eligible: list[str] = []
    missing: dict[str, list[str]] = {}
    excluded: dict[str, str] = {}
    with _open_archive(root) as archive:
        names = set(archive.namelist())
        ids = sorted(
            {
                match[1]
                for name in names
                if (
                    match := re.fullmatch(
                        r"(?:audio-mixes-mp3/|annotations/)([0-9]{4})_(?:mix\.mp3|beatinfo\.arff|segments\.arff)",
                        name,
                    )
                )
            }
        )
        for recording_id in ids:
            absent = [name for name in _members(recording_id) if name not in names]
            if absent:
                missing[recording_id] = absent
                continue
            try:
                _read_track(archive, recording_id, mpg123_library)
            except (ValueError, wave.Error, EOFError) as exc:
                excluded[recording_id] = str(exc)
            else:
                eligible.append(recording_id)
    return {
        "release": RELEASE,
        "eligible": eligible,
        "missing": missing,
        "excluded": excluded,
    }


def ingest_aam(
    root: Path,
    recording_id: str,
    crop: SourceCrop,
    split: DatasetSplit,
    mpg123_library: Path | None = None,
) -> DatasetManifest:
    manifest_path = root / "manifest.json"
    existing = load_manifest(root) if manifest_path.exists() else None
    if existing is not None and (
        existing.dataset != "AAM" or existing.release != RELEASE
    ):
        raise ValueError("existing manifest is for a different dataset or release")
    with _open_archive(root) as archive:
        source, crop, reference, reference_id = _read_track(
            archive, recording_id, mpg123_library, crop
        )
    audio = prepare_audio(source, crop)
    source_sha256 = _sha256(source)
    source_path = f"{recording_id}_mix.wav"
    cases = existing.cases if existing is not None else ()
    for case in cases:
        if case.recording_id != recording_id:
            continue
        if (
            case.split != split
            or case.references[0].id != reference_id
            or case.source_sha256 != source_sha256
        ):
            raise ValueError(
                "existing AAM recording has a different split, mix or reference"
            )
        if case.crop == crop:
            assert existing is not None
            return existing

    case_id = uuid4().hex
    reference_path = f"{case_id}.reference.json"
    raw_reference = reference.model_dump_json(indent=2) + "\n"
    case = DatasetCase(
        id=case_id,
        recording_id=recording_id,
        group_id=recording_id,
        split=split,
        source_path=source_path,
        source_sha256=source_sha256,
        crop=crop,
        task=TranscriptionTask.CHORDS,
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
        dataset="AAM",
        release=RELEASE,
        manifest_version=uuid4().hex,
        provenance=PROVENANCE,
        usage_rights=USAGE_RIGHTS,
        preprocessing_version=1,
        cases=(*cases, case),
    )
    source_file = root / source_path
    if source_file.exists() and _dataset_file(root, source_path).read_bytes() != source:
        raise ValueError("stored AAM PCM differs from freshly decoded mix")
    reference_file = root / reference_path
    pending_manifest = root / f".manifest-{manifest.manifest_version}.tmp"
    created_source = False
    try:
        if not source_file.exists():
            with os.fdopen(
                os.open(source_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600),
                "wb",
            ) as file:
                created_source = True
                file.write(source)
        write_private_file(reference_file, raw_reference)
        validate_manifest(root, manifest)
        write_private_file(pending_manifest, manifest.model_dump_json(indent=2) + "\n")
        pending_manifest.replace(manifest_path)
    except Exception:
        reference_file.unlink(missing_ok=True)
        if created_source:
            source_file.unlink(missing_ok=True)
        raise
    finally:
        pending_manifest.unlink(missing_ok=True)
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Inspect or ingest Tiny AAM v1.1.0 full mixes from tinyAAM.zip."
    )
    parser.add_argument("root", type=Path)
    parser.add_argument("recording_id", nargs="?")
    parser.add_argument("--inventory", action="store_true")
    parser.add_argument("--start-frame", type=int)
    parser.add_argument("--end-frame", type=int)
    parser.add_argument(
        "--split",
        type=DatasetSplit,
        choices=list(DatasetSplit),
        default=DatasetSplit.DEVELOPMENT,
    )
    parser.add_argument(
        "--mpg123-library",
        type=Path,
        help="Use the existing libmpg123 decoder instead of ffmpeg",
    )
    args = parser.parse_args()
    if args.inventory:
        if (
            args.recording_id is not None
            or args.start_frame is not None
            or args.end_frame is not None
        ):
            parser.error("inventory does not accept a recording or crop")
        print(json.dumps(inventory_aam(args.root, args.mpg123_library), indent=2))
        return
    if args.recording_id is None or args.start_frame is None or args.end_frame is None:
        parser.error("ingestion requires recording_id, --start-frame and --end-frame")
    crop = SourceCrop(start_frame=args.start_frame, end_frame=args.end_frame)
    manifest = ingest_aam(
        args.root, args.recording_id, crop, args.split, args.mpg123_library
    )
    print(f"Validated {len(manifest.cases)} case(s) in {args.root / 'manifest.json'}")


if __name__ == "__main__":
    main()
