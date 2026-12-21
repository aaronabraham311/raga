import hashlib
import io
import wave
from dataclasses import dataclass
from pathlib import Path

from evals.enums import DatasetSplit
from evals.parsers import parse_manifest, parse_reference
from evals.schemas import (
    DatasetCase,
    DatasetManifest,
    Reference,
    ReferenceFile,
    SourceCrop,
)
from runner.schemas import TranscriptionJob


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _dataset_file(root: Path, path: str) -> Path:
    relative = Path(path)
    if relative.is_absolute() or ".." in relative.parts:
        raise ValueError(f"dataset path must be relative to root: {path}")
    resolved = (root / relative).resolve(strict=True)
    if not resolved.is_relative_to(root.resolve()) or not resolved.is_file():
        raise ValueError(f"dataset path is not a file within root: {path}")
    return resolved


def _verified_bytes(root: Path, path: str, expected_sha256: str) -> bytes:
    data = _dataset_file(root, path).read_bytes()
    if _sha256(data) != expected_sha256:
        raise ValueError(f"SHA-256 mismatch: {path}")
    return data


@dataclass(frozen=True)
class PreparedAudio:
    wav: bytes
    duration_s: float
    pcm_sha256: str
    source_pcm_sha256: str


def prepare_audio(source: bytes, crop: SourceCrop) -> PreparedAudio:
    """Preprocessing v1 preserves native PCM format and strips all WAV metadata."""
    try:
        with wave.open(io.BytesIO(source), "rb") as audio:
            if audio.getformat() not in (
                wave.WAVE_FORMAT_PCM,
                wave.WAVE_FORMAT_EXTENSIBLE,
            ):
                raise ValueError("source must use integer PCM WAV")
            channels = audio.getnchannels()
            sample_width = audio.getsampwidth()
            sample_rate = audio.getframerate()
            if sample_rate <= 0 or sample_width not in (1, 2, 3, 4):
                raise ValueError("source WAV has an invalid PCM format")
            frame_count = audio.getnframes()
            frames = audio.readframes(frame_count)
    except (wave.Error, EOFError) as exc:
        raise ValueError("source must be a readable PCM WAV") from exc

    frame_size = channels * sample_width
    if len(frames) != frame_count * frame_size:
        raise ValueError("source WAV contains truncated PCM")
    if crop.end_frame > frame_count:
        raise ValueError("crop exceeds source frame count")
    pcm = frames[crop.start_frame * frame_size : crop.end_frame * frame_size]

    output = io.BytesIO()
    with wave.open(output, "wb") as clip:
        clip.setnchannels(channels)
        clip.setsampwidth(sample_width)
        clip.setframerate(sample_rate)
        clip.writeframes(pcm)
    return PreparedAudio(
        wav=output.getvalue(),
        duration_s=(len(pcm) // frame_size) / sample_rate,
        pcm_sha256=_sha256(pcm),
        source_pcm_sha256=_sha256(frames),
    )


def _prepare_case(root: Path, case: DatasetCase) -> PreparedAudio:
    source = _verified_bytes(root, case.source_path, case.source_sha256)
    audio = prepare_audio(source, case.crop)
    if audio.pcm_sha256 != case.prepared_pcm_sha256:
        raise ValueError(f"prepared PCM SHA-256 mismatch: {case.id}")
    return audio


def _job(case: DatasetCase, audio: PreparedAudio) -> TranscriptionJob:
    return TranscriptionJob(
        v=1, id=case.id, task=case.task, duration_s=audio.duration_s
    )


def prepare_job(root: Path, case: DatasetCase) -> tuple[TranscriptionJob, bytes]:
    """Use a validated manifest case; return exactly the runner's two inputs."""
    audio = _prepare_case(root, case)
    return _job(case, audio), audio.wav


def read_reference(
    root: Path, reference: ReferenceFile, job: TranscriptionJob
) -> Reference:
    """Read one verified, clip-relative reference on the trusted evaluator side."""
    data = _verified_bytes(root, reference.path, reference.sha256)
    return parse_reference(job, data)


def validate_manifest(root: Path, manifest: DatasetManifest) -> None:
    case_ids: set[str] = set()
    splits: dict[tuple[str, str], DatasetSplit] = {}
    for case in manifest.cases:
        if case.id in case_ids:
            raise ValueError(f"duplicate case ID: {case.id}")
        case_ids.add(case.id)

        audio = _prepare_case(root, case)
        for kind, identity in (
            ("group", case.group_id),
            ("recording", case.recording_id),
            ("source SHA-256", case.source_sha256),
            ("source PCM", audio.source_pcm_sha256),
            ("prepared PCM", audio.pcm_sha256),
        ):
            previous = splits.setdefault((kind, identity), case.split)
            if previous != case.split:
                raise ValueError(f"cross-split {kind} leakage: {case.id}")

        job = _job(case, audio)
        reference_ids = set()
        for reference in case.references:
            if reference.id in reference_ids:
                raise ValueError(f"duplicate reference ID: {case.id}")
            reference_ids.add(reference.id)
            read_reference(root, reference, job)


def load_manifest(root: Path, path: str = "manifest.json") -> DatasetManifest:
    manifest = parse_manifest(_dataset_file(root, path).read_bytes())
    validate_manifest(root, manifest)
    return manifest
