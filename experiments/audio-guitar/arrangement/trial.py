import fcntl
import hashlib
import io
import json
import sys
import traceback
import wave
from concurrent.futures import ThreadPoolExecutor, as_completed

import numpy as np
from scipy import signal
from scipy.io import wavfile

from arrangement.billing import (
    HERE,
    RECORDED,
    ROOT,
    call,
    init,
    now,
    read,
    report,
    save,
)
from arrangement.perform import voicing
from arrangement.probe import measure, run_queries

ART = ROOT / "experiments/audio-guitar/artifacts"
SONGS = ("sakhi", "kizhakku", "pavazha", "radhimaa", "flower")
MODELS = ("carbon", "helium", "deep")
PATTERNS = ("sparse", "pick", "pulse", "brush", "full", "rest")


def compact(d):
    return json.dumps(d, separators=(",", ":"), allow_nan=False)


def chart_of(song):
    chart = read(RECORDED.parent / "selective-songs/charts" / f"{song}.json")
    assert (
        song in SONGS
        and chart["source_sha256"]
        == hashlib.sha256((ART / "audio" / f"{song}.wav").read_bytes()).hexdigest()
    )
    return chart


def clip(song, start, duration, guide=None):
    sr, x = wavfile.read(ART / "audio" / f"{song}.wav", mmap=True)
    assert sr == 44100
    a = int(start * sr)
    b = a + int(duration * sr)
    y = signal.resample_poly(x[a:b].mean(axis=1) / 32768, 1, 2)
    if guide:
        rate, g = wavfile.read(guide, mmap=True)
        assert rate == 22050
        u = g[a // 2 : a // 2 + len(y)].astype(float) / 32768
        scale = (
            0.82
            * np.sqrt(np.mean(np.square(x[::80].astype(float))))
            / max(1, np.sqrt(np.mean(g[::40].astype(float) ** 2)))
        )
        y = y[: len(u)] + scale * u
    return y


def pack(streams):
    y = np.concatenate([np.r_[a, np.zeros(8820)] for a in streams])
    assert len(y) <= 25 * 22050
    target = io.BytesIO()
    with wave.open(target, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(22050)
        w.writeframes((y * (29500 / max(0.01, np.max(abs(y))))).astype("<i2").tobytes())
    return target.getvalue()


def prepare(song):
    chart = chart_of(song)
    structure = read(RECORDED / "structure" / f"{song}.json")
    evidence = measure(ART / "audio" / f"{song}.wav")
    events = chart["events"]
    dur = chart["duration"]
    graded = []
    for c in range(8):
        score = 0
        for e in events:
            if e["chord"] == "N":
                continue
            _, f = voicing(e["chord"], c)
            used = [n for n in f if n is not None]
            score += (e["end"] - e["start"]) * (
                min(used) + 0.2 * max(used) - 0.25 * used.count(0)
            )
        graded.append(round(score / dur, 2))

    def dig(v):
        return round(float(v), 2)

    table = []
    for i, s in enumerate(structure["sections"]):
        a, b = s["start"], s["end"]
        ev = [
            e for e in events if e["end"] > a and e["start"] < b and e["chord"] != "N"
        ]
        seq = [e["chord"] for e in ev]
        table.append(
            [
                i,
                dig(a),
                dig(b),
                s["group"],
                dig(s["energy"]),
                dig(s["lead"]),
                dig(s["chords_per_bar"]),
                ",".join(seq),
            ]
        )
    timeline = [[dig(e["start"]), e["chord"]] for e in events]
    risk = [
        (dig(e["start"]), dig(e["end"]), e["chord"])
        for e in events
        if e["end"] - e["start"] < 0.28
    ]
    times = [round(min(dur - 7, max(0, dur * z)), 1) for z in (0.16, 0.52, 0.85)]
    brief = f"""You are arranging one complete recording for a solo acoustic guitarist to accompany a singer. Keep the music recognizable and comfortable to play. Work in concert pitch, seconds. No lyrics. Use the song-wide arc, repeating motifs, voice space, endings and local evidence. Automated estimates are fallible.
Length {dur:.2f}s. Estimated key {structure["key"]}, pulse {structure["bpm"]:.2f} BPM, grouped eighths {structure["grouping"]}. Capo difficulty estimates (lower easier, indices 0-7) {graded}.
Sections [index,start,end,acoustic family,energy,midrange prominence proxy for lead,chords/bar,chord sequence]. Families are hints of similar material, not proof. {compact(table)}
Intervals detected as very quiet: {compact([[dig(a), dig(b)] for a, b in structure["rests"]])}. Very short events to check: {compact(risk)}.
Concert chord starts, N no chord: {compact(timeline)}"""
    wav = pack([clip(song, t, 7) for t in times])
    ear = call(
        "carbon",
        song + "-survey",
        brief
        + f"""
Listen to these three 7-second original excerpts at {times} in order, separated by 0.4 s. Give practical acoustic arrangement advice grounded in what is audible. Identify a passage to hear in the mix. Only JSON {{"observations":"<=80 words","focus":seconds}}. Start with {{ now.""",
        wav,
    )
    save(
        HERE / "input" / f"{song}.json",
        dict(brief=brief, ear=ear, structure=structure, chart=chart, prepared=now()),
    )
    np.savez(HERE / "input" / f"{song}.npz", **evidence)


def analyze(model, song):
    path = HERE / "survey" / model / f"{song}.json"
    if path.exists():
        return
    info = read(HERE / "input" / f"{song}.json")
    prompt = (
        info["brief"]
        + "\nListening notes: "
        + compact(info["ear"])
        + """
You can investigate the recording using your own restricted Python measurement expressions before committing. Design 2-4 useful queries for uncertain sections, harmony or dynamics. Arrays at 10 frames/second: db (loudness), flux (normalized attacks), bass and chroma (N x 12, C through B). Use 10 times seconds as integer slice indices. Available np.mean, median, min, max, abs, diff, sum, std, argmax, argsort, signal.find_peaks(a) returning indices only. Axis allowed. Arithmetic and slices allowed. No imports, other functions or statements. Up to 36 numbers returned per expression. Return JSON only {"queries":["np.mean(bass[50:100],axis=0)","np.max(db[-40:])"],"focus":start_seconds_to_audition,"idea":"concise musical intent"}. Start with the JSON object immediately."""
    )

    def validate(d):
        if (
            not isinstance(d.get("queries"), list)
            or not d["queries"]
            or not all(isinstance(v, str) for v in d["queries"])
        ):
            raise ValueError("queries must be strings in a list.")
        return d

    req = call(model, song + "-" + model + "-investigate", prompt, validator=validate)
    with np.load(HERE / "input" / f"{song}.npz") as f:
        results = run_queries(req["queries"], dict(f))
    # Match the exact draft prompt even for checks that the first interpreter
    # rejected. The subsequent critique uses all newly computed results.
    saved = read(RECORDED / "survey" / model / f"{song}.json")
    if saved["request"] != req:
        raise ValueError("Survey request differs from stored run")
    for row, initial in zip(results, saved["results"], strict=True):
        if initial[1] == "unavailable":
            row[1] = initial[1]
        elif row != initial:
            raise ValueError("Measurement drifted on replay")
    save(path, dict(request=req, results=results))


def panel(fn, args, workers=6):
    failed = []
    with ThreadPoolExecutor(workers) as pool:
        futs = {pool.submit(fn, *a): a for a in args}
        for f in as_completed(futs):
            try:
                f.result()
            except Exception:
                traceback.print_exc()
                failed.append(futs[f])
            else:
                print("finished", futs[f], flush=True)
    if failed:
        raise RuntimeError(str(failed))


def start():
    init()
    try:
        if "prepare" in sys.argv:
            panel(
                prepare,
                [(s,) for s in SONGS if not (HERE / "input" / f"{s}.json").exists()],
                3,
            )
        if "analyze" in sys.argv:
            panel(analyze, [(m, s) for s in SONGS for m in MODELS])
    finally:
        report()


if __name__ == "__main__":
    HERE.mkdir(exist_ok=True, parents=True)
    with (HERE / "run.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        start()
