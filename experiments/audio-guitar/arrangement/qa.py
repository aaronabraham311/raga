import argparse
import json
import re
from bisect import bisect_right
from itertools import pairwise
from pathlib import Path

import numpy as np
from scipy.io import wavfile

ROOT = Path(__file__).resolve().parents[3] / "runs/arrange"
AUDIO = ROOT.parent.parent / "experiments/audio-guitar/artifacts/audio"
SLUGS = ("sakhi", "kizhakku", "pavazha", "radhimaa", "flower")
OPEN = (40, 45, 50, 55, 59, 64)
PATTERNS = {"pick", "full", "brush", "pulse", "sparse", "rest"}
INTERVALS = {
    "": {0, 4, 7},
    "m": {0, 3, 7},
    "sus2": {0, 2, 7},
    "sus4": {0, 5, 7},
    "7": {0, 4, 7, 10},
    "maj7": {0, 4, 7, 11},
    "m7": {0, 3, 7, 10},
}


def pitch_classes(chord):
    note, accidental, quality = re.fullmatch(r"([A-G])([#b]?)(.*)", chord).groups()
    root = dict(zip("CDEFGAB", (0, 2, 4, 5, 7, 9, 11), strict=True))[note]
    root += {"": 0, "#": 1, "b": -1}[accidental]
    quality = quality.removeprefix(":")
    quality = {"maj": "", "min": "m", "min7": "m7"}.get(quality, quality)
    return {(root + interval) % 12 for interval in INTERVALS[quality]}


def audio_metrics(path, expected_duration):
    sr, data = wavfile.read(path)
    if data.size == 0:
        raise ValueError("empty audio")
    if np.issubdtype(data.dtype, np.integer):
        info = np.iinfo(data.dtype)
        scale = max(abs(info.min), info.max)
        clip = np.count_nonzero((data == info.min) | (data == info.max))
    else:
        scale = 1.0
        clip = np.count_nonzero(np.abs(data) >= 1)
    peak = float(np.max(np.abs(data.astype(float))) / scale)
    duration = len(data) / sr
    errors = []
    if abs(duration - expected_duration) > max(0.025, 1 / sr):
        errors.append("duration mismatch")
    if clip:
        errors.append("clipping")
    if not np.isfinite(data).all() or peak == 0:
        errors.append("nonfinite or silent audio")
    return dict(
        duration=duration,
        source_duration=expected_duration,
        sample_rate=sr,
        peak=peak,
        clipping_samples=int(clip),
        errors=errors,
    )


def accompaniment(path, duration, rests):
    result = audio_metrics(path, duration)
    errors = result["errors"]
    doc = json.loads(path.with_suffix(".json").read_text())
    capo = doc["capo"]
    if (
        not isinstance(capo, int)
        or not 0 <= capo <= 12
        or doc["plan"].get("capo", 0) != capo
    ):
        errors.append("invalid capo")
    if not (0 < doc["bpm"] < 300 and doc["grouping"] in ([3, 2, 2], [2, 2, 2, 2])):
        errors.append("invalid meter or tempo")
    rows = doc["timeline"]
    if (
        not rows
        or abs(rows[0]["start"]) > 1e-6
        or abs(rows[-1]["end"] - duration) > 0.025
    ):
        errors.append("timeline coverage")
    starts = [row["start"] for row in rows]
    reaches, changes, short_changes = [], [], []
    previous = None
    for i, row in enumerate(rows):
        a, b = row["start"], row["end"]
        if not 0 <= a < b <= duration + 0.025 or (
            i and abs(a - rows[i - 1]["end"]) > 1e-6
        ):
            errors.append(f"timeline interval {i}")
        if row["pattern"] not in PATTERNS or row["gain"] < 0:
            errors.append(f"invalid pattern or gain {i}")
        if row["chord"] == "N" or row["pattern"] == "rest":
            continue
        frets = row["frets"]
        if len(frets) != 6 or any(
            f is not None and (not isinstance(f, int) or not 0 <= f + capo <= 24)
            for f in frets
        ):
            errors.append(f"invalid frets {i}")
            continue
        notes = {
            ((m + f + capo) % 12)
            for m, f in zip(OPEN, frets, strict=True)
            if f is not None
        }
        if notes != pitch_classes(row["chord"]):
            errors.append(f"chord pitch classes {i}: {row['chord']} {notes}")
        fingers = [f for f in frets if f is not None and f > 0]
        reaches.append(max(fingers) - min(fingers) if fingers else 0)
        if previous is not None and frets != previous["frets"]:
            old_fingers = [f for f in previous["frets"] if f is not None and f > 0]
            shift = abs(min(old_fingers, default=0) - min(fingers, default=0))
            changes.append(shift)
            if min(previous["end"] - previous["start"], b - a) < 0.3 and shift >= 3:
                short_changes.append(dict(time=a, fret_shift=shift))
        previous = row
    attacks = doc["attacks"]
    for i, attack in enumerate(attacks):
        t, stop, midi, string, velocity = (
            attack[k] for k in ("time", "stop", "midi", "string", "velocity")
        )
        if (
            not 0 <= t < stop <= duration + 0.025
            or not 1 <= string <= 6
            or not 0 < velocity
        ):
            errors.append(f"attack range {i}")
            continue
        row_index = bisect_right(starts, t) - 1
        # Strum jitter is <=3 ms and the first note scheduling offset is +3 ms.
        # Permit neighboring boundary starts within 6 ms for floating arithmetic.
        candidates = rows[max(0, row_index - 1) : row_index + 2]
        has_shape = any(
            row["start"] - 0.006 <= t < row["end"]
            and row["chord"] != "N"
            and row["pattern"] != "rest"
            and abs(stop - row["end"]) <= 0.006
            and row["frets"][6 - string] is not None
            and OPEN[6 - string] + capo + row["frets"][6 - string] == midi
            for row in candidates
        )
        if not has_shape:
            errors.append(f"attack shape {i}")
        if any(a + 0.006 <= t < b for a, b in rests):
            errors.append(f"attack in detected rest {i}")
    result.update(
        capo=capo,
        rows=len(rows),
        attacks=len(attacks),
        max_fret_reach=max(reaches, default=0),
        fret_reaches_gt4=sum(reach > 4 for reach in reaches),
        position_changes=len(changes),
        max_position_shift=max(changes, default=0),
        short_large_shifts=short_changes,
    )
    return result


def melody(path, duration):
    result = audio_metrics(path, duration)
    errors = result["errors"]
    doc = json.loads(path.with_suffix(".json").read_text())
    if abs(doc["duration"] - duration) > 0.025:
        errors.append("melody duration")
    notes = doc["notes"]
    for i, note in enumerate(notes):
        a, b, string, fret, midi = (
            note[k] for k in ("start", "end", "string", "fret", "midi")
        )
        if not 0 <= a < b <= duration + 0.025 or not 0 <= note["confidence"] <= 1:
            errors.append(f"melody timing or confidence {i}")
        if (
            not 1 <= string <= 6
            or not 0 <= fret <= 24
            or OPEN[6 - string] + fret != midi
        ):
            errors.append(f"melody pitch {i}")
    overlap = sum(
        next_note["start"] < note["end"] - 0.006 for note, next_note in pairwise(notes)
    )
    if overlap:
        errors.append("overlapping melody notes")
    result.update(
        notes=len(notes),
        overlaps=overlap,
        max_fret=max((n["fret"] for n in notes), default=0),
    )
    return result


def run(root=ROOT, audio=AUDIO):
    output = {}
    for slug in SLUGS:
        sr, source = wavfile.read(audio / f"{slug}.wav", mmap=True)
        duration = len(source) / sr
        structure = json.loads((root / "structure" / f"{slug}.json").read_text())
        checks = [
            (f"{model}/{slug}", root / "final" / model / f"{slug}.wav", accompaniment)
            for model in ("carbon", "helium", "deep")
        ]
        checks.append((f"melody/{slug}", root / "melody" / f"{slug}.wav", melody))
        for name, path, check in checks:
            try:
                output[name] = (
                    check(path, duration, structure.get("rests", []))
                    if check is accompaniment
                    else check(path, duration)
                )
            except (
                OSError,
                ValueError,
                KeyError,
                TypeError,
                AttributeError,
                IndexError,
            ) as exc:
                output[name] = {"errors": [f"{type(exc).__name__}: {exc}"]}
    return output


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=ROOT / "qa.json")
    args = parser.parse_args()
    report = run()
    args.output.write_text(json.dumps(report, indent=2))
    for name, result in report.items():
        print(f"{name}: {len(result['errors'])} errors")
    raise SystemExit(any(result["errors"] for result in report.values()))
