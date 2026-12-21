"""Capo-two accompaniment for the music video, starting after the opening scene."""

from .flower import render_chart
from .picked_guitar import Guitar, pitches


def arrange(chart, bars, duration):
    guitar = Guitar(duration)
    step = 30 / chart["quarter_bpm"]
    for i, bar in enumerate(bars):
        for j, change in enumerate(bar["changes"]):
            if not change["frets"]:
                continue
            notes = pitches(change["frets"], chart["capo"])
            t = change["time"]
            following = bar["changes"][j + 1 :]
            end = following[0]["count"] if following else 9
            span = end - change["count"]
            stop = t + step * span
            if i == len(bars) - 3:
                guitar.brush(t, notes, 0.29, duration, 0.027)
                continue
            # Stay on quarter notes under the triplet percussion.
            style = bar["style"]
            if style == "space":
                guitar.brush(t, [notes[0], *notes[-2:]], 0.52, stop)
                if span == 8:
                    guitar.brush(t + 4 * step, notes[-3:], 0.36, stop)
            elif style == "brush":
                guitar.brush(t, notes, 0.46, stop)
                if span == 8:
                    guitar.brush(t + 3 * step, notes[-2:], 0.29, stop)
                    guitar.brush(t + 4 * step, notes[1:4], 0.39, stop)
                    guitar.brush(t + 6 * step, notes[-3:], 0.33, stop)
            else:
                guitar.brush(t, [notes[0]], 0.74, stop)
                guitar.brush(t + 2 * step, [notes[1]], 0.46, stop)
                if span == 8:
                    guitar.brush(t + 4 * step, notes[-3:], 0.38, stop)
                    guitar.brush(t + 6 * step, [notes[-2 if i % 2 else -1]], 0.38, stop)
                else:
                    guitar.brush(t + 3 * step, notes[-2:], 0.34, stop)
    # Bring the pick attacks forward in the dense middle and dance sections.
    guitar.events = [
        (t, string, pitch, gain * (1.65 if 50.9 <= t < 227 else 1.1), stop)
        for t, string, pitch, gain, stop in guitar.events
    ]
    return guitar


if __name__ == "__main__":
    render_chart("pavazha", arrange)
