import argparse
import hashlib
import io
import json
import tempfile
import wave
from pathlib import Path

from runner.arrangement.audio import prepare_audio
from runner.arrangement.performance import publish_result
from runner.arrangement.studio_tools import listen_bytes
from scripts.verify_arrangement_extraction import fingerprint


def _pcm(data: bytes) -> bytes:
    with wave.open(io.BytesIO(data)) as wav:
        return wav.readframes(wav.getnframes())


def verify(root: Path) -> dict:
    """Check the real saved Astra source, listening packets and performance."""
    root = root.resolve()
    originals = fingerprint(root / "source")
    batch = root / "batch-v4"
    run_originals = fingerprint(batch)
    results = []
    with tempfile.TemporaryDirectory() as temporary:
        for song in ("song01", "song02"):
            source = (root / "source" / f"{song}.wav").read_bytes()
            attempt = batch / "attempts" / song / "astra"
            session = json.loads((attempt / "session.json").read_text())
            prepared = prepare_audio(source)
            if prepared.source_sha256 != session["source_sha256"]:
                raise ValueError(f"Original recording hash differs for {song}")
            if (
                _pcm(prepared.wav) != _pcm(source)
                or prepared.metadata.duration_seconds != session["duration"]
            ):
                raise ValueError(f"Recording samples or duration changed for {song}")
            if prepared.wav != prepare_audio(prepared.wav).wav:
                raise ValueError("Preparation is not idempotent")
            packets = 0
            generated_packets = 0
            for row in json.loads((attempt / "history.json").read_text()):
                if "packet" not in row:
                    continue
                path, start, duration = row["play"]
                if path != "song.wav":
                    generated_packets += 1
                    continue
                saved = (attempt / f"{row['turn']}.wav").read_bytes()
                actual = listen_bytes(prepared.wav, start, duration)
                if (
                    actual != saved
                    or hashlib.sha256(actual).hexdigest() != row["packet"]
                ):
                    raise ValueError(
                        f"Astra source packet changed: {song} action {row['turn']}"
                    )
                packets += 1
            part = json.loads((attempt / "part.json").read_text())
            result_dir = Path(temporary) / song
            accepted = publish_result(
                json.dumps({**part["score"], "events": part["events"]}).encode(),
                prepared.metadata.duration_seconds,
                result_dir,
            )
            rendered = (result_dir / accepted.audio_file).read_bytes()
            if rendered != (attempt / "guitar.wav").read_bytes():
                raise ValueError(f"Astra performance changed: {song}")
            results.append(
                dict(
                    song=song,
                    sample_rate=prepared.metadata.sample_rate,
                    channels=prepared.metadata.channels,
                    frames=prepared.metadata.frame_count,
                    duration_seconds=prepared.metadata.duration_seconds,
                    source_sha256=prepared.source_sha256,
                    prepared_sha256=prepared.metadata.sha256,
                    source_pcm_identical=True,
                    source_packets_byte_identical=packets,
                    generated_preview_packets_not_replayed=generated_packets,
                    guitar_wav_byte_identical=True,
                    guitar_sha256=hashlib.sha256(rendered).hexdigest(),
                )
            )
    if originals != fingerprint(root / "source") or run_originals != fingerprint(batch):
        raise ValueError("Saved experiment files changed")
    return dict(
        sources=results,
        originals_unchanged=True,
        source_files_checked=len(originals),
        run_files_checked=len(run_originals),
    )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path, help="Local runs/new-songs directory")
    args = parser.parse_args()
    print(json.dumps(verify(args.root), indent=2))


if __name__ == "__main__":
    main()
