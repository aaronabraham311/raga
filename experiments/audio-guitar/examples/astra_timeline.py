import json
import math
import re
from itertools import groupby
from pathlib import Path

ARTIFACTS = Path(__file__).resolve().parents[1] / "artifacts"


def gap(start, end):
    return dict(start=start, end=end, chord="", shape="—", frets="xxxxxx")


def arrangement(slug: str, duration: float) -> tuple[list[dict], list[dict]]:
    """Expand a saved arrangement on its original audio clock, including gaps."""
    if not re.fullmatch(r"[a-z0-9-]+", slug):
        raise ValueError(f"Invalid song ID: {slug}")
    duration = float(duration)
    if not math.isfinite(duration) or duration <= 0:
        raise ValueError("Duration must be finite and positive")
    chart = json.loads((ARTIFACTS / f"{slug}-chart.json").read_text())
    # Use the same grid (including the custom eighth-note duration and
    # five-decimal rounding) as all five original saved players.
    from .sakhi import expand

    bars = expand(chart)
    step = chart.get("eighth_seconds", 30 / chart["quarter_bpm"])
    chart_end = bars[-1]["start"] + sum(chart["grouping"]) * step
    changes = [change for bar in bars for change in bar["changes"]]
    first = changes[0]["time"]
    events = []
    if first > 0:
        events.append(gap(0.0, min(first, duration)))

    for index, change in enumerate(changes):
        start = change["time"]
        if start >= duration:
            break
        stop = changes[index + 1]["time"] if index + 1 < len(changes) else chart_end
        end = min(stop, duration)
        chord = change["chord"]
        shape = "—" if chord == "N" else change["shape"]
        frets = "xxxxxx" if chord == "N" else change["frets"]
        events.append(dict(start=start, end=end, chord=chord, shape=shape, frets=frets))

    if chart_end < duration:
        events.append(gap(chart_end, duration))

    section_starts = [
        (section, next(group)["start"])
        for section, group in groupby(bars, key=lambda bar: bar["section"])
    ]
    sections = []
    for index, (section, start) in enumerate(section_starts):
        if start >= duration:
            break
        stop = (
            section_starts[index + 1][1]
            if index + 1 < len(section_starts)
            else chart_end
        )
        sections.append(
            dict(
                start=start, end=min(stop, duration), name=chart["sections"][section][0]
            )
        )

    return events, sections
