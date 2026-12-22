import math
import re
import wave
from functools import cache
from math import gcd
from pathlib import Path

import numpy as np
from examples.picked_guitar import OPEN, RATE, Guitar
from scipy.signal import resample_poly

PITCH_CLASS = {
    "C": 0,
    "B#": 0,
    "C#": 1,
    "Db": 1,
    "D": 2,
    "D#": 3,
    "Eb": 3,
    "E": 4,
    "Fb": 4,
    "E#": 5,
    "F": 5,
    "F#": 6,
    "Gb": 6,
    "G": 7,
    "G#": 8,
    "Ab": 8,
    "A": 9,
    "A#": 10,
    "Bb": 10,
    "B": 11,
}
QUALITY = {
    "": (0, 4, 7),
    "maj": (0, 4, 7),
    "m": (0, 3, 7),
    "min": (0, 3, 7),
    "7": (0, 4, 7, 10),
    "maj7": (0, 4, 7, 11),
    "M7": (0, 4, 7, 11),
    "m7": (0, 3, 7, 10),
    "min7": (0, 3, 7, 10),
    "mMaj7": (0, 3, 7, 11),
    "dim": (0, 3, 6),
    "o": (0, 3, 6),
    "°": (0, 3, 6),
    "dim7": (0, 3, 6, 9),
    "o7": (0, 3, 6, 9),
    "°7": (0, 3, 6, 9),
    "aug": (0, 4, 8),
    "+": (0, 4, 8),
    "sus2": (0, 2, 7),
    "sus4": (0, 5, 7),
    "6": (0, 4, 7, 9),
    "m6": (0, 3, 7, 9),
    "m7b5": (0, 3, 6, 10),
    "ø": (0, 3, 6, 10),
    "5": (0, 7),
    "9": (0, 2, 4, 7, 10),
    "maj9": (0, 2, 4, 7, 11),
    "m9": (0, 2, 3, 7, 10),
    "add9": (0, 2, 4, 7),
    "madd9": (0, 2, 3, 7),
}
NOTE = r"[A-Ga-g](?:#|b)?"
SYMBOL = re.compile(rf"^({NOTE})(.*?)(?:/({NOTE}))?$")


def _root_pc(note):
    letter = note[0].upper()
    accidental = note[1:] if len(note) > 1 else ""
    key = letter + accidental
    if key not in PITCH_CLASS:
        raise ValueError(f"Unsupported chord root: {note}")
    return PITCH_CLASS[key]


def _chord(name):
    if name in ("", "N"):
        return None
    match = SYMBOL.fullmatch(name)
    if match is None:
        raise ValueError(f"Unsupported chord symbol: {name}")
    root, quality, bass = match.groups()
    if quality not in QUALITY:
        raise ValueError(f"Unsupported chord quality: {name}")
    root_pc = _root_pc(root)
    pcs = frozenset((root_pc + interval) % 12 for interval in QUALITY[quality])
    bass_pc = _root_pc(bass) if bass else root_pc
    return pcs, bass_pc


@cache
def _shape(name):
    target = _chord(name)
    if target is None:
        return None
    pcs, bass_pc = target
    choices = [
        [None] + [fret for fret in range(13) if (open_midi + fret) % 12 in pcs]
        for open_midi in OPEN
    ]
    candidates = []

    def visit(string, frets):
        if string < len(OPEN):
            for fret in choices[string]:
                frets.append(fret)
                visit(string + 1, frets)
                frets.pop()
            return
        sounding = [i for i, fret in enumerate(frets) if fret is not None]
        if len(sounding) < len(pcs):
            return
        if sounding != list(range(sounding[0], sounding[-1] + 1)):
            return
        if (OPEN[sounding[0]] + frets[sounding[0]]) % 12 != bass_pc:
            return
        if {(OPEN[i] + frets[i]) % 12 for i in sounding} != pcs:
            return
        nonzero = [frets[i] for i in sounding if frets[i] > 0]
        if len(nonzero) > 5 or (nonzero and max(nonzero) - min(nonzero) > 5):
            return
        fretted = tuple(-1 if f is None else f for f in frets)
        candidates.append(
            (
                (
                    max(nonzero, default=0) - min(nonzero, default=0),
                    max((f for f in frets if f is not None), default=0),
                    sum(f for f in frets if f is not None),
                    len(sounding),
                    fretted,
                ),
                tuple(frets),
            )
        )

    visit(0, [])
    if not candidates:
        raise ValueError(f"No standard-tuning guide voicing found for {name}")
    return min(candidates, key=lambda item: item[0])[1]


def _notes(name, shapes=None):
    frets = _shape(name) if shapes is None else shapes[name]
    return [
        (string, open_midi + fret)
        for string, (open_midi, fret) in enumerate(zip(OPEN, frets, strict=True))
        if fret is not None
    ]


def _check_events(events, duration):
    checked = []
    previous_start = -1.0
    for item in events:
        if not isinstance(item, dict) or not {"start", "end", "chord"} <= item.keys():
            raise ValueError("Each event needs start, end, and chord")
        start, end, chord = item["start"], item["end"], item["chord"]
        if (
            type(start) not in (int, float)
            or type(end) not in (int, float)
            or not math.isfinite(start)
            or not math.isfinite(end)
            or not isinstance(chord, str)
        ):
            raise ValueError("Event times must be finite numbers and chord a string")
        if start < 0 or end <= start or start < previous_start or end > duration + 1e-9:
            raise ValueError(
                "Events must be ordered and fit within the source duration"
            )
        _chord(chord)
        checked.append((float(start), float(end), chord))
        previous_start = start
    return checked


def _strum_times(events, duration, chart):
    changes = [start for start, end, chord in events if chord not in ("", "N")]
    times = set(changes)
    if chart is not None:
        step = chart.get("eighth_seconds")
        if step is None:
            bpm = chart.get("quarter_bpm")
            if not isinstance(bpm, (int, float)) or bpm <= 0:
                raise ValueError("chart needs eighth_seconds or positive quarter_bpm")
            step = 30 / bpm
        groups = chart.get("grouping")
        if groups not in ([3, 2, 2], [2, 2, 2, 2]):
            raise ValueError("chart grouping must be [3, 2, 2] or [2, 2, 2, 2]")
        first_bar = chart.get("first_bar", 0.0)
        if not isinstance(first_bar, (int, float)) or not math.isfinite(first_bar):
            raise ValueError("chart first_bar must be finite")
        if not isinstance(step, (int, float)) or not math.isfinite(step) or step <= 0:
            raise ValueError("chart eighth-note duration must be positive and finite")
        offset = 0
        while first_bar + offset * step < duration:
            beat_offset = 0
            for group in groups:
                pulse = first_bar + (offset + beat_offset) * step
                if pulse < duration and not any(
                    abs(pulse - change) <= 0.15 for change in changes
                ):
                    if any(
                        start <= pulse < end and chord not in ("", "N")
                        for start, end, chord in events
                    ):
                        times.add(pulse)
                beat_offset += group
            offset += sum(groups)
    return sorted(times)


def render(path: Path, output: Path, events: list[dict], *, chart=None) -> None:
    """Render a neutral strummed chord guide with exactly the source WAV duration.

    Only source WAV metadata is used; no original audio samples are copied.
    Output is mono PCM16 at the source sample rate.
    """
    with wave.open(str(path), "rb") as source:
        if source.getcomptype() != "NONE" or source.getframerate() <= 0:
            raise ValueError("Source must be an uncompressed PCM WAV")
        source_rate = source.getframerate()
        source_frames = source.getnframes()
    pcm = guide_pcm(source_frames, source_rate, events, chart=chart)
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(output), "wb") as target:
        target.setnchannels(1)
        target.setsampwidth(2)
        target.setframerate(source_rate)
        target.writeframes(pcm.tobytes())


def guide_pcm(
    source_frames: int, source_rate: int, events: list[dict], *, chart=None, shapes=None
) -> np.ndarray:
    """Render the same neutral strums in memory for an agent sound check."""
    duration = source_frames / source_rate
    checked = _check_events(events, duration)
    guitar = Guitar(duration)
    strums = _strum_times(checked, duration, chart)
    for start, end, chord in checked:
        if chord in ("", "N"):
            continue
        notes = _notes(chord, shapes)
        for strike in strums:
            if start <= strike < end:
                guitar.brush(strike, notes, 0.42, end, spacing=0.009)
    audio = guitar.render()
    divisor = gcd(source_rate, RATE)
    audio = resample_poly(audio, source_rate // divisor, RATE // divisor)
    if len(audio) < source_frames:
        audio = np.pad(audio, (0, source_frames - len(audio)))
    audio = audio[:source_frames]
    pcm = np.rint(np.clip(audio * 0.65, -1.0, 1.0) * 32767).astype("<i2")
    return pcm
