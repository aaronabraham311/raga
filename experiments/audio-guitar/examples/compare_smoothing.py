"""One prespecified local experiment on Aaron's partial Summer annotations.

Run from experiments/audio-guitar/: python3 -m examples.compare_smoothing
No exact chord reference or held-out evaluation is available.
"""

import hashlib
import json
import time
from pathlib import Path

from raga.baseline import estimate, load_wav
from raga.smoothing import decode


def main():
    penalty = 0.10  # Declared before comparison; do not tune to this example.
    tolerance = 0.25  # Chosen before running; user boundary is approximate.
    audio = Path("artifacts/audio/summer.wav")
    began = time.perf_counter()
    samples, rate = load_wav(audio, 0, 30)
    blocks = []
    original = estimate(samples, rate, diagnostics=blocks)
    baseline = json.loads(Path("artifacts/summer-000-030.json").read_text())
    assert original == baseline["segments"], "Original baseline did not reproduce"
    # This first experiment requires a scored (non-silent) block at every step.
    assert len(blocks) == 60 and all(
        b["start"] == i * 0.5 for i, b in enumerate(blocks)
    )
    scores = [block["template_scores"] for block in blocks]
    independent = [max(row, key=row.get) for row in scores]
    smoothed = decode(scores, penalty)

    def boundaries(path):
        return [
            blocks[i]["start"] for i in range(1, len(path)) if path[i] != path[i - 1]
        ]

    def check(path):
        changes = boundaries(path)
        return {
            "changes_inside_16_to_17": [t for t in changes if 16 < t < 17],
            "steady_16_to_17": not any(16 < t < 17 for t in changes),
            "change_near_17": any(abs(t - 17) <= tolerance for t in changes),
            "change_times_15_to_18": [t for t in changes if 15 <= t <= 18],
            "total_changes_0_to_30": len(changes),
        }

    report = {
        "hypothesis": "A change penalty suppresses the reported spurious 16.5s switch while preserving the reported 17s change.",
        "penalty": penalty,
        "boundary_tolerance_seconds": tolerance,
        "objective": "Sum of raw cosine similarities minus penalty per chord-label change; not probabilistic.",
        "source_sha256": hashlib.sha256(audio.read_bytes()).hexdigest(),
        "baseline": baseline["baseline"],
        "analysis_config": baseline["config"],
        "context": "Full original 0–30s, identical FFT/chroma and templates; smoothing applied globally without hardcoded boundaries.",
        "checks": {"baseline": check(independent), "penalty_0_10": check(smoothed)},
        "blocks": [
            {
                "start": b["start"],
                "end": b["start"] + 0.5,
                "baseline": before,
                "smoothed": after,
            }
            for b, before, after in zip(blocks, independent, smoothed, strict=True)
        ],
        "runtime_seconds": round(time.perf_counter() - began, 3),
        "limits": "Two approximate user-reviewed temporal constraints on one development excerpt. Chord identities, other boundaries, playability and generalization unmeasured. No parameter sweep or held-out test.",
    }
    output = Path("artifacts/summer-smoothing-0.10.json")
    output.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report["checks"], indent=2))
    for block in report["blocks"]:
        if 16 <= block["start"] < 18:
            print(block)
    print(f"Saved {output}")


if __name__ == "__main__":
    main()
