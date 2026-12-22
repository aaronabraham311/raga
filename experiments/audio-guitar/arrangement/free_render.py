import math
from pathlib import Path

import numpy as np
from examples.picked_guitar import OPEN, RATE, Guitar
from scipy.io import wavfile


def render(events, duration, destination):
    """Render individual plucks and return requested-note playability diagnostics.

    A note ends at its requested stop or the next pluck of the same string.
    Oversized fret spans are measured on sounding fretted strings, excluding opens.
    """
    if type(duration) not in (int, float) or not 1 / RATE <= duration <= 900:
        raise ValueError("Duration must be at least one sample and at most 900 seconds")
    if not isinstance(events, (list, tuple)) or len(events) > 30000:
        raise ValueError("Provide an array of at most 30,000 notes")
    notes = []
    invalid = []
    for index, event in enumerate(events):
        if (
            not isinstance(event, (list, tuple))
            or len(event) != 5
            or any(type(value) not in (int, float) for value in event)
            or any(abs(value) > 1e9 or not math.isfinite(value) for value in event)
        ):
            invalid.append(index)
            continue
        time, string, fret, length, velocity = event
        if not (
            0 <= time < duration
            and string == int(string)
            and 1 <= string <= 6
            and fret == int(fret)
            and 0 <= fret <= 24
            and 0.005 <= length <= 30
            and 0 <= velocity <= 1
        ):
            invalid.append(index)
            continue
        notes.append(
            (time, int(string), int(fret), min(time + length, duration), velocity)
        )
    guitar = Guitar(duration)
    overlaps = 0
    wide_spans = 0
    max_span = 0
    max_polyphony = 0
    active = {}
    examples = []
    for time, string, fret, stop, velocity in sorted(notes):
        active = {s: note for s, note in active.items() if note[0] > time + 1e-7}
        if string in active:
            overlaps += 1
        active[string] = (stop, fret)
        frets = [f for _, f in active.values() if f]
        span = max(frets) - min(frets) if frets else 0
        max_span = max(max_span, span)
        max_polyphony = max(max_polyphony, len(active))
        if span > 4:
            wide_spans += 1
            if len(examples) < 20:
                examples.append({"time": time, "frets": sorted(frets), "span": span})
        guitar.events.append(
            (time, 6 - string, OPEN[6 - string] + fret, velocity, stop)
        )
    audio = guitar.render()
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    wavfile.write(destination, RATE, np.rint(32767 * audio).astype(np.int16))
    return {
        "duration": duration,
        "requested_notes": len(events),
        "valid_notes": len(notes),
        "invalid_notes": len(invalid),
        "invalid_indices": invalid[:20],
        "same_string_overlaps": overlaps,
        "wide_span_attacks": wide_spans,
        "max_fret_span": max_span,
        "wide_span_examples": examples,
        "max_polyphony": max_polyphony,
        "peak": float(np.max(np.abs(audio))),
        "rms": float(np.sqrt(np.mean(audio**2))),
    }
