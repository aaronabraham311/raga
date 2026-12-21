import argparse
import hashlib
import json
import subprocess
import time
from itertools import pairwise
from pathlib import Path

from raga.baseline import BLOCK_SECONDS, estimate, load_wav
from raga.smoothing import decode


def review_fixed_smoothing(baseline_path, audio, output):
    if output.resolve() in (baseline_path.resolve(), audio.resolve()):
        raise ValueError("Output must differ from baseline and audio inputs.")
    began = time.perf_counter()
    baseline = json.loads(baseline_path.read_text())
    source_hash = hashlib.sha256(audio.read_bytes()).hexdigest()
    if source_hash != baseline["source"]["sha256"]:
        raise ValueError("Audio does not match the saved baseline source.")
    start, end = baseline["excerpt"]["start"], baseline["excerpt"]["end"]
    samples, rate = load_wav(audio, start, end - start)
    diagnostics = []
    original = estimate(samples, rate, start, diagnostics=diagnostics)
    if original != baseline["segments"]:
        raise ValueError("Saved baseline did not reproduce with current code.")
    expected = [
        round(start + i * BLOCK_SECONDS, 4)
        for i in range(round((end - start) / BLOCK_SECONDS))
    ]
    if [b["start"] for b in diagnostics] != expected:
        raise ValueError(
            "Requires complete scored half-second blocks; low energy or partial blocks unsupported."
        )
    before = [
        max(b["template_scores"], key=b["template_scores"].get) for b in diagnostics
    ]
    after = decode([b["template_scores"] for b in diagnostics], 0.10)
    blocks = [
        {
            "start": b["start"],
            "end": round(min(b["start"] + BLOCK_SECONDS, end), 4),
            "baseline": a,
            "smoothed": c,
        }
        for b, a, c in zip(diagnostics, before, after, strict=True)
    ]
    changes = {
        method: [b["start"] for a, b in pairwise(blocks) if a[method] != b[method]]
        for method in ("baseline", "smoothed")
    }
    report = {
        "hypothesis": "The unchanged day-one penalty may suppress false switches on a new passage while retaining real changes; listening review pending.",
        "penalty": 0.10,
        "boundary_tolerance_seconds": 0.25,
        "objective": "Sum of raw cosine similarities minus penalty per chord-label change; not probabilistic.",
        "source_sha256": source_hash,
        "excerpt": baseline["excerpt"],
        "baseline": baseline["baseline"],
        "analysis_config": baseline["config"],
        "baseline_artifact": str(baseline_path),
        "code_revision": subprocess.check_output(
            ["git", "rev-parse", "HEAD"], text=True
        ).strip(),
        "context": "New passage of the same song, not an independent-song test. No annotations supplied before generation; parameters unchanged.",
        "change_times": changes,
        "blocks": blocks,
        "runtime_seconds": round(time.perf_counter() - began, 3),
        "limits": "No musical review yet. Fewer switches alone do not establish accuracy; harmony, timing and playability remain unmeasured on this passage.",
    }
    output.write_text(json.dumps(report, indent=2) + "\n")
    print(
        json.dumps(
            {
                "changes": {k: len(v) for k, v in changes.items()},
                "runtime_seconds": report["runtime_seconds"],
                "saved": str(output),
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description=(
            "Apply the day-one 0.10 penalty to a new, already-saved baseline excerpt.\n"
            "\n"
            "Run: python3 -m examples.review_fixed_smoothing BASELINE_JSON AUDIO_WAV OUTPUT_JSON\n"
            "No tuning or reference labels are used. Low-energy blocks are unsupported here.\n"
        )
    )
    parser.add_argument("baseline", type=Path)
    parser.add_argument("audio", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    review_fixed_smoothing(args.baseline, args.audio, args.output)
