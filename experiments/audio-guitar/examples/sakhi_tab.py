"""Quantize the performed string attacks into capo-relative alphaTex."""

import base64
from pathlib import Path
from subprocess import run

from .picked_guitar import OPEN


def alpha_tex(chart, bars, strokes):
    step = chart.get("eighth_seconds", 30 / chart["quarter_bpm"])
    size = sum(chart["grouping"])
    boundaries = {
        sum(chart["grouping"][: j + 1]) for j in range(len(chart["grouping"]))
    }
    slots = [{} for _ in range(size * len(bars))]
    for when, notes in strokes:
        k = round((when - chart["first_bar"]) / step)
        if not 0 <= k < len(slots):
            raise ValueError("Attack outside chart")
        for string, midi in notes:
            fret = midi - OPEN[string] - chart["capo"]
            if string in slots[k] or not 0 <= fret <= 20:
                raise ValueError(f"Unplayable attack at {k}")
            slots[k][string] = fret
    rows = [
        rf'''\title "{chart["title"]}"
\subtitle "{chart.get("artist", chart.get("film"))} - Picked accompaniment"
\tempo {chart["quarter_bpm"]}
\track "Acoustic guitar"
\instrument 25
\capo {chart["capo"]}
\tuning E4 B3 G3 D3 A2 E2
\ts {chart.get("meter", "7 8")}
\beaming (8 {" ".join(map(str, chart["grouping"]))})'''
    ]
    for i, bar in enumerate(bars):
        if i and bar["section"] == bars[i - 1]["section"]:
            section = ""
        else:
            section = r'\section "' + chart["sections"][bar["section"]][0] + '" '
        row = []
        attacks = slots[size * i : size * (i + 1)]
        chord_names = {c["count"] - 1: c["shape"] for c in bar["changes"] if c["frets"]}
        k = 0
        while k < size:
            notes = [
                f"{fret}.{6 - string}" for string, fret in sorted(attacks[k].items())
            ]
            head = (
                "r"
                if not notes
                else notes[0]
                if len(notes) == 1
                else "(" + " ".join(notes) + ")"
            )
            stop = next(
                j for j in range(k + 1, size + 1) if j in boundaries or attacks[j]
            )
            span = stop - k
            effects = ["d"] if span == 3 else []
            if k in chord_names:
                effects.append(f'txt "{chord_names[k]}"')
            row.append(
                head
                + (".8" if span == 1 else ".4")
                + ("{" + " ".join(effects) + "}" if effects else "")
            )
            k = stop
        rows.append(section + " ".join(row) + (" |" if i + 1 < len(bars) else ""))
    return "\n".join(rows) + "\n"


def build_tab(chart, bars, strokes, slug="sakhi"):
    tex = alpha_tex(chart, bars, strokes)
    Path(f"artifacts/{slug}.atex").write_text(tex)
    run(
        ["node", str(Path(__file__).with_name("sakhi_gp.cjs")), slug, str(len(bars))],
        check=True,
    )
    return tex


def include_alphatab(template):
    dist = Path("artifacts/audio/notation/node_modules/@coderline/alphatab/dist")
    js = (dist / "alphaTab.min.js").read_text()
    font = base64.b64encode((dist / "font/Bravura.woff2").read_bytes()).decode()
    ofl = (dist / "font/Bravura-OFL.txt").read_text()
    return (
        template.replace("__ALPHATAB__", js.replace("</script", r"<\/script"))
        .replace("__BRAVURA__", font)
        .replace("__FONT_LICENSE__", ofl)
    )
