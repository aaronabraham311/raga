import json
import re

import numpy as np
from scipy.io import wavfile

from .sakhi import ROOT, expand


def tab_rows(tex, units):
    # Read the small alphaTex subset written by sakhi_tab and radhimaa_lead.
    rows = []
    for line in tex.splitlines():
        if line.startswith("\\") and not line.startswith("\\section"):
            continue
        line = re.sub(r'^\\section "[^"]+" ', "", line).strip(" |")
        line = re.sub(
            r'\{(?:d )?txt "[^"]+"\}', lambda m: "{d}" if m[0][1] == "d" else "", line
        )
        if not line:
            continue
        row = []
        offset = 0
        for token in re.findall(
            r"(?:\([^)]+\)|\S+?)\.(?:16|8|4)(?:\{d\})?(?= |$)", line
        ):
            head, length = token.rsplit(".", 1)
            frets = ["-"] * 6
            if head != "r":
                for note in head.strip("()").split():
                    fret, string = note.split(".")
                    frets[int(string) - 1] = fret
            row.append([offset, "".join(frets)])
            offset += (24 if length.endswith("{d}") else 16) / int(length.split("{")[0])
        if offset != units:
            raise ValueError(f"Expected {units} sixteenths, found {offset} in {line}")
        rows.append(row)
    return rows


def practice_song(slug):
    chart = json.loads((ROOT / f"{slug}-chart.json").read_text())
    bars = expand(chart)
    size = sum(chart["grouping"])
    tabs = {"guitar": tab_rows((ROOT / f"{slug}.atex").read_text(), size * 2)}
    lead = ROOT / f"{slug}-lead.atex"
    if lead.exists():
        tabs["lead"] = tab_rows(lead.read_text(), 24)
    if any(len(track) != len(bars) for track in tabs.values()):
        raise ValueError(f"Score and chart lengths differ for {slug}")
    rate, audio = wavfile.read(ROOT / f"{slug}-playalong.wav", mmap=True)
    peaks = np.array([np.max(np.abs(chunk)) for chunk in np.array_split(audio, 480)])
    return dict(
        bars=bars,
        step=chart.get("eighth_seconds", 30 / chart["quarter_bpm"]),
        groups=chart["grouping"],
        sections=[section[0] for section in chart["sections"]],
        duration=len(audio) / rate,
        peaks=np.rint(100.0 * peaks / float(peaks.max())).astype(int).tolist(),
        tabs=tabs,
    )


if __name__ == "__main__":
    songs = {}
    for path in sorted(ROOT.glob("*-chart.json")):
        slug = path.name.removesuffix("-chart.json")
        if (ROOT / f"{slug}-playalong.wav").exists():
            songs[slug] = practice_song(slug)
            print(slug, len(songs[slug]["bars"]), "bars")
    data = json.dumps(songs, separators=(",", ":")).replace("<", r"\u003c")
    (ROOT / "practice-data.js").write_text(f"const practiceData = {data};\n")
