import argparse
import hashlib
import io
import math
import os
import random
import subprocess
import tempfile
import wave
import zlib
from pathlib import Path
from uuid import uuid4

from evals.aam import USAGE_RIGHTS
from evals.enums import DatasetSplit
from evals.manifest import (
    _dataset_file,
    _sha256,
    _verified_bytes,
    load_manifest,
    prepare_audio,
    validate_manifest,
)
from evals.parsers import parse_aam_full_inventory, parse_aam_reference
from evals.schemas import (
    AAMFullTrack,
    DatasetCase,
    DatasetManifest,
    ReferenceFile,
    SourceCrop,
)
from runner.enums import TranscriptionTask
from runner.tracing import write_private_file

RELEASE = "AAM v1.1.0 lossless mixes (Zenodo 5794629)"
ARCHIVE_MD5 = {
    "0001-1000-audio-mixes.zip": "55feacbd10405191098f1906174c374b",
    "1001-2000-audio-mixes.zip": "35958837ad306a5cf064c775670d7efe",
    "2001-3000-audio-mixes.zip": "cf716165098919cfa1b144705204ebfc",
}


def _shard(track: AAMFullTrack) -> str:
    number = int(track.track_id)
    if not 1 <= number <= 3000:
        raise ValueError("invalid AAM recording ID")
    first = (number - 1) // 1000 * 1000 + 1
    archive = f"{first:04}-{first + 999:04}-audio-mixes.zip"
    if track.archive != archive or track.archive_md5 != ARCHIVE_MD5[archive]:
        raise ValueError(f"AAM original archive mismatch: {track.track_id}")
    return archive


def _decode_flac(path: Path, decoder: str) -> bytes:
    with tempfile.TemporaryDirectory(prefix="raga-flac-") as scratch:
        output = Path(scratch) / "mix.wav"
        if decoder == "afconvert":
            command = ["afconvert", "-f", "WAVE", "-d", "LEI24", str(path), str(output)]
        elif decoder == "ffmpeg":
            command = [
                "ffmpeg",
                "-nostdin",
                "-v",
                "error",
                "-i",
                str(path),
                "-map",
                "0:a:0",
                "-c:a",
                "pcm_s24le",
                str(output),
            ]
        else:
            raise ValueError("unsupported FLAC decoder")
        subprocess.run(command, check=True, capture_output=True, timeout=120)
        return output.read_bytes()


def _source_wav(root: Path, track: AAMFullTrack, decoder: str) -> bytes:
    expected_path = f"mixes/{track.track_id}_mix.flac"
    if track.mix_path != expected_path:
        raise ValueError(f"AAM mix path does not match recording: {track.track_id}")
    raw = _verified_bytes(root, track.mix_path, track.sha256)
    if f"{zlib.crc32(raw):08x}" != track.zip_crc32:
        raise ValueError(f"AAM ZIP member CRC mismatch: {track.track_id}")
    if (
        len(raw) < 42
        or raw[:4] != b"fLaC"
        or raw[4] & 0x7F != 0
        or raw[5:8] != b"\x00\x00\x22"
    ):
        raise ValueError("FLAC is missing a valid STREAMINFO header")
    # The FLAC STREAMINFO block includes sample rate, channels, bits per sample,
    # sample-frame count and the original interleaved PCM MD5.
    packed = int.from_bytes(raw[18:26], "big")
    metadata = (
        packed >> 44,
        ((packed >> 41) & 7) + 1,
        ((packed >> 36) & 31) + 1,
        packed & ((1 << 36) - 1),
    )
    expected = (track.sample_rate, track.channels, track.bits_per_sample, track.frames)
    if metadata != expected or track.bits_per_sample != 24:
        raise ValueError(f"AAM FLAC format does not match inventory: {track.track_id}")
    decoded = _decode_flac(_dataset_file(root, track.mix_path), decoder)
    with wave.open(io.BytesIO(decoded), "rb") as wav:
        decoded_format = (
            wav.getframerate(),
            wav.getnchannels(),
            wav.getsampwidth() * 8,
            wav.getnframes(),
        )
        if decoded_format != expected:
            raise ValueError(f"decoder changed native PCM format: {track.track_id}")
        if hashlib.md5(wav.readframes(wav.getnframes())).digest() != raw[26:42]:
            raise ValueError(
                f"decoded PCM does not match FLAC STREAMINFO MD5: {track.track_id}"
            )
    # Canonical PCM WAV removes codec/container metadata while preserving every sample.
    return prepare_audio(decoded, SourceCrop(start_frame=0, end_frame=track.frames)).wav


def _annotation(root: Path, track: AAMFullTrack, kind: str) -> bytes:
    annotation = track.annotations.get(kind)
    if (
        annotation is None
        or annotation.path != f"annotations/{track.track_id}_{kind}.arff"
    ):
        raise ValueError(
            f"AAM {kind} annotation does not match recording: {track.track_id}"
        )
    return _verified_bytes(root, annotation.path, annotation.sha256)


def _prepare_case(
    root: Path,
    output: Path,
    track: AAMFullTrack,
    split: DatasetSplit,
    *,
    duration_s: float,
    seed: int,
    decoder: str,
) -> DatasetCase:
    source = _source_wav(root, track, decoder)
    beats = _annotation(root, track, "beatinfo")
    segments = _annotation(root, track, "segments")
    rate = track.sample_rate
    source_duration = track.frames / rate
    full_reference = parse_aam_reference(
        beats, segments, track.track_id, source_duration, 0.0, source_duration
    )
    # Sample the crop uniformly within the composed portion, excluding the tail.
    frames = round(duration_s * rate)
    last_start = math.floor(full_reference.events[-1].end * rate) - frames
    if frames <= 0 or last_start < 0:
        raise ValueError(f"invalid crop length for AAM recording: {track.track_id}")
    start = random.Random(f"{seed}:{track.track_id}").randint(0, last_start)
    crop = SourceCrop(start_frame=start, end_frame=start + frames)
    audio = prepare_audio(source, crop)
    reference = parse_aam_reference(
        beats, segments, track.track_id, source_duration, start / rate, audio.duration_s
    )
    case_id = uuid4().hex
    source_path = f"sources/{track.track_id}_mix.wav"
    reference_path = f"references/{case_id}.json"
    raw_reference = reference.model_dump_json(indent=2) + "\n"
    with os.fdopen(
        os.open(output / source_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb"
    ) as file:
        file.write(source)
    write_private_file(output / reference_path, raw_reference)
    return DatasetCase(
        id=case_id,
        recording_id=track.track_id,
        group_id=track.track_id,
        split=split,
        source_path=source_path,
        source_sha256=_sha256(source),
        crop=crop,
        task=TranscriptionTask.CHORDS,
        prepared_pcm_sha256=audio.pcm_sha256,
        references=(
            ReferenceFile(
                id=f"mix-{track.sha256}-beats-{_sha256(beats)}-segments-{_sha256(segments)}",
                path=reference_path,
                sha256=_sha256(raw_reference.encode()),
            ),
        ),
    )


def ingest_full_aam(
    root: Path,
    *,
    decoder: str = "ffmpeg",
    duration_s: float = 25.0,
    seed: int = 15,
    held_out_per_shard: int = 10,
) -> DatasetManifest:
    raw_inventory = _dataset_file(root, "inventory.json").read_bytes()
    inventory = parse_aam_full_inventory(raw_inventory)
    if not math.isfinite(duration_s) or duration_s <= 0 or held_out_per_shard < 0:
        raise ValueError("invalid AAM crop duration or held-out count")
    tracks = sorted(inventory.verified, key=lambda track: track.track_id)
    provenance = (
        "https://doi.org/10.5281/zenodo.5794629; verified full mix inventory SHA-256 "
        f"{_sha256(raw_inventory)}; native PCM24 verified against FLAC STREAMINFO MD5; "
        f"seed={seed}; crop_duration_s={duration_s}; held_out_per_shard={held_out_per_shard}; "
        "https://doi.org/10.1186/s13636-023-00278-7"
    )
    target = root / "prepared"
    if target.exists():
        existing = load_manifest(target)
        if (
            existing.dataset != "AAM"
            or existing.release != RELEASE
            or existing.provenance != provenance
        ):
            raise ValueError(
                "prepared manifest uses a different release, inventory or crop/split configuration"
            )
        return existing

    groups: dict[str, list[str]] = {}
    for track in tracks:
        groups.setdefault(_shard(track), []).append(track.track_id)
    rng = random.Random(seed)
    held_out: set[str] = set()
    for ids in groups.values():
        if held_out_per_shard >= len(ids):
            raise ValueError(
                "held-out count must leave development tracks in every represented shard"
            )
        held_out.update(rng.sample(ids, held_out_per_shard))

    # Publish the entire prepared dataset in one rename. A failed conversion or
    # validation leaves no incomplete manifest visible to the runner.
    with tempfile.TemporaryDirectory(prefix=".prepared-", dir=root) as scratch:
        staging = Path(scratch)
        (staging / "sources").mkdir(mode=0o700)
        (staging / "references").mkdir(mode=0o700)
        cases = []
        for track in tracks:
            split = (
                DatasetSplit.HELD_OUT
                if track.track_id in held_out
                else DatasetSplit.DEVELOPMENT
            )
            cases.append(
                _prepare_case(
                    root,
                    staging,
                    track,
                    split,
                    duration_s=duration_s,
                    seed=seed,
                    decoder=decoder,
                )
            )
        manifest = DatasetManifest(
            v=1,
            dataset="AAM",
            release=RELEASE,
            manifest_version=uuid4().hex,
            provenance=provenance,
            usage_rights=USAGE_RIGHTS,
            preprocessing_version=1,
            cases=tuple(cases),
        )
        validate_manifest(staging, manifest)
        write_private_file(
            staging / "manifest.json", manifest.model_dump_json(indent=2) + "\n"
        )
        staging.rename(target)
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Prepare verified lossless AAM mixes as private native PCM WAV cases."
    )
    parser.add_argument("root", type=Path)
    parser.add_argument("--decoder", choices=("ffmpeg", "afconvert"), default="ffmpeg")
    parser.add_argument("--duration", type=float, default=25.0)
    parser.add_argument("--seed", type=int, default=15)
    parser.add_argument("--held-out-per-shard", type=int, default=10)
    args = parser.parse_args()
    manifest = ingest_full_aam(
        args.root,
        decoder=args.decoder,
        duration_s=args.duration,
        seed=args.seed,
        held_out_per_shard=args.held_out_per_shard,
    )
    held_out = sum(case.split == DatasetSplit.HELD_OUT for case in manifest.cases)
    print(
        f"Validated {len(manifest.cases)} cases ({len(manifest.cases) - held_out} development, {held_out} held out) in {args.root / 'prepared/manifest.json'}"
    )


if __name__ == "__main__":
    main()
