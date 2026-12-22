import argparse
import hashlib
import json
from pathlib import Path

from .compare_audio import render
from .compare_hybrid import matched, playable, read
from .compare_sparse import ART, OUTPUT, ROOT, digest, summarize

REVISION = ROOT.parents[1] / "runs/revision/fused"
SECOND = ROOT.parents[1] / "runs/revision/self-fused"


def load_js(path, prefix):
    text = path.read_text().strip()
    if not text.startswith(prefix) or not text.endswith(";"):
        raise ValueError(f"Unexpected JavaScript data in {path}")
    return json.loads(text[len(prefix) : -1])


def build(revision=None, output=OUTPUT, art=ART, second=False):
    revision = revision or (SECOND if second else REVISION)
    name = "second" if second else "revised"
    label = "second listen" if second else "revised hybrid"
    js_name = "secondCharts" if second else "revisedCharts"
    base = load_js(output / "data.js", "window.comparisons=")
    hybrid = load_js(output / "hybrid.js", "window.hybridCharts=")
    intermediate = (
        load_js(output / "second.js", "window.secondCharts=")
        if not second and (output / "second.js").exists()
        else {}
    )
    data, metrics = {}, []
    for original in base:
        slug = original["id"]
        fused = read(revision / f"{slug}.json")
        prior = hybrid[slug]
        if any(w["status"] == "missing" for w in fused["windows"]):
            raise ValueError(f"Still missing results for {slug}")
        path = art / "audio" / f"{slug}.wav"
        chart = art / f"{slug}-chart.json"
        if (
            not digest(path)
            == original["audio_sha256"]
            == fused["source_sha256"]
            == prior["source_sha256"]
        ):
            raise ValueError(f"Audio mismatch for {slug}")
        if not digest(chart) == original["chart_sha256"] == prior["astra_sha256"]:
            raise ValueError(f"Reference mismatch for {slug}")
        events = playable(fused["events"], original["capo"])
        intervals, stats = summarize(events, original["astra"])
        hybrid_intervals, hybrid_stats = summarize(events, prior["events"])
        vs_hybrid = dict(intervals=hybrid_intervals, stats=hybrid_stats)
        extra = {}
        middle = {}
        if slug in intermediate:
            previous = intermediate[slug]
            if (
                previous["source_sha256"] != original["audio_sha256"]
                or previous["astra_sha256"] != original["chart_sha256"]
                or previous["hybrid_chart_id"] != prior["chart_id"]
            ):
                raise ValueError(f"Stale second listen for {slug}")
            changes, metrics_vs_second = summarize(events, previous["events"])
            extra["second_chart_id"] = previous["chart_id"]
            extra["vs_second"] = dict(intervals=changes, stats=metrics_vs_second)
            middle["second"] = previous["events"]
        pair = matched(
            original["astra"],
            offline=original["sparse"],
            hybrid=prior["events"],
            revised=events,
            **middle,
        )
        if pair["seconds"]:
            second_score = f"the second listen {pair['second']:.1%}, " if middle else ""
            message = f"On the same {pair['seconds']:.1f} comparable seconds, Sparse alone agreed with Astra {pair['offline']:.1%} of the time, the original hybrid {pair['hybrid']:.1%}, {second_score}and the {label} {pair['revised']:.1%}."
        else:
            message = "No comparable seconds across Sparse, both hybrids, and Astra."
        coverage = f"{fused['valid_windows']}/{fused['window_count']} Carbon clips · {fused['overrides']} label changes by Sparse"
        if fused["fallback_seconds"]:
            coverage += f" · {fused['fallback_seconds']:.1f} s local fallback"
        chart_id = hashlib.sha256(
            json.dumps(events, sort_keys=True).encode()
        ).hexdigest()
        data[slug] = dict(
            source_sha256=fused["source_sha256"],
            astra_sha256=original["chart_sha256"],
            chart_id=chart_id,
            hybrid_chart_id=prior["chart_id"],
            events=events,
            intervals=intervals,
            stats=stats,
            vs_hybrid=vs_hybrid,
            matched=pair,
            coverage=coverage,
            comparison=message,
            **extra,
        )
        render(path, output / f"{slug}-{name}.wav", events, chart=read(chart))
        metrics.append(
            dict(
                slug=slug,
                chart_id=chart_id,
                matched=pair,
                revised=stats,
                vs_hybrid=vs_hybrid,
            )
        )
        print(slug, message, flush=True)
    (output / f"{name}.js").write_text(
        f"window.{js_name}="
        + json.dumps(data, allow_nan=False, separators=(",", ":"))
        + ";\n"
    )
    (output / f"{name}-summary.json").write_text(
        json.dumps(metrics, allow_nan=False, indent=2) + "\n"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--revision", type=Path, help="Override the fused input directory"
    )
    parser.add_argument(
        "--second", action="store_true", help="Render the second listen"
    )
    parser.add_argument("--output", type=Path, default=OUTPUT)
    parser.add_argument("--art", type=Path, default=ART)
    args = parser.parse_args()
    build(args.revision, args.output, args.art, second=args.second)
