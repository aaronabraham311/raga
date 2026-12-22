import fcntl
import hashlib
import shutil

import numpy as np

from arrangement.session import SPEC, context, render, validate
from arrangement.trial import (
    HERE,
    MODELS,
    SONGS,
    call,
    clip,
    compact,
    init,
    now,
    pack,
    panel,
    read,
    report,
    run_queries,
    save,
)


def soundcheck(model, song):
    done = HERE / "outcomes" / model / f"{song}.json"
    if done.exists():
        return
    info, brief = context(model, song)
    take = HERE / "draft" / model / f"{song}.wav"
    d = read(take.with_suffix(".json"))
    old = d["plan"]
    secs = info["structure"]["sections"]
    dur = info["chart"]["duration"]
    survey = read(HERE / "survey" / model / f"{song}.json")
    with np.load(HERE / "input" / f"{song}.npz") as f:
        recovered = run_queries(survey["request"]["queries"], dict(f))
    # The section nearest the ending is also checked, even if the actor chose a hook.
    t = old["focus"]
    end = max(0, dur - 6.7)
    if abs(end - t) < 6:
        end = round(dur * 0.35, 2)
    moments = [t, end]

    def describe(plan, times, seconds):
        return [
            [
                round(t, 2),
                [
                    (int(i), p, g)
                    for i, p, g in plan["parts"]
                    if secs[i]["end"] > t and secs[i]["start"] < t + seconds
                ],
                [e for e in plan["edits"] if e[1] > t and e[0] < t + seconds],
            ]
            for t in times
        ]

    def aud(times):
        views = pack(
            [
                clip(song, start, 5.65, guide)
                for start in times
                for guide in [None, take]
            ]
        )
        return call(
            "carbon",
            song + "-" + model + "-audit",
            f"""Listen as a guitarist checking a draft against the song. Two pairs of 5.65s each. In each pair: clean song, then same passage with proposed guitar. Short silent gaps. Starts in seconds {times}. Chosen parts [start, [section,pattern,gain], chord edits] {compact(describe(old, times, 5.65))}. Trust the unmixed source, not the guitar, for evidence. Do you hear a clash, crowded vocal, missed accent, poor level, unwanted change, or late ending? Suggest localized changes only where useful, preserve good playing. Distinguish a poor mix from a bad chord. No scores. Begin JSON immediately: {{"notes":"give specific observations with song seconds, max 85 words","fix":"concise actionable advice or keep"}}""",
            views,
        )

    notes = aud(moments)
    brief += (
        "\nYour initial rendered plan "
        + compact(old)
        + "\nUpdated restricted Python results "
        + compact(recovered)
        + "\nFeedback from hearing the source and rendered mix at "
        + compact(moments)
        + ": "
        + compact(notes)
    )
    revise_prompt = """\nUse this listening feedback and acoustic checks to finalize the arrangement. You may ask to hear two other passages if necessary by returning {"relisten":[start1,start2]} for a new independent critique. Otherwise return your complete revised plan now. Preserve what works and keep the same plan if no improvement is compelling. Do not write commentary outside JSON.\n"""

    def step(d):
        if "relisten" in d:
            return {
                "relisten": [
                    min(max(float(x), 0.0), dur - 6) for x in d["relisten"][:2]
                ]
            }
        return validate(info, d)

    new = call(
        model,
        song + "-" + model + "-revise",
        brief + revise_prompt + SPEC,
        validator=step,
    )
    followup = None
    if "relisten" in new:
        times = (new["relisten"] + [t, end])[:2]
        followup = dict(times=times, feedback=aud(times))
        new = call(
            model,
            song + "-" + model + "-refine",
            brief
            + "\nAdditional sound check "
            + compact(followup)
            + "\nProvide your final plan after these checks.\n"
            + SPEC,
            validator=lambda d: validate(info, d),
        )
    revised = HERE / "revision" / model / f"{song}.wav"
    render(info, new, revised)

    # Locate the greatest actual musical change, including rollbacks to the chart.
    def chord_at(rows, t):
        return next((r["chord"] for r in rows if r["start"] <= t < r["end"]), "N")

    rows = read(revised.with_suffix(".json"))["timeline"]
    diffs = []
    for _j, (i, p, g) in enumerate(old["parts"]):
        _, q, h = next(r for r in new["parts"] if r[0] == i)
        mid = (secs[i]["start"] + secs[i]["end"]) / 2
        if (p, g) != (q, h):
            diffs.append(((p != q) + abs(g - h), mid))
    for a, b, _c in old["edits"] + new["edits"]:
        mid = (a + b) / 2
        if chord_at(d["timeline"], mid) != chord_at(rows, mid):
            diffs.append((1.1 + min(1, (b - a) * 0.1), mid))
    if not diffs and new["pulse"] == old["pulse"] and new["capo"] == old["capo"]:
        chosen = revised
        check = {"verdict": "unchanged"}
    else:
        when = round(max(0, min(dur - 7.6, max(diffs)[1] - 3.6)), 2) if diffs else t
        flip = hashlib.sha256((model + song).encode()).digest()[0] % 2
        order = [take, revised][:: 1 - 2 * flip]
        comparison = pack([clip(song, when, 7.6, g) for g in (None, *order)])

        def ballot(obj):
            if obj.get("verdict") not in ("A", "B", "tie"):
                raise ValueError("verdict must be A,B, or tie")
            return obj

        check = call(
            "carbon",
            song + "-" + model + "-compare",
            """Three 7.6-second excerpts of the same passage, separated by short pauses: clean song, then mix A, then mix B. Which acoustic guitar backing works better? Judge chord fit, downbeats, voice space, natural dynamics and playability. Do not reward extra volume. Tie if no clear difference. JSON only, immediately: {"verdict":"A" or "B" or "tie","note":"one sentence"}""",
            comparison,
            validator=ballot,
        )
        chosen = (
            order[0 if check["verdict"] == "A" else 1]
            if check["verdict"] != "tie"
            else take
        )
        check.update(start=when, first=order[0].parent.parent.name)
    final = HERE / "final" / model / f"{song}.wav"
    final.parent.mkdir(parents=True, exist_ok=True)
    for ext in (".wav", ".json"):
        shutil.copyfile(chosen.with_suffix(ext), final.with_suffix(ext))
    plan = read(final.with_suffix(".json"))["plan"]
    control = HERE / "control" / model / f"{song}.wav"
    # Keep all source labels and rests. Rhythm and guitar voicing stay model-directed.
    original = dict(info, structure=dict(info["structure"], rests=[]))
    render(original, dict(plan, edits=[]), control)
    save(
        done,
        dict(
            model=model,
            song=song,
            times=moments,
            feedback=notes,
            followup=followup,
            queries=recovered,
            comparison=check,
            chosen=chosen.parent.parent.name,
            finished=now(),
            final_sha256=hashlib.sha256(final.read_bytes()).hexdigest(),
        ),
    )


if __name__ == "__main__":
    with (HERE / "listen.lock").open("a") as file:
        fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        init()
        try:
            jobs = [
                (m, s)
                for s in SONGS
                for m in MODELS
                if (HERE / "draft" / m / f"{s}.json").exists()
            ]
            panel(soundcheck, jobs, 6)
        finally:
            report()
