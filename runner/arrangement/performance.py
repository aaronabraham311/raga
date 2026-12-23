import hashlib
import tempfile
from pathlib import Path

from runner.enums import PerformanceArtifact

from .free_render import render
from .parsers import parse_accepted_result, parse_submission
from .schemas import AcceptedPerformance
from .studio_tools import MAX_SCORE_BYTES, _workspace_file


def _reach(events, capo, duration):
    # The renderer damps the old note on each new pluck of the same string.
    changes = []
    last = {}
    for i, (t, string, fret, length, velocity) in sorted(
        enumerate(events), key=lambda pair: pair[1]
    ):
        # The schema accepts historically valid integral floats; normalize only
        # for the reach metric so its fretted span is an integer.
        string, fret = int(string), int(fret)
        if string in last and t - last[string] < 0.005 - 1e-8:
            raise ValueError(
                f"events[{i}].time_seconds: String {string} struck twice within 5 ms at {t:.4f}s"
            )
        last[string] = t
        changes.append((t, 1, i, string, fret if velocity else capo))
        changes.append((min(duration, t + length), 0, i, string, fret))
    active = {}
    widest = 0
    previous = 0
    wide_duration = 0
    for t, on, i, string, fret in sorted(changes):
        if t - previous > 1e-7:
            frets = [f for _, f in active.values() if f > capo]
            span = max(frets) - min(frets) if frets else 0
            widest = max(widest, span)
            wide_duration = wide_duration + (t - previous) if span > 4 else 0
            if wide_duration > 0.25 + 1e-8:
                raise ValueError(
                    f"Fretted span exceeds four frets for >250 ms from {t - wide_duration:.3f}s (active event indices {sorted(index for index, _ in active.values())}). Shorten ringing notes or revoice."
                )
        if on:
            active[string] = i, fret
        elif active.get(string, (None,))[0] == i:
            del active[string]
        previous = t
    return widest


def submit_bytes(
    data: bytes, duration: float, destination: Path
) -> AcceptedPerformance:
    """Validate and render an accepted performance without altering prior WAVs."""
    submission = parse_submission(data, duration)
    events = submission.events
    # Keep existing accepted/rejected musical heuristics pending explicit review.
    relative_span = _reach(events, submission.capo, duration)
    destination = Path(destination)
    destination.parent.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=destination.parent) as tmp:
        output = Path(tmp) / PerformanceArtifact.GUITAR
        metrics = render(events, duration, output)
        if metrics["invalid_notes"]:
            raise ValueError(
                f"Renderer rejected event indices {metrics['invalid_indices']}"
            )
        if metrics["rms"] < 0.0001:
            raise ValueError("Empty or silent guitar")
        with output.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        result = AcceptedPerformance.model_validate(
            dict(
                schema_version=2,
                audio_file=PerformanceArtifact.GUITAR,
                audio_sha256=digest,
                score=submission.model_dump(exclude={"events"}),
                events=sorted(events),
                diagnostics={"relative_max_fret_span": relative_span},
                metrics=metrics,
            )
        )
        output.replace(destination)
    return result


def submit(
    workspace: Path, path: str, duration: float, destination: Path
) -> AcceptedPerformance:
    """Read a confined local JSON file and render it on the trusted host."""
    with _workspace_file(workspace, path, MAX_SCORE_BYTES) as source:
        return submit_bytes(source.read(MAX_SCORE_BYTES + 1), duration, destination)


def publish_result(
    data: bytes, duration: float, directory: Path
) -> AcceptedPerformance:
    """Publish one immutable, self-contained result directory by atomic rename."""
    directory = Path(directory)
    if directory.exists():
        raise FileExistsError("Accepted result already exists")
    # Same filesystem as the final directory, no player-visible partial result.
    with tempfile.TemporaryDirectory(dir=directory.parent) as temporary:
        candidate = Path(temporary) / "candidate"
        candidate.mkdir()
        result = submit_bytes(data, duration, candidate / PerformanceArtifact.GUITAR)
        (candidate / "part.json").write_text(
            result.model_dump_json(indent=2), encoding="utf-8"
        )
        candidate.rename(directory)
    return result


def load_result(directory: Path) -> AcceptedPerformance:
    """Load only the published player-facing result, verifying the paired audio."""
    directory = Path(directory)
    result = parse_accepted_result((directory / "part.json").read_bytes())
    with (directory / result.audio_file).open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != result.audio_sha256:
            raise ValueError("Accepted performance audio checksum mismatch")
    return result
