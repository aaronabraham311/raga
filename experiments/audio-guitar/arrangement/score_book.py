import argparse
import json
from html import escape
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
MODELS = {"carbon": "Carbon", "helium": "Helium", "deep": "DeepSeek"}
SONGS = {
    "sakhi": "Santhatha Sakhiye",
    "kizhakku": "Kizhakku Pookkum",
    "pavazha": "Pavazha Malli",
    "radhimaa": "Radhimaa",
}
RUN = ROOT / "runs/score/final"
OUTPUT = ROOT / "experiments/audio-guitar/artifacts/score-book"

STYLE = """
:root {color-scheme:light; --ink:#211e1a;--muted:#655e54;--line:#d6cfc3;
--accent:#7b4b29;--paper:#fffdf8}
*{box-sizing:border-box}body{margin:0;background:#ede9e0;color:var(--ink);
font-family:system-ui,sans-serif;font-size:16px;line-height:1.5}
main{max-width:1080px;padding:2rem 3rem 4rem;margin:auto;background:var(--paper);min-height:100vh}
header{border-bottom:2px solid var(--ink);padding-bottom:1rem;margin-bottom:2rem}
h1,h2{font-family:Georgia,serif;font-weight:500;line-height:1.1;margin:.25em 0}
h1{font-size:clamp(2rem,6vw,3.5rem)}h2{font-size:1.8rem}
p{margin:.5rem 0}nav{margin-bottom:1.5rem;display:flex;justify-content:space-between}
a{color:var(--accent);text-underline-offset:3px}button{font:inherit;background:transparent;
color:var(--ink);border:1px solid var(--line);padding:.2rem .8rem;border-radius:4px;cursor:pointer}
.meta{color:var(--muted);font-size:.9rem}.score-note{font-size:.9rem;margin-bottom:1rem}
.pattern-help{margin:1rem 0;break-inside:avoid;font-size:.9rem}
.pattern-help dt{margin-top:.6rem;font-weight:650;overflow-wrap:anywhere}
.pattern-help dd{margin:.1rem 0 .3rem;color:var(--muted)}
.pattern-help code{font-size:.95em;white-space:normal}
.catalog{width:100%;border-collapse:collapse}.catalog th,.catalog td{padding:1rem;text-align:left;
border-bottom:1px solid var(--line)}.catalog thead th{font-size:.9rem;color:var(--muted)}
.system{display:grid;grid-template-columns:repeat(var(--columns,3),minmax(0,1fr));gap:0;
border-bottom:1px solid var(--line);margin-bottom:1.25rem;break-inside:avoid}
.measure{min-width:0;border-right:1px solid var(--line);padding:.35rem .5rem .6rem}
.measure:last-child{border-right:0}.measure header{padding:0;margin:0 0 .5rem;border:0;min-height:3rem}
.measure .meta{font-variant-numeric:tabular-nums;font-size:.75rem}
.tab{width:100%;height:auto;display:block;overflow:visible}.tab text{font-family:system-ui,sans-serif;
fill:var(--ink);font-size:5px;font-weight:650}.tab line{stroke:#7b756b;stroke-width:.35}
.tab .note-back{fill:var(--paper)}.tab .string{font-weight:400;fill:var(--muted);font-size:4px}
.tab .beat{stroke:#d6cfc3;stroke-dasharray:1 1}.tab .duration{stroke:var(--accent);stroke-width:.45}
@media screen and (max-width:760px){main{padding:1rem}.system{grid-template-columns:minmax(0,1fr)}
.measure{border-right:0;border-top:1px solid var(--line)}.measure header{min-height:0}
.catalog th,.catalog td{padding:.4rem;font-size:.85rem;overflow-wrap:anywhere}.catalog{table-layout:fixed}}
@page{size:auto;margin:12mm}@media print{body{background:white;font-size:10pt}main{padding:0;max-width:none;min-height:0}
nav{display:none}h1{font-size:24pt}h2{font-size:16pt}.system{grid-template-columns:repeat(var(--columns,3),minmax(0,1fr));
margin-bottom:.8rem}.tab .note-back{fill:white}a{color:inherit;text-decoration:none}header{margin-bottom:1rem}}
"""


def page(title, content):
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{escape(title)}</title><style>{STYLE}</style></head><body><main>{content}</main></body></html>
"""


def clock(seconds):
    minutes, remainder = divmod(round(seconds, 1), 60)
    return f"{int(minutes)}:{remainder:04.1f}"


def measure_html(number, chords, tokens, score):
    slots = sum(score["grouping"])
    changes = chords.split("+")
    change_map = {1: changes[0]}
    for change in changes[1:]:
        name, slot = change.rsplit("@", 1)
        change_map[int(slot)] = name
    start = score["start"] + (number - 1) * score["bar_seconds"]
    heading = " · ".join(
        f"{name} (slot {slot})" if slot > 1 else name
        for slot, name in sorted(change_map.items())
    )
    width = 12 + slots * 10
    lines = []
    for string, label in enumerate(("e", "B", "G", "D", "A", "E"), 1):
        y = 12 + (string - 1) * 6
        lines.append(
            f'<text x="0" y="{y + 1.5}" class="string">{label}</text>'
            f'<line x1="9" y1="{y}" x2="{width}" y2="{y}"/>'
        )
    boundary = 0
    for size in score["grouping"]:
        x = 10 + boundary * 10
        lines.append(f'<line class="beat" x1="{x}" y1="7" x2="{x}" y2="46"/>')
        boundary += size
    shape = "-"
    for slot, token in enumerate(tokens, 1):
        shape = change_map.get(slot, shape)
        if shape == "-":
            token = "-"
        x = 15 + (slot - 1) * 10
        lines.append(f'<text text-anchor="middle" x="{x}" y="5">{slot}</text>')
        lines.append(
            f'<text text-anchor="middle" x="{x}" y="50">{escape(token)}</text>'
        )
        if shape == "-":
            continue
        sounding = {
            string: fret
            for string, fret in enumerate(reversed(score["shapes"][shape]), 1)
            if fret.lower() != "x"
        }
        if token in {"D", "U", "d", "u", "X"}:
            strings = sounding.keys()
        elif token == "B":
            strings = [max(sounding)]
        elif token.isdigit():
            strings = {
                min(sounding, key=lambda string: (abs(string - int(digit)), string))
                for digit in token
            }
        else:
            strings = []
        for string in strings:
            y = 12 + (string - 1) * 6
            fret = "×" if token == "X" else sounding[string]
            lines.append(
                f'<rect class="note-back" x="{x - 2.8}" y="{y - 3}" width="5.6" height="6"/>'
                f'<text text-anchor="middle" x="{x}" y="{y + 1.8}">{escape(fret)}</text>'
            )
    return (
        '<article class="measure">'
        f'<header><div class="meta">Bar {number} · {clock(start)}</div>'
        f"<strong>{escape(heading)}</strong></header>"
        f'<svg class="tab" viewBox="0 0 {width} 53" role="img" '
        f'aria-label="Bar {number} guitar tablature and rhythm">'
        + "".join(lines)
        + "</svg></article>"
    )


def pattern_guidance(score):
    used = dict.fromkeys(pattern for _, pattern, _ in score["sections"])
    descriptions = {
        "B": "pluck the lowest sounding string",
        "D": "brush down",
        "U": "brush up",
        "d": "brush down lightly",
        "u": "brush up lightly",
        "X": "muted chuck",
        ".": "let previous notes ring",
        "-": "stop ringing notes and rest",
    }
    patterns = []
    for pattern in used:
        tokens = score["patterns"][pattern].split()
        actions = []
        for slot, token in enumerate(tokens, 1):
            if token.isdigit():
                strings = ", ".join(token)
                if len(token) == 1:
                    action = f"pluck string {strings}"
                else:
                    action = f"pinch strings {strings} together"
            else:
                action = descriptions[token]
            actions.append(f"{slot} {action}")
        patterns.append(
            f"<dt>{escape(pattern)} · <code>{escape(' '.join(tokens))}</code></dt>"
            f"<dd>{escape(' / '.join(actions))}</dd>"
        )
    return (
        '<div class="pattern-help"><strong>Picking and rhythm patterns</strong>'
        "<p>Count each numbered slot once. Use the thumb for the bass, then pick single "
        "strings or pinch the displayed strings together. Brush the chord in the indicated "
        "direction. On a rest, release ringing notes. If a bar has a rest chord, keep silent "
        "until the next chord appears. The tablature shows the strings actually sounded.</p>"
        "<dl>" + "".join(patterns) + "</dl></div>"
    )


def score_page(title, model, score, *, authored_notes=True):
    grouping = " + ".join(map(str, score["grouping"]))
    slots = sum(score["grouping"])
    columns = 2 if slots >= 8 else 3
    shapes = " · ".join(
        f"{escape(chord)} <code>{escape(shape)}</code>"
        for chord, shape in score["shapes"].items()
    )
    content = [
        '<nav><a href="index.html">← Score book</a>'
        '<button type="button" onclick="window.print()">Print score</button></nav>',
        f'<header><p class="meta">{escape(model)} arrangement</p><h1>{escape(title)}</h1>'
        f"<p>Capo {score['capo']} · {slots} slots per bar ({grouping}) · "
        f"{score['bar_seconds']:.2f} seconds per bar · First bar {clock(score['start'])}</p></header>",
        (
            f"<p><strong>Arranger's guide</strong> {escape(score['guide'])}</p>"
            if authored_notes
            else ""
        ),
        "<p><strong>Chord shapes</strong> Read from low E to high e, relative to the capo. "
        + shapes
        + "</p>",
        '<p class="score-note">Each bar numbers equal time slots. The dashed lines mark the '
        "beat groups. Read frets on the six strings, top e to bottom E. 0 is an open string "
        "relative to the capo. B = lowest sounding string · D/U = down/up brush · "
        "d/u = light brush · X = muted chuck · . = let ring · - = stop. Digits specify strings "
        "and simultaneous digits play together. If a string is muted, the nearest sounding "
        "string is used. Chord shapes with x mute that string.</p>",
        pattern_guidance(score),
    ]
    number = 1
    for section, pattern, phrases in score["sections"]:
        tokens = score["patterns"][pattern].split()
        bars = [
            chord
            for phrase in phrases.split()
            for chord in score["phrases"][phrase].split()
        ]
        content.append(
            f'<h2>{escape(section)}</h2><p class="meta">{escape(pattern)} · '
            f"{len(bars)} bars</p>"
        )
        for offset in range(0, len(bars), columns):
            measures = []
            for chord in bars[offset : offset + columns]:
                measures.append(measure_html(number, chord, tokens, score))
                number += 1
            content.append(
                f'<div class="system" style="--columns:{columns}">'
                + "".join(measures)
                + "</div>"
            )
    if authored_notes and score.get("fills"):
        content.append(
            '<h2>Optional fills</h2><p class="meta">Player suggestions</p><ul>'
        )
        content.extend(f"<li>{escape(fill)}</li>" for fill in score["fills"])
        content.append("</ul>")
    return page(f"{title} · {model} guitar score", "".join(content))


def index_page(models=MODELS):
    rows = []
    for slug, title in SONGS.items():
        links = "".join(
            f'<td><a href="{slug}-{model}.html">{escape(name)} score</a></td>'
            for model, name in models.items()
        )
        rows.append(f'<tr><th scope="row">{escape(title)}</th>{links}</tr>')
    return page(
        "Guitar practice score book",
        '<header><h1>Guitar practice score book</h1><p class="meta">'
        f"{len(SONGS)} songs · {len(models)} arrangers · Printable tablature</p></header>"
        "<p>Choose an arrangement to view its complete guitar part.</p>"
        '<table class="catalog"><thead><tr><th>Song</th>'
        + "".join(f"<th>{name}</th>" for name in models.values())
        + "</tr></thead><tbody>"
        + "".join(rows)
        + "</tbody></table>",
    )


def build(run=RUN, output=OUTPUT, *, models=MODELS, authored_notes=True):
    pages = {}
    for model, name in models.items():
        for slug, title in SONGS.items():
            chart = json.loads((run / model / f"{slug}.json").read_text())
            pages[f"{slug}-{model}.html"] = score_page(
                title, name, chart["score"], authored_notes=authored_notes
            )
    output.mkdir(parents=True, exist_ok=True)
    for filename, content in pages.items():
        (output / filename).write_text(content, encoding="utf-8")
    (output / "index.html").write_text(index_page(models), encoding="utf-8")
    return output / "index.html"


def main():
    parser = argparse.ArgumentParser(
        description="Generate a printable guitar score book"
    )
    parser.add_argument("--run", type=Path, default=RUN)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    args = parser.parse_args()
    print(build(args.run, args.output))


if __name__ == "__main__":
    main()
