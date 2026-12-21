"""Fingerstyle backing for the 275-second music portion of Radhimaa."""

from .flower import render_chart
from .picked_guitar import Guitar, pitches


def arrange(chart, bars, duration):
    guitar = Guitar(duration)
    step = 30 / chart["quarter_bpm"]
    for bar in bars:
        style = bar["style"]
        changes = bar["changes"]
        for i, change in enumerate(changes):
            if not change["frets"]:
                continue
            notes = pitches(change["frets"], chart["capo"])
            start = change["count"] - 1
            end = changes[i + 1]["count"] - 1 if i + 1 < len(changes) else 8
            stop = bar["start"] + step * end
            if style == "ring" or bar is bars[-1]:
                guitar.brush(change["time"], notes, 0.38, stop, 0.023)
                continue
            for k in range(start, end):
                t = bar["start"] + k * step
                if k == start:
                    guitar.brush(t, notes[:1], 0.71, stop)
                    if style != "light":
                        guitar.brush(t + 0.012, notes[-2:], 0.42, stop)
                elif style == "pick":
                    idx = (0, 1, -2, -1, 1, -3, -1, -2)[k]
                    guitar.brush(t, [notes[idx]], 0.39, stop)
                elif k == 4:
                    guitar.brush(t, notes[1:3], 0.47, stop)
                elif k in (2, 6) or (style == "drive" and k in (3, 7)):
                    guitar.brush(
                        t, notes[-2:], 0.31 if k % 2 or style == "light" else 0.46, stop
                    )
                elif k == 7 and style == "pulse":
                    guitar.brush(t, notes[1:2], 0.32, stop)
    return guitar


if __name__ == "__main__":
    from .radhimaa_lead import melody

    render_chart("radhimaa", arrange, melody)
