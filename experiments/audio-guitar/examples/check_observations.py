"""Check saved, unchanged predictions against partial user timing annotations.

Run: python3 -m examples.check_observations
This does not evaluate chord identity or unannotated boundaries.
"""

import json
from itertools import pairwise
from pathlib import Path


def main():
    predictions = json.loads(Path("artifacts/summer-smoothing-0.10.json").read_text())
    annotations = json.loads(
        Path("artifacts/summer-review-observations.json").read_text()
    )
    assert predictions["source_sha256"] == annotations["source_sha256"]
    tolerance = annotations["timing_tolerance_seconds"]
    results = {}
    for method in ("baseline", "smoothed"):
        blocks = predictions["blocks"]
        changes = [b["start"] for a, b in pairwise(blocks) if a[method] != b[method]]
        checks = []
        for item in annotations["observations"]:
            if item["type"] == "constant_chord":
                unexpected = [t for t in changes if item["start"] < t < item["end"]]
                checks.append(
                    {
                        "type": item["type"],
                        "start": item["start"],
                        "end": item["end"],
                        "pass": not unexpected,
                        "unexpected_changes": unexpected,
                    }
                )
            elif item["type"] == "chord_change":
                matched = [t for t in changes if abs(t - item["time"]) <= tolerance]
                checks.append(
                    {
                        "type": item["type"],
                        "time": item["time"],
                        "pass": bool(matched),
                        "matched_changes": matched,
                    }
                )
            else:
                raise ValueError(f"Unsupported observation type: {item['type']}")
        results[method] = {
            "passed": sum(c["pass"] for c in checks),
            "count": len(checks),
            "checks": checks,
        }
    report = {
        "prediction_artifact": "summer-smoothing-0.10.json",
        "annotation_artifact": "summer-review-observations.json",
        "source_sha256": predictions["source_sha256"],
        "penalty": predictions["penalty"],
        "timing_tolerance_seconds": tolerance,
        "method_note": "Saved predictions checked without rerunning or tuning the model. Strict interior checks for constant intervals; boundary matching uses the previously chosen tolerance.",
        "results": results,
        "limits": "Five partial temporal constraints on one short song excerpt, not a chord-accuracy benchmark. Chord names and unannotated regions remain unverified.",
    }
    Path("artifacts/summer-temporal-checks.json").write_text(
        json.dumps(report, indent=2) + "\n"
    )
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
