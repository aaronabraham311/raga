import json
import re
from bisect import bisect_left
from functools import lru_cache
from pathlib import Path

import numpy as np
from examples.picked_guitar import RATE, Guitar, pitches
from scipy.io import wavfile

# Each shape starts on its chord root. Moving a shape preserves finger spacing.
SHAPES = {
    "": ("022100", "x02220", "xx0232"),
    "m": ("022000", "x02210", "xx0231"),
    "sus2": ("024400", "x02200", "xx0230"),
    "sus4": ("022200", "x02230", "xx0233"),
    "7": ("020100", "x02020", "xx0212"),
    "maj7": ("021100", "x02120", "xx0222"),
    "m7": ("020000", "x02010", "xx0211"),
}


@lru_cache(None)
def voicing(chord, capo):
    match = re.fullmatch(r"([A-G])([#b]?)(.*)", chord)
    note, accidental, quality = match.groups()
    quality = quality.removeprefix(":")
    quality = {"maj": "", "min": "m", "min7": "m7"}.get(quality, quality)
    root = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}[note]
    root += {"": 0, "#": 1, "b": -1}[accidental]
    options = list(zip((4, 9, 2), SHAPES[quality], strict=False))
    if not quality:
        options.extend([(0, "x32010"), (7, "320003")])
    shift, shape = min(
        (((root - capo - base) % 12, shape) for base, shape in options),
        key=lambda item: item[0],
    )
    return pitches(shape, capo + shift), [
        None if f == "x" else int(f) + shift for f in shape
    ]


def perform(chart: dict, structure: dict, plan: dict, destination: Path):
    duration = chart["duration"]
    guitar = Guitar(duration)
    capo = plan.get("capo", 0)
    parts = {i: (pat, gain) for i, pat, gain in plan.get("parts", [])}
    edits = plan.get("edits", [])
    sections = structure["sections"]
    rests = structure.get("rests", [])
    events = chart["events"]
    boundaries = {0, duration}
    for row in [*events, *sections]:
        boundaries.update([row["start"], row["end"]])
    for a, b, *_ in [*rests, *edits]:
        boundaries.update([a, b])
    bounds = sorted(t for t in boundaries if 0 <= t <= duration)
    beats = structure["beats"]
    group = structure["grouping"]
    timeline = []
    for a, b in zip(bounds, bounds[1:], strict=False):
        chord = next((c for x, y, c in reversed(edits) if x <= a < y), None)
        if chord is None:
            chord = next(
                (e["chord"] for e in events if e["start"] <= a < e["end"]), "N"
            )
        si = next((i for i, s in enumerate(sections) if s["start"] <= a < s["end"]), -1)
        pat, gain = parts.get(si, ("pick", 1.0))
        if any(x <= a < y for x, y in rests):
            chord = "N"
        row = dict(start=a, end=b, chord=chord, section=si, pattern=pat, gain=gain)
        if timeline and all(
            timeline[-1][k] == row[k] for k in ("chord", "section", "pattern", "gain")
        ):
            timeline[-1]["end"] = b
        else:
            timeline.append(row)
    attacks = []
    for row in timeline:
        a, b, chord, pat = (row[k] for k in ("start", "end", "chord", "pattern"))
        if chord == "N" or pat == "rest":
            continue
        notes, frets = voicing(chord, capo)
        row["frets"] = frets
        first = bisect_left(beats, a)
        anchors = (
            [(a, max(0, first - 1))]
            if first == len(beats) or beats[first] > a + 0.035
            else []
        )
        anchors.extend((beats[i], i) for i in range(first, bisect_left(beats, b)))
        for j, (t, i) in enumerate(anchors):
            end = anchors[j + 1][0] if j + 1 < len(anchors) else b
            span = min(end - t, group[i % len(group)] * 30 / structure["bpm"])
            down = i % len(group) == 0
            bass = notes[0 if down or j == 0 else 1]
            strokes = [(0, [bass], 0.84)]
            if pat == "pick":
                strokes += [(0.36, [notes[2]], 0.52), (0.68, [notes[-1 - i % 2]], 0.62)]
            elif pat == "full":
                strokes += [(0.18, notes[1:], 0.65), (0.73, notes[-2:][::-1], 0.43)]
            elif pat == "brush":
                strokes = [(0, notes if down else notes[1:], 0.66)]
                if i % 2:
                    strokes += [(0.72, notes[-2:][::-1], 0.36)]
            elif pat == "pulse":
                strokes += [(0.52, notes[2:4], 0.56)]
            elif pat == "sparse" and (down or j == 0):
                strokes += [(0.5, [notes[-2]], 0.48)]
            elif pat == "sparse":
                strokes = []
            for frac, strings, vel in strokes:
                when = t + frac * span
                if end - when < 0.018:
                    continue
                guitar.brush(
                    when + 0.003, strings, vel * row["gain"] * (1 if down else 0.91), b
                )
    guitar.events = [e for e in guitar.events if 0 <= e[0] < e[-1]]
    for t, string, midi, gain, stop in sorted(guitar.events):
        attacks.append(
            dict(time=t, string=6 - string, midi=midi, velocity=gain, stop=stop)
        )
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    wavfile.write(destination, RATE, np.rint(32767 * guitar.render()).astype(np.int16))
    destination.with_suffix(".json").write_text(
        json.dumps(
            dict(
                plan=plan,
                capo=capo,
                bpm=structure["bpm"],
                grouping=group,
                timeline=timeline,
                attacks=attacks,
                fret_reference="relative to capo; low E to high E",
            ),
            indent=2,
        )
    )
