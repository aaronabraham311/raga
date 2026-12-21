"""Render the Justice arrangement using the same practice player as Sakhi."""

import json
from hashlib import sha256

from scipy import signal
from scipy.io import wavfile

from .picked_guitar import RATE, Guitar, pitches, rough_pass
from .sakhi import ROOT, expand, practice_page, wav16
from .sakhi_tab import build_tab


def arrange(chart, bars, duration):
    guitar = Guitar(duration)
    step = 30 / chart["quarter_bpm"]
    for i, bar in enumerate(bars):
        style = bar["style"]
        for j, change in enumerate(bar["changes"]):
            if not change["frets"]:
                continue
            notes = pitches(change["frets"], chart["capo"])
            start = change["count"] - 1
            following = bar["changes"][j + 1 :]
            end = following[0]["count"] - 1 if following else 8
            stop = bar["start"] + step * end
            t = change["time"]
            if style == "pad":
                guitar.brush(t, notes, 0.32, stop, 0.027)
                if end - start == 8:
                    guitar.brush(t + 4 * step, notes[1:3], 0.24, stop)
            elif style in ("riff", "fade"):
                gain = 0.63 if style == "riff" else 0.39 * max(0, (220.5 - t) / 11)
                guitar.brush(t, notes if start == 0 else notes[-3:], gain, stop)
                if end - start >= 4:
                    guitar.brush(t + 2 * step, notes[-2:], gain * 0.59, stop)
                    if start and style == "riff":
                        guitar.brush(stop - step, notes[-3:-1], gain * 0.52, stop)
            else:
                for k in range(start, end):
                    t = bar["start"] + k * step
                    if k == start:
                        guitar.brush(t, [notes[0]], 0.84, stop)
                        guitar.brush(t + 0.012, notes[-3:], 0.46, stop)
                    elif k in (3, 6) and style == "drive":
                        guitar.brush(t, notes[-3:], 0.39, stop)
                    elif k == 4:
                        guitar.brush(t, notes[1:3], 0.52, stop)
                    elif style == "pick" or k in (2, 7):
                        idx = (0, 1, -2, -1, 1, -3, -2, -1 if i % 2 else 1)[k]
                        guitar.brush(t, [notes[idx]], 0.4, stop)
    return guitar


def render_chart(slug, arrangement, melody=None):
    chart = json.loads((ROOT / f"{slug}-chart.json").read_text())
    baseline = json.loads((ROOT / f"{slug}-000-030.json").read_text())
    source = ROOT / f"audio/{slug}.wav"
    if sha256(source.read_bytes()).hexdigest() != baseline["source"]["sha256"]:
        raise ValueError("Recording differs from baseline")
    rate, y = wavfile.read(source)
    bars = expand(chart)
    part = arrangement(chart, bars, len(y) / rate)
    tex = build_tab(chart, bars, part.strokes, slug)
    guitar = part.render()
    rough = rough_pass(baseline["segments"])
    song = signal.resample_poly(y.astype(float) / 32768, RATE, rate, axis=0)
    for name, track in [("first-pass", rough), ("playalong", guitar)]:
        wav16(
            ROOT / f"{slug}-{name}.wav",
            0.72 * song[: len(track)] + 0.55 * track[:, None],
        )
    wav16(ROOT / f"{slug}-guitar.wav", guitar)
    lead = None
    if melody:
        lead = melody(chart, bars, len(y) / rate)
        wav16(ROOT / f"{slug}-lead.wav", lead[1])
        wav16(
            ROOT / f"{slug}-lead-playalong.wav", 0.72 * song + 0.55 * lead[1][:, None]
        )
    practice_page(chart, bars, baseline, song, guitar, rough, tex, slug, lead=lead)


if __name__ == "__main__":
    render_chart("flower", arrange)
