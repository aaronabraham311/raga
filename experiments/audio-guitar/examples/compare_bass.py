"""Run the single prespecified bass experiment: python3 -m examples.compare_bass."""

import hashlib
import json
import platform
import subprocess
import time
from itertools import pairwise
from pathlib import Path

from raga.baseline import BLOCK_SECONDS, estimate, load_wav
from raga.bass import BASS_WEIGHT, PENALTY, combine_scores
from raga.smoothing import decode


def temporal_checks(blocks, method, annotations):
    changes = [b["start"] for a, b in pairwise(blocks) if a[method] != b[method]]
    checks = []
    for item in annotations["observations"]:
        kind = item["type"]
        if kind == "multiple_chord_changes":
            continue  # Qualitative parent report; do not double-count boundaries.
        if kind == "constant_chord":
            matches = [t for t in changes if item["start"] < t < item["end"]]
            passed = not matches
        elif kind == "chord_change":
            matches = [
                t
                for t in changes
                if abs(t - item["time"]) <= annotations["timing_tolerance_seconds"]
            ]
            passed = bool(matches)
        elif kind == "rejected_boundary":
            matches = [t for t in changes if t == item["time"]]
            passed = not matches  # Only this exact displayed boundary was rejected.
        else:
            raise ValueError(f"Unsupported observation: {kind}")
        checks.append(
            {
                "type": kind,
                **{k: item[k] for k in ("time", "start", "end") if k in item},
                "pass": passed,
                "predicted_changes_in_check": matches,
            }
        )
    return {
        "passed": sum(c["pass"] for c in checks),
        "count": len(checks),
        "checks": checks,
        "all_change_times": changes,
    }


def main():
    root = Path("artifacts")
    spec = json.loads((root / "bass-experiment-spec.json").read_text())
    assert spec["bass_weight"] == BASS_WEIGHT and spec["smoothing_penalty"] == PENALTY
    audio = root / "audio/summer.wav"
    source_hash = hashlib.sha256(audio.read_bytes()).hexdigest()
    report = {
        "specification": spec,
        "source_sha256": source_hash,
        "code_revision": subprocess.check_output(
            ["git", "rev-parse", "HEAD"], text=True
        ).strip(),
        "python": platform.python_version(),
        "platform": platform.platform(),
        "implementation_sha256": {
            str(p): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in (
                Path("raga/baseline.py"),
                Path("raga/bass.py"),
                Path("raga/smoothing.py"),
                Path(__file__),
            )
        },
        "clips": {},
    }
    for start, end, stem, annotation_file in (
        (0, 30, "summer-000-030", "summer-review-observations.json"),
        (30, 60, "summer-030-060", "summer-030-060-review-observations.json"),
    ):
        began = time.perf_counter()
        baseline = json.loads((root / f"{stem}.json").read_text())
        annotations = json.loads((root / annotation_file).read_text())
        assert (
            baseline["source"]["sha256"] == annotations["source_sha256"] == source_hash
        )
        samples, rate = load_wav(audio, start, end - start)
        original, bass = [], []
        segments = estimate(
            samples, rate, start, diagnostics=original, bass_diagnostics=bass
        )
        assert segments == baseline["segments"], "Original predictions changed"
        assert len(original) == len(bass) == 60 and not any(
            b["low_energy"] for b in bass
        )
        assert all(
            a["start"] == b["start"] for a, b in zip(original, bass, strict=True)
        )
        scores = [
            combine_scores(a["template_scores"], b["bass_chroma_l2"])
            for a, b in zip(original, bass, strict=True)
        ]
        independent = [
            max(b["template_scores"], key=b["template_scores"].get) for b in original
        ]
        old = decode([b["template_scores"] for b in original], PENALTY)
        candidate = decode(scores, PENALTY)
        blocks = [
            {
                "start": a["start"],
                "end": a["start"] + BLOCK_SECONDS,
                "baseline": x,
                "original_smoothed": y,
                "smoothed": z,
                "bass_chroma_l2": b["bass_chroma_l2"],
                "combined_scores": s,
            }
            for a, b, s, x, y, z in zip(
                original, bass, scores, independent, old, candidate, strict=True
            )
        ]
        results = {
            method: temporal_checks(blocks, method, annotations)
            for method in ("baseline", "original_smoothed", "smoothed")
        }
        references = []
        for ref in annotations.get("chord_references", []):
            item = {"start": ref["start"], "end": ref["end"], "chord": ref["chord"]}
            for method in ("original_smoothed", "smoothed"):
                overlap = sum(
                    max(0, min(b["end"], ref["end"]) - max(b["start"], ref["start"]))
                    for b in blocks
                    if b[method] == ref["chord"]
                )
                item[method + "_agreement_seconds"] = overlap
            references.append(item)
        clip = {
            "source_sha256": source_hash,
            "penalty": PENALTY,
            "bass_weight": BASS_WEIGHT,
            "candidate": "bass-triad-v1",
            "excerpt": baseline["excerpt"],
            "analysis_config": baseline["config"],
            "bass_hz": spec["bass_hz"],
            "results": results,
            "provisional_accompaniment_references": references,
            "blocks": blocks,
            "runtime_seconds": round(time.perf_counter() - began, 3),
            "review_note": "Experimental bass-aware candidate, not adopted. See bass-experiment-results.json for all timing checks. Chord names remain unverified except the two provisional day-one accompaniment references.",
        }
        (root / f"{stem}-bass-0.25.json").write_text(json.dumps(clip, indent=2) + "\n")
        report["clips"][stem] = {k: v for k, v in clip.items() if k != "blocks"}
        print(
            stem,
            {k: f"{v['passed']}/{v['count']}" for k, v in results.items()},
            f"{clip['runtime_seconds']}s",
            flush=True,
        )
    report["totals"] = {
        method: {
            "passed": sum(
                c["results"][method]["passed"] for c in report["clips"].values()
            ),
            "count": sum(
                c["results"][method]["count"] for c in report["clips"].values()
            ),
        }
        for method in ("baseline", "original_smoothed", "smoothed")
    }
    report["limits"] = (
        "Two reviewed passages of one song, development data. Partial timing checks are not comprehensive accuracy. "
        "Bass peaks are not isolated instrument/fundamental estimates; inversions and percussion may mislead. "
        "No parameter sweep, paid compute, uploads, or trained model. Guitar usability not evaluated."
    )
    (root / "bass-experiment-results.json").write_text(
        json.dumps(report, indent=2) + "\n"
    )
    print("Totals:", report["totals"])


if __name__ == "__main__":
    main()
