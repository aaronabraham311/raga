import argparse
import base64
import html
import io
import json
import wave
from itertools import pairwise
from pathlib import Path


def comparison_segments(data, candidate):
    if data["source"]["sha256"] != candidate["source_sha256"]:
        raise ValueError(
            "Baseline and smoothing results refer to different audio sources."
        )
    blocks = candidate["blocks"]
    if (
        not blocks
        or blocks[0]["start"] != data["excerpt"]["start"]
        or blocks[-1]["end"] != data["excerpt"]["end"]
        or any(a["end"] != b["start"] for a, b in pairwise(blocks))
    ):
        raise ValueError(
            "Smoothing blocks must cover the baseline excerpt continuously."
        )
    segments = []
    for block in blocks:
        original = next(
            (
                s["chord"]
                for s in data["segments"]
                if s["start"] <= block["start"] < s["end"]
            ),
            None,
        )
        if original != block["baseline"]:
            raise ValueError(
                "Smoothing artifact does not match the original predictions."
            )
        if segments and segments[-1]["chord"] == block["smoothed"]:
            segments[-1]["end"] = block["end"]
        else:
            segments.append(
                {
                    "start": block["start"],
                    "end": block["end"],
                    "chord": block["smoothed"],
                }
            )
    return segments


def make_review(result, audio, output, smoothing=None):
    data = json.loads(result.read_text())
    candidate = json.loads(smoothing.read_text()) if smoothing else None
    segments = comparison_segments(data, candidate) if candidate else data["segments"]
    start, end = data["excerpt"]["start"], data["excerpt"]["end"]
    # Embed only the reviewed excerpt so previews need no sibling-file access.
    with wave.open(str(audio), "rb") as original:
        rate = original.getframerate()
        original.setpos(round(start * rate))
        frames = original.readframes(round((end - start) * rate))
        buffer = io.BytesIO()
        with wave.open(buffer, "wb") as excerpt:
            excerpt.setparams(original.getparams())
            excerpt.writeframes(frames)
    source = "data:audio/wav;base64," + base64.b64encode(buffer.getvalue()).decode(
        "ascii"
    )
    rows = []
    for s in segments:
        if candidate:
            originals = [
                old["chord"]
                for old in data["segments"]
                if old["start"] < s["end"] and old["end"] > s["start"]
            ]
            cells = f'<td class="smoothed">{html.escape(s["chord"])}</td><td>{html.escape(" → ".join(originals))}</td>'
        else:
            cells = f"<td>{html.escape(s['chord'])}</td><td>{s['similarity']:.3f}</td><td>{s['margin']:.3f}</td>"
        rows.append(
            f'<tr><td><button data-time="{s["start"]}">{s["start"]:.1f}–{s["end"]:.1f}s</button></td>{cells}</tr>'
        )
    rows = "\n".join(rows)
    headings = (
        "<th>Smoothed guess</th><th>Original guesses during interval</th>"
        if candidate
        else "<th>Chord guess</th><th>Similarity</th><th>Gap to runner-up</th>"
    )
    description = (
        f"Smoothed predictions (change penalty {candidate['penalty']:.2f}) alongside the original guesses."
        if candidate
        else "Original baseline predictions."
    )
    review_note = (
        f'<p role="note"><strong>Review status:</strong> {html.escape(candidate["review_note"])}</p>'
        if candidate and candidate.get("review_note")
        else ""
    )
    output.write_text(f'''<!doctype html>
<html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>Raga — listening review {start:g}–{end:g}s</title>
<style>
body {{font:17px system-ui;max-width:800px;margin:40px auto;padding:0 20px;background:#faf9f5;color:#242424}}
audio {{width:100%}} table {{width:100%;border-collapse:collapse}} td,th {{padding:10px;text-align:left;border-bottom:1px solid #ddd}}
button {{font:inherit;cursor:pointer}} .active {{background:#e0eedf}} .player {{position:sticky;top:0;background:#faf9f5;padding:12px 0}}
.smoothed {{font-weight:700;font-size:1.2em}}
</style>
<h1>Raga: listening review {start:g}–{end:g}s</h1>
<p>{description} {start:g}–{end:g} seconds. Chord names remain unverified.</p>
{review_note}
<div class="player"><audio id="audio" controls preload="metadata" src="{source}"></audio>
<button id="restart">Play excerpt</button> <span id="current" aria-live="polite"></span></div>
<p id="playback-error" role="alert"></p>
<p>Click a timestamp to listen from there. Review one short passage at a time: does the harmony repeat,
and do the predicted changes follow it? Record a steady interval or a clear change before checking chord names.</p>
<p>Smoothing favors fewer chord changes; it does not establish correct chord names. N means low energy.
Timestamps use 0.5-second blocks; they are not precise onsets. No guitar voicings are generated yet.</p>
<table><thead><tr><th>Time</th>{headings}</tr></thead><tbody>{rows}</tbody></table>
<script>
const audio = document.getElementById('audio');
const rows = [...document.querySelectorAll('tbody tr')];
const segments = {json.dumps(segments)};
const originalSegments = {json.dumps(data["segments"])};
const isComparison = {json.dumps(bool(candidate))};
const excerptStart = {start};
function playFrom(time) {{audio.currentTime=time-excerptStart;audio.play().catch(e=>document.getElementById('playback-error').textContent=e.message);}}
audio.addEventListener('error',()=>{{document.getElementById('playback-error').textContent='Audio could not load. Open this HTML file directly in your browser. '+(audio.error?.message || '');}});
document.getElementById('restart').onclick=()=>playFrom({start});
document.querySelectorAll('[data-time]').forEach(b=>b.onclick=()=>playFrom(Number(b.dataset.time)));
audio.addEventListener('timeupdate',()=>{{
 const sourceTime=audio.currentTime+excerptStart;
 if(sourceTime >= {end}) audio.pause();
 let current='';
 segments.forEach((s,i)=>{{const active=sourceTime>=s.start && sourceTime<s.end;
 rows[i].classList.toggle('active',active);if(active)current=s.chord;}});
 const original=originalSegments.find(s=>sourceTime>=s.start && sourceTime<s.end);
 document.getElementById('current').textContent=current ? (isComparison ? 'Smoothed: '+current+' · Original: '+(original?.chord || '') : 'Guess: '+current) : '';
}});
</script></html>''')


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description=(
            "Create a local listening sheet from baseline JSON and a local audio file."
        )
    )
    parser.add_argument("result", type=Path)
    parser.add_argument("audio", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument(
        "--smoothing", type=Path, help="Saved smoothing experiment JSON for comparison"
    )
    args = parser.parse_args()
    make_review(args.result, args.audio, args.output, args.smoothing)
