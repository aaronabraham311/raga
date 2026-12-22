import hashlib
import json
import re
from itertools import pairwise

from .compare_audio import _shape, render
from .compare_sparse import ART, NOTES, OUTPUT, ROOT, compare, digest, summarize, triad
from .sparse_full import offline_model

RUN = ROOT.parents[1] / "runs/song-carbon"


def read(path):
    return json.loads(path.read_text())


def relative_symbol(symbol, capo):
    if symbol == "N":
        return "N"

    def shift(match):
        pc = triad(match.group(0))[0]
        return NOTES[(pc - capo) % 12]

    return re.sub(r"[A-G][b#]?", shift, symbol)


def playable(events, capo):
    names = [relative_symbol(e["chord"], capo) for e in events]
    simple = [dict(chord=n if n.rstrip("m") in NOTES else "N") for n in names]
    shapes = offline_model().practice_shapes(simple)
    output = []
    for e, name, shape in zip(events, names, shapes, strict=True):
        if shape is None and name != "N":
            shape = _shape(name)
        if shape and max(f or 0 for f in shape) > 5:
            raise ValueError(f"Diagram needs more frets for {name}")
        frets = (
            "xxxxxx"
            if shape is None
            else "".join("x" if f is None else str(f) for f in shape)
        )
        output.append(dict(**e, shape=name if shape else "—", frets=frets))
    return output


def matched(reference, **alternatives):
    sequences = [reference, *alternatives.values()]
    times = sorted(
        {t for seq in sequences for e in seq for t in (e["start"], e["end"])}
    )
    outcomes = {key: 0.0 for key in alternatives}
    eligible = 0.0
    for left, right in pairwise(times):
        mid = (left + right) / 2
        ref, *chords = [
            next(e["chord"] for e in seq if e["start"] <= mid < e["end"])
            for seq in sequences
        ]
        kinds = [compare(x, ref) for x in chords]
        if all(k in ("root", "match", "quality") for k in kinds):
            eligible += right - left
            for name, kind in zip(alternatives, kinds, strict=True):
                if kind == "match":
                    outcomes[name] += right - left
    return dict(
        seconds=eligible,
        **{n: v / eligible if eligible else None for n, v in outcomes.items()},
    )


def window_sparse(fused):
    events = []
    for win in fused["windows"]:
        plan = read(RUN / "windows" / (win["id"] + ".json"))
        for e in plan["sparse"]:
            start = max(plan["core_start"], plan["start"] + e["start"])
            end = min(plan["core_end"], plan["start"] + e["end"])
            if end <= start:
                continue
            if events and events[-1]["chord"] == e["chord"]:
                events[-1]["end"] = end
            else:
                events.append(dict(start=start, end=end, chord=e["chord"]))
    assert abs(events[-1]["end"] - fused["windows"][-1]["core_end"]) < 1e-7
    events[-1]["end"] = fused["windows"][-1]["core_end"]
    return events


def build():
    base = json.loads(
        (OUTPUT / "data.js")
        .read_text()
        .removeprefix("window.comparisons=")
        .strip()
        .removesuffix(";")
    )
    data = {}
    metrics = []
    for original in base:
        slug = original["id"]
        fused = read(RUN / "fused" / f"{slug}.json")
        if any(w["status"] == "missing" for w in fused["windows"]):
            raise ValueError(f"Still missing results for {slug}")
        path = ART / "audio" / f"{slug}.wav"
        chart = ART / f"{slug}-chart.json"
        assert digest(path) == original["audio_sha256"] == fused["source_sha256"]
        assert digest(chart) == original["chart_sha256"]
        reference = original["astra"]
        events = playable(fused["events"], original["capo"])
        intervals, stats = summarize(events, reference)
        pair = matched(reference, offline=original["sparse"], hybrid=events)
        short = window_sparse(fused)
        controls = dict(same_window_sparse=short, hybrid=events)
        if fused["carbon"]:
            controls["carbon"] = fused["carbon"]
        screen = matched(reference, **controls)
        timing = {
            name: summarize(seq, reference)[1]["timing"]
            for name, seq in controls.items()
        }
        coverage = f"{fused['valid_windows']}/{fused['window_count']} Carbon clips · {fused['overrides']} label changes by Sparse"
        if fused["fallback_seconds"]:
            coverage += f" · {fused['fallback_seconds']:.1f} s local fallback"
        message = f"On the same {pair['seconds']:.1f} comparable seconds, Sparse alone agreed with Astra {pair['offline']:.1%} of the time and Sparse + Carbon agreed {pair['hybrid']:.1%}."
        chart_id = hashlib.sha256(
            json.dumps(events, sort_keys=True).encode()
        ).hexdigest()
        data[slug] = dict(
            source_sha256=fused["source_sha256"],
            astra_sha256=original["chart_sha256"],
            chart_id=chart_id,
            events=events,
            intervals=intervals,
            stats=stats,
            coverage=coverage,
            comparison=message,
        )
        render(path, OUTPUT / f"{slug}-hybrid.wav", events, chart=read(chart))
        metrics.append(
            dict(
                slug=slug,
                chart_id=chart_id,
                duration=original["duration"],
                coverage=coverage,
                matched_pair=pair,
                matched_controls=screen,
                timing=timing,
                offline=original["stats"],
                hybrid=stats,
            )
        )
        print(slug, coverage, message, screen, timing, flush=True)
    (OUTPUT / "hybrid.js").write_text(
        "window.hybridCharts="
        + json.dumps(data, allow_nan=False, separators=(",", ":"))
        + ";\n"
    )
    (OUTPUT / "hybrid-summary.json").write_text(
        json.dumps(metrics, allow_nan=False, indent=2) + "\n"
    )


if __name__ == "__main__":
    build()
