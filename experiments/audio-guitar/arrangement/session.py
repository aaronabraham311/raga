import fcntl
import re
import sys
from difflib import SequenceMatcher

import numpy as np

from arrangement.perform import perform
from arrangement.trial import (
    HERE,
    MODELS,
    PATTERNS,
    SONGS,
    call,
    compact,
    init,
    panel,
    read,
    report,
)


def consistency(info):
    secs = info["structure"]["sections"]
    ev = info["chart"]["events"]
    sequences = [
        [
            e["chord"]
            for e in ev
            if s["start"] <= e["start"] < s["end"] and e["chord"] != "N"
        ]
        for s in secs
    ]
    recurring = []
    for i, a in enumerate(sequences):
        for j, b in enumerate(sequences[:i]):
            match = SequenceMatcher(None, a, b, autojunk=False).find_longest_match()
            if match.size >= 3:
                recurring.append([j, i, a[match.a : match.a + match.size]])
    return sorted(recurring, key=lambda x: -len(x[-1]))[:8]


def context(model, song):
    info = read(HERE / "input" / f"{song}.json")
    investigation = read(HERE / "survey" / model / f"{song}.json")
    prompt = (
        info["brief"]
        + "\nOriginal recording listener: "
        + compact(info["ear"])
        + "\nYour Python checks (10 fps, chroma C..B): "
        + compact(investigation)
        + "\nRecurring ordered chord runs [section,other section,shared motif]: "
        + compact(consistency(info))
    )
    return info, prompt


SPEC = """Return a complete playable plan as JSON only. Start the object immediately, no prose. Example {"capo":2,"pulse":1,"parts":[[0,"sparse",0.8],[1,"pulse",1.0]],"edits":[[12.14,12.65,"N"]],"focus":11.0,"intent":"brief musical rationale"}. Include every section index exactly once. Each part is [index,pattern,gain 0.4..1.4]. Available patterns: sparse (bass + one high note, holds), pick (3-note arpeggios), pulse (bass then middle dyad), brush (strum on each pulse, occasional upstroke), full (driving bass strums and upstrokes), rest (silence). Capo 0..7. Pulse multiplier 1 normally, 2 for double-time on a slow even meter or 0.5 for half-time on fast even meter. Keep 1 in 7/8. Use ample space and dynamic contrast between voice and instrumental sections, consistent patterns where hooks return, no unnecessary complexity. Keep the base chart intact unless a correction would clearly help. Optional absolute edits [start,end,concert chord] replace just that span (max 20 edits). Chords A-G with optional # or b and suffix m,7,m7,maj7,sus2,sus4 or plain major. N means rest. Very quiet intervals auto-muted. Use holds to bridge spurious short chords if useful. Focus is a start time in seconds to check your own playing against the original."""


def validate(info, d):
    if not isinstance(d.get("capo"), int) or not 0 <= d["capo"] <= 7:
        raise ValueError("capo integer 0..7")
    parts = d["parts"]
    n = len(info["structure"]["sections"])
    if (
        len(parts) != n
        or sorted(i for i, p, g in parts) != list(range(n))
        or not all(p in PATTERNS and 0.4 <= g <= 1.4 for i, p, g in parts)
    ):
        raise ValueError(
            f"Use all {n} indices 0 to {n - 1} once, allowed patterns and gain 0.4..1.4."
        )
    if all(p == "rest" for _, p, _ in parts):
        raise ValueError("Need audible sections")
    dur = info["chart"]["duration"]
    edits = d.get("edits", [])
    if len(edits) > 20:
        raise ValueError("Use at most 20 edits")
    for start, end, chord in edits:
        if not (
            0 <= start < end <= dur + 0.05
            and re.fullmatch(r"N|[A-G][#b]?(?:m|7|m7|maj7|sus2|sus4)?", chord)
        ):
            raise ValueError("Invalid edit time or chord spelling.")
    pulse = d.get("pulse", 1)
    if pulse not in (0.5, 1, 2) or len(info["structure"]["grouping"]) == 3:
        pulse = 1
    return dict(
        capo=d["capo"],
        parts=parts,
        edits=edits,
        pulse=pulse,
        focus=round(max(0, min(float(d.get("focus", 0)), dur - 7.6)), 2),
        intent=str(d.get("intent", ""))[:600],
    )


def structure_for(info, plan):
    s = info["structure"].copy()
    if plan["pulse"] == 2:
        a = np.array(s["beats"])
        s["beats"] = sorted(s["beats"] + ((a[1:] + a[:-1]) / 2).tolist())
    elif plan["pulse"] == 0.5:
        s["beats"] = s["beats"][::2]
    s["bpm"] *= plan["pulse"]
    return s


def render(info, plan, path):
    if (
        path.exists()
        and path.with_suffix(".json").exists()
        and read(path.with_suffix(".json"))["plan"] == plan
    ):
        return
    perform(info["chart"], structure_for(info, plan), plan, path)


def draft(m, s):
    info, prompt = context(m, s)
    path = HERE / "draft" / m / f"{s}.wav"
    if path.with_suffix(".json").exists() and path.exists():
        return
    plan = call(
        m,
        s + "-" + m + "-plan",
        prompt + "\n" + SPEC,
        validator=lambda d: validate(info, d),
    )
    render(info, plan, path)


def main():
    init()
    try:
        jobs = [
            (m, s)
            for s in SONGS
            for m in MODELS
            if (HERE / "survey" / m / f"{s}.json").exists()
        ]
        if "draft" in sys.argv:
            panel(draft, jobs)
    finally:
        report()


if __name__ == "__main__":
    with (HERE / "run.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        main()
