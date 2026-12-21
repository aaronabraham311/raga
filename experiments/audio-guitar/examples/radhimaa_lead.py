"""Sung-line reduction. Four groups of six sixteenth notes per bar.
Uppercase starts at middle C. Both B's and E's are flat. A dash is a rest.
Repeated letters are separate attacks. Durations default to one unit.
"""

import re
from pathlib import Path
from subprocess import run

from .picked_guitar import OPEN, Guitar

# String number and fret measured from capo 3
NOTES = dict(
    d=(5, 2),
    f=(4, 0),
    g=(4, 2),
    a=(4, 4),
    b=(3, 0),
    C=(3, 2),
    D=(2, 0),
    E=(2, 1),
    F=(2, 3),
    G=(1, 0),
    A=(1, 2),
    B=(1, 3),
)
DURATION = {1: "16", 2: "8", 3: "8{d}", 4: "4", 6: "4{d}"}
REST = "-6 -6 -6 -6"
# The high group vocals are simplified to one line. Leave the dance solo open.
CHOIR = [
    "b2D2D2 b2C4 C2E2D2 b2a2g2",
    "C2D2D2 C2D4 F2D2C2 b2a4",
    "g2D2D2 C2D4 E2F4 C2b2a2",
    "g2a2a2 C2b2a2 g2E2D2 C2D2-2",
]
CHANT = ["D2G2G2 -G2G2- D2F2G2 B2A2G2"] * 2 + [
    "G2G2G2 A2A4 G2G2G2 B2A4",
    "F2F2G2 A2A4 G2G2D2 E2G2-2",
]
TITLE = "dgg2ag dgg3- "
HOOK = [
    TITLE + "d2d-gg dd2g3",
    TITLE + "d2d2dd g3f2g",
    TITLE + "d2ddd2 dgg-ag",
    TITLE + "d2ddd2 dggdgg",
]
ANSWER = [
    "Cbab2g g3-2g DCCDC2 DCba3",
    "C2ab2b g3-2g DCCDC2 DCba3",
    "Cbab2b baa2g2 DCCDC2 DCba3",
    "a2-C3 C3b3 abC2DC b2ag3",
]
BUILD = [
    "-DD2F2 -DDFF2 -D2FF2 ED2D3",
    "CDD-F2 -DDFF2 -D2CF2 ED2D3",
    "D2DEDC C2aC2D D3-2D EDD2DC",
    "b2bEDC Cbabag FDCbab ag2g2-",
]
REFRAIN = [
    "g2a3C bagg3 a2b2CC bagg3",
    "g2a3C bagg3 aC2CC2 bagg3",
    "g2a3a babg3 aC2CC2 bagg3",
    "g2a3b agg2g2 aC2bga b2bag2",
]
ECHO = [
    "dgg2ag dgg2ag dgg2ag dgg2ag",
    "dgg2ag dgg2ag bCC2ag ddd2C2",
    "F2G4 G2B2G2 G2A4 A6",
    "A2B4 B2A2G2 G2A4 F2D2-2",
]
VERSE = [
    "-DDEDC C2CD3 D2DFEF ED2D3",
    "D2DEDC C2D4 D2FE2F ED2D3",
    "-DDEDD CDD2DG F2G2GF D2DEC2",
    "b2CD2E DC2C3 b2CD2E DC2C2-",
    "-DDEDC C2CD3 D2DEFF ED2D3",
    "-DDEDC C2D4 DEFEEF ED2D3",
    "-DD2Cb bgaCD2 D2G4 D2C2D2",
    "bCC2D2 DC2C2b F2F2F2 C2CbD2",
]
LIFT = [
    "D2G3F F2E3D D2G3F FE2E2D",
    "CDG3F FE2E2D DG2G2F FE2E2D",
    "CDG3F D2G2ED D2G3F FE2E2D",
    "b2C2D2 b2C2F2 F2ED3 D4-2",
]
HIGH = [
    "G2G2D2 B2A2G2 E2F2G2 A2G4",
    "A2A2F2 G2F4 D2G2G2 A2G4",
    "E2F2G2 A2A4 G2G2G2 A2C2D2",
    "C2D2F2 G2D4 G2A2B2 A2G2-2",
]
LINES = (
    [REST]
    + CHOIR
    + CHANT
    + HOOK
    + ANSWER
    + HOOK[:2] * 2
    + BUILD
    + REFRAIN * 2
    + CHOIR
    + [REST] * 4
    + ECHO
    + VERSE
    + LIFT
    + REFRAIN * 2
    + HIGH
    + REFRAIN
    + ["g2D4 -6 -6 -6"]
)


def beats(line):
    groups = line.split()
    assert len(groups) == 4, line
    for group in groups:
        tokens = re.findall(r"(.)([1-6]?)", group)
        assert sum(int(n or 1) for _, n in tokens) == 6, group
        for name, n in tokens:
            yield name, int(n or 1)


def melody(chart, bars, duration):
    lead = Guitar(duration)
    step = 10 / chart["quarter_bpm"]
    rows = [
        r"""\title "Radhimaa"
\subtitle "Sai Abhyankkar - vocal melody"
\tempo 102
\track "Vocal melody"
\instrument 25
\capo 3
\tuning E4 B3 G3 D3 A2 E2
\ts 12 8
\beaming (8 3 3 3 3)"""
    ]
    for i, (bar, line) in enumerate(zip(bars, LINES, strict=True)):
        row = []
        if not i or bar["section"] != bars[i - 1]["section"]:
            row.append(r'\section "' + chart["sections"][bar["section"]][0] + '"')
        k = 0
        for name, length in beats(line):
            token = "r"
            if name != "-":
                string, fret = NOTES[name]
                token = f"{fret}.{string}"
                midi = OPEN[6 - string] + chart["capo"] + fret
                t = bar["start"] + k * step
                lead.brush(
                    t,
                    [(6 - string, midi)],
                    0.93 if k % 6 == 0 else 0.78,
                    t + length * step,
                )
            row.append(token + "." + DURATION[length])
            k += length
        rows.append(" ".join(row) + (" |" if i + 1 < len(bars) else ""))
    tex = "\n".join(rows) + "\n"
    Path("artifacts/radhimaa-lead.atex").write_text(tex)
    run(
        [
            "node",
            str(Path(__file__).with_name("sakhi_gp.cjs")),
            "radhimaa",
            str(len(bars)),
            "lead",
        ],
        check=True,
    )
    return tex, lead.render()
