import argparse
import base64
import io
import json
from hashlib import sha256
from pathlib import Path

import numpy as np
from scipy import signal
from scipy.io import wavfile

from .picked_guitar import RATE, Guitar, pitches, rough_pass
from .sakhi_tab import build_tab, include_alphatab

ROOT = Path("artifacts")
CHART = ROOT / "sakhi-chart.json"


def expand(chart):
    step = chart.get("eighth_seconds", 30 / chart["quarter_bpm"])
    size = sum(chart["grouping"])
    bars = []
    for section, (_name, style, sequence) in enumerate(chart["sections"]):
        for phrase in sequence.split():
            for token in chart["phrases"][phrase].split():
                t = chart["first_bar"] + len(bars) * size * step
                changes = []
                for item in token.split("+"):
                    label, _, count = item.partition("@")
                    k = int(count or 1)
                    if (
                        (not changes and k != 1)
                        or (changes and k <= changes[-1]["count"])
                        or k > size
                    ):
                        raise ValueError(f"Invalid timing in {token}")
                    chord, frets = (
                        ("N", None) if label == "-" else chart["shapes"][label]
                    )
                    changes.append(
                        dict(
                            count=k,
                            shape=label,
                            chord=chord,
                            frets=frets,
                            time=round(t + (k - 1) * step, 5),
                        )
                    )
                bars.append(
                    dict(
                        section=section, style=style, start=round(t, 5), changes=changes
                    )
                )
    return bars


def arrange(chart, bars, duration):
    guitar = Guitar(duration)
    step = chart.get("eighth_seconds", 30 / chart["quarter_bpm"])
    for i, bar in enumerate(bars):
        style = bar["style"]
        gain = dict(
            light=0.53, pulse=0.83, sparse=0.74, soft=0.77, flow=0.93, ring=0.34
        )[style]
        for j, change in enumerate(bar["changes"]):
            if not change["frets"]:
                continue
            notes = pitches(change["frets"], chart["capo"])
            start = change["count"] - 1
            end = (
                bar["changes"][j + 1]["count"] - 1 if j + 1 < len(bar["changes"]) else 7
            )
            stop = bar["start"] + step * end
            if style == "ring" or i == len(bars) - 1:
                guitar.brush(
                    change["time"],
                    notes,
                    gain if style == "ring" else 0.34,
                    stop if style == "ring" else duration,
                    0.028,
                )
                continue
            if change["shape"] == "B7":
                guitar.brush(change["time"], notes[1:], gain * 0.6, stop, 0.014)
                continue
            for k in range(start, end):
                t = bar["start"] + k * step
                if k == start:
                    if style == "light":
                        guitar.brush(t, notes, 0.63 * gain, stop, 0.032)
                    else:
                        guitar.brush(t, [notes[0]], gain, stop)
                        guitar.brush(
                            t + 0.012,
                            notes[-3:],
                            gain * (0.50 if k == 0 else 0.64),
                            stop,
                        )
                elif style == "sparse":
                    if k == 3:
                        guitar.brush(t, notes[-3:], gain * 0.61, stop, 0.023)
                    elif k == 5:
                        guitar.brush(t, [notes[1]], gain * 0.64, stop)
                elif k in (3, 5):
                    guitar.brush(
                        t,
                        notes[-3:] if k == 3 else notes[1:3],
                        gain * (0.58 if k == 3 else 0.50),
                        stop,
                    )
                elif style != "light" and not (style == "soft" and k == 6):
                    pattern = (
                        {1: 1, 2: -2, 4: -1, 6: -2}
                        if i % 2 == 0
                        else {1: 1, 2: -3, 4: -2, 6: -1}
                    )
                    guitar.brush(t, [notes[pattern.get(k, -2)]], gain * 0.47, stop)
    return guitar


def wav16(path, data):
    wavfile.write(path, RATE, (np.clip(data, -0.999, 0.999) * 32767).astype("<i2"))


def embedded(samples):
    stream = io.BytesIO()
    wav16(stream, samples)
    return base64.b64encode(stream.getvalue()).decode("ascii")


def practice_page(
    chart, bars, baseline, song, guitar, rough, tex, slug="sakhi", lead=None
):
    template = Path(__file__).with_name("sakhi.html").read_text()
    from html import escape

    for key, value in dict(
        title=chart["title"],
        artist=chart.get("artist", chart.get("film")),
        capo=chart["capo"],
        key=chart.get("key", "F minor"),
        meter=chart.get("meter", "7 8").replace(" ", "⁄"),
        tempo=chart["quarter_bpm"],
        columns=len(chart["shapes"]),
        guide=chart.get(
            "guide",
            "Count 1 2 3 · 4 5 · 6 7. Pick the bass on 1 and brush lighter on 4 and 6. Each box is one bar. A raised number gives the count for the second chord. A dash means rest.",
        ),
    ).items():
        template = template.replace("__" + key.upper() + "__", escape(str(value)))
    if not chart["capo"]:
        template = template.replace("Capo 0", "No capo")
    template = include_alphatab(template)
    data = dict(
        tex=tex,
        chart=chart,
        bars=bars,
        first=baseline["segments"],
        duration=len(guitar) / RATE,
    )
    # Keep individual stems on the same sample grid for switching mid-phrase.
    mono = song.mean(axis=1)
    tracks = [embedded(np.column_stack((mono[: len(x)], x))) for x in (guitar, rough)]
    if lead:
        data["leadTex"] = lead[0]
        tracks.append(embedded(np.column_stack((mono, lead[1]))))
    page = template.replace("__DATA__", json.dumps(data).replace("<", r"\u003c"))
    (ROOT / f"{slug}-review.html").write_text(
        page.replace("__TRACKS__", json.dumps(tracks))
    )


def main():
    parser = argparse.ArgumentParser(
        description=(
            "Generate the Santhatha Sakhiye practice tracks and local play-along."
        )
    )
    parser.add_argument("mp3", type=Path)
    args = parser.parse_args()
    chart = json.loads(CHART.read_text())
    if sha256(args.mp3.read_bytes()).hexdigest() != chart["mp3_sha256"]:
        parser.error("Expected the original MP3 listed in sakhi-chart.json")
    src = ROOT / "audio/sakhi.wav"
    baseline = json.loads((ROOT / "sakhi-000-030.json").read_text())
    if sha256(src.read_bytes()).hexdigest() != baseline["source"]["sha256"]:
        parser.error("Source WAV differs from baseline")
    rate, y = wavfile.read(src)
    duration = len(y) / rate
    bars = expand(chart)
    part = arrange(chart, bars, duration)
    tex = build_tab(chart, bars, part.strokes)
    guitar = part.render()
    rough = rough_pass(baseline["segments"])
    song = signal.resample_poly(y.astype(float) / 32768, RATE, rate, axis=0)
    wav16(
        ROOT / "sakhi-first-pass.wav", song[: len(rough)] * 0.72 + 0.55 * rough[:, None]
    )
    wav16(ROOT / "sakhi-guitar.wav", guitar)
    wav16(
        ROOT / "sakhi-playalong.wav",
        0.72 * song[: len(guitar)] + 0.55 * guitar[:, None],
    )
    practice_page(chart, bars, baseline, song, guitar, rough, tex)
    print(f"{len(bars)} bars, {duration:.3f}s, {len(guitar)} samples")
    for i, b in enumerate(bars):
        if not i or bars[i - 1]["section"] != b["section"]:
            print(i, b["start"], chart["sections"][b["section"]][0])


if __name__ == "__main__":
    main()
