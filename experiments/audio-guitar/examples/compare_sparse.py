import hashlib
import json
import re
import wave
from itertools import pairwise
from pathlib import Path

import numpy as np

from .repertoire import catalog

ROOT = Path(__file__).resolve().parents[1]
ART = ROOT / "artifacts"
OUTPUT = ART / "sparse-compare"
SONGS = ("sakhi", "kizhakku", "pavazha", "radhimaa", "flower")
NOTES = "C C# D D# E F F# G G# A A# B".split()


def triad(label):
    if label in {"", "N"}:
        return None, label
    match = re.fullmatch(
        r"([A-G])([#b]?)(maj7|m7|m|7|sus2|sus4|5|dim7?|m7b5|aug|maj9|9|m9|add9|6|m6)?",
        label.split("/")[0],
    )
    if not match:
        raise ValueError(f"Unknown chord {label}")
    root, accidental, suffix = match.groups()
    pc = (NOTES.index(root) + {"#": 1, "b": -1, "": 0}[accidental]) % 12
    if suffix in ("sus2", "sus4", "5", "m7b5", "dim", "dim7", "aug"):
        return pc, suffix
    return pc, "m" if suffix in ("m7", "m", "m9", "m6") else ""


def compare(a, b):
    if not a or not b:
        return "outside"
    if "N" in (a, b):
        return "rest" if a == b else "one-rest"
    (x, u), (y, v) = triad(a), triad(b)
    if u not in ("", "m") or v not in ("", "m"):
        return "other"
    if x != y:
        return "root"
    return "match" if u == v else "quality"


def merge(events):
    result = []
    for event in events:
        if (
            result
            and result[-1]["chord"] == event["chord"]
            and result[-1]["shape"] == event["shape"]
        ):
            result[-1]["end"] = event["end"]
        else:
            result.append(event.copy())
    return result


def changes(events):
    return [
        y["start"]
        for x, y in pairwise(events)
        if x["chord"] and y["chord"] and triad(x["chord"]) != triad(y["chord"])
    ]


def summarize(sparse, astra):
    for events in (sparse, astra):
        if (
            events[0]["start"] != 0
            or events[-1]["end"] != sparse[-1]["end"]
            or any(e["end"] <= e["start"] for e in events)
            or any(a["end"] != b["start"] for a, b in pairwise(events))
        ):
            raise ValueError("Chart coverage mismatch")
    intervals = []
    i = j = 0
    while i < len(sparse) and j < len(astra):
        a, b = sparse[i], astra[j]
        start = max(a["start"], b["start"])
        end = min(a["end"], b["end"])
        intervals.append(
            dict(start=start, end=end, a=i, b=j, kind=compare(a["chord"], b["chord"]))
        )
        i += int(a["end"] == end)
        j += int(b["end"] == end)
    totals = {
        k: sum(e["end"] - e["start"] for e in intervals if e["kind"] == k)
        for k in ("match", "root", "quality", "other", "one-rest", "rest", "outside")
    }
    eligible = totals["match"] + totals["root"] + totals["quality"]
    common = [e for e in astra if e["chord"]]
    lo, hi = common[0]["start"], common[-1]["end"]
    left = [x for x in changes(sparse) if lo < x < hi]
    right = [x for x in changes(astra) if lo < x < hi]
    i = j = matched = 0
    while i < len(left) and j < len(right):
        if abs(left[i] - right[j]) <= 0.25 + 1e-9:
            matched += 1
            i += 1
            j += 1
        elif left[i] < right[j]:
            i += 1
        else:
            j += 1
    return intervals, dict(
        seconds=totals,
        eligible=eligible,
        agreement=totals["match"] / eligible if eligible else None,
        sparse_changes=len(left),
        astra_changes=len(right),
        matched_changes=matched,
        timing=2 * matched / (len(left) + len(right)) if left or right else None,
    )


def with_shapes(events, capo, model):
    relative = []
    for e in events:
        root, quality = triad(e["chord"])
        name = "N" if root is None else NOTES[(root - capo) % 12] + quality
        relative.append({"chord": name})
    result = []
    for e, label, shape in zip(
        events, relative, model.practice_shapes(relative), strict=True
    ):
        frets = (
            "xxxxxx"
            if shape is None
            else "".join("x" if f is None else str(f) for f in shape)
        )
        result.append(dict(**e, shape=label["chord"] if shape else "—", frets=frets))
    return result


def waveform(path):
    with wave.open(str(path)) as w:
        if w.getsampwidth() != 2:
            raise ValueError("Expected 16-bit PCM")
        duration = w.getnframes() / w.getframerate()
        audio = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2")
        peaks = [
            float(np.abs(block.astype(float)).max())
            for block in np.array_split(audio, 600)
        ]
    return duration, [round(100 * (x / max(peaks)) ** 0.6) for x in peaks]


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def build():
    from .astra_timeline import arrangement
    from .compare_audio import render
    from .sparse_full import offline_model, transcribe

    OUTPUT.mkdir(exist_ok=True)
    songs = {song["id"]: song for song in catalog(ROOT)["songs"]}
    report = ROOT.parents[1] / "runs/astra-experiment-review/report.json"
    saved = (
        {s["slug"]: s for s in json.loads(report.read_text())["results"]}
        if report.exists()
        else {}
    )
    results = []
    for slug in SONGS:
        song = songs[slug]
        path = ART / "audio" / f"{slug}.wav"
        chart = ART / f"{slug}-chart.json"
        audio_hash = digest(path)
        chart_hash = digest(chart)
        expected = json.loads((ART / f"{slug}-baseline.json").read_text())["source"][
            "sha256"
        ]
        if audio_hash != expected or (
            slug in saved
            and (audio_hash, chart_hash)
            != (saved[slug]["audio_sha256"], saved[slug]["chart_sha256"])
        ):
            raise ValueError(f"Recording or chart mismatch for {slug}")
        duration, peaks = waveform(path)
        sparse = with_shapes(transcribe(path), song["capo"], offline_model())
        events, sections = arrangement(slug, duration)
        astra = merge(events)
        intervals, stats = summarize(sparse, astra)
        for key, track in (("sparse", sparse), ("astra", astra)):
            render(
                path,
                OUTPUT / f"{slug}-{key}.wav",
                track,
                chart=json.loads(chart.read_text()),
            )
        results.append(
            dict(
                **song,
                duration=duration,
                peaks=peaks,
                sparse=sparse,
                astra=astra,
                sections=sections,
                intervals=intervals,
                stats=stats,
                audio_sha256=audio_hash,
                chart_sha256=chart_hash,
            )
        )
        print(slug, len(sparse), len(astra), stats, flush=True)
    (OUTPUT / "data.js").write_text(
        "window.comparisons="
        + json.dumps(results, allow_nan=False, separators=(",", ":"))
        + ";\n"
    )
    (OUTPUT / "summary.json").write_text(
        json.dumps(
            [
                {
                    k: s[k]
                    for k in (
                        "id",
                        "title",
                        "duration",
                        "stats",
                        "audio_sha256",
                        "chart_sha256",
                    )
                }
                for s in results
            ],
            indent=2,
        )
        + "\n"
    )


if __name__ == "__main__":
    build()
