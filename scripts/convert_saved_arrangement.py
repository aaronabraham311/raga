import argparse
import json
import tempfile
from pathlib import Path

from runner.arrangement.audio import MAX_UPLOAD_BYTES, prepare_audio
from runner.arrangement.performance import publish_result
from runner.arrangement.studio_tools import MAX_SCORE_BYTES
from studio.files import read_regular
from studio.store import data_directory


def convert(audio: Path, legacy_bundle: Path, output: Path) -> None:
    """Explicit, offline migration; require exact saved guitar-render parity."""
    output = data_directory(output)
    if output.exists():
        raise FileExistsError("Conversion destination already exists")
    prepared = prepare_audio(read_regular(audio, MAX_UPLOAD_BYTES))
    part = json.loads(read_regular(legacy_bundle / "part.json", MAX_SCORE_BYTES))
    if not isinstance(part, dict) or "schema_version" in part:
        raise ValueError(
            "Expected a legacy score/events arrangement, not a versioned bundle"
        )
    score = part.get("score")
    if not isinstance(score, dict) or "events" not in part:
        raise ValueError("Legacy arrangement must contain score and events")
    submission = json.dumps({**score, "events": part["events"]}).encode()
    saved = read_regular(legacy_bundle / "guitar.wav", MAX_UPLOAD_BYTES)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as temporary:
        candidate = Path(temporary) / "song_version"
        publish_result(submission, prepared.metadata.duration_seconds, candidate)
        if (candidate / "guitar.wav").read_bytes() != saved:
            raise ValueError("Converted guitar WAV differs from the saved render")
        candidate.rename(output)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Explicitly convert one saved legacy arrangement"
    )
    parser.add_argument("--audio", type=Path, required=True)
    parser.add_argument("--legacy-bundle", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    arguments = parser.parse_args()
    try:
        convert(arguments.audio, arguments.legacy_bundle, arguments.output)
    except (OSError, ValueError) as exc:
        parser.exit(1, f"Conversion failed: {exc}\n")
    print("Converted accepted bundle; saved guitar WAV is byte-identical")


if __name__ == "__main__":
    main()
