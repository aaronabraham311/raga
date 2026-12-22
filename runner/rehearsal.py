import json
from collections.abc import Callable

from runner.convergence import progress
from runner.listening_batch import execute_batch
from runner.listening_tools import TOOLS
from runner.musical_feedback import assess
from runner.parsers import parse_prediction, parse_review_action, parse_revision
from runner.relisten import evidence
from runner.revision import _pairs
from runner.schemas import TranscriptionJob


def rehearse(
    job: TranscriptionJob,
    wav: bytes,
    draft: list[dict],
    sparse: list[dict],
    *,
    native: bool,
    ask: Callable[[str, bytes | None], str],
    consult: Callable[[str, bytes], str],
    overlay: Callable[[bytes, list[dict]], bytes],
    voicing: Callable[[str], object],
    checkpoint: Callable[[dict], None],
    light: bool = False,
) -> list[dict]:
    """Keep each playable revision even if an advisor runs out of budget."""
    parse_prediction(job, json.dumps(dict(v=1, task="chords", events=draft)))
    for label in {event["chord"] for event in draft}:
        voicing(label)
    acoustic_summary = ""
    recent_evidence: list[str] = []
    if light:
        mode = (
            "Audio first. Replay any passage, optionally at speed 0.5 to 1."
            if native
            else "You get measurements. Use consult with a question for a second ear or ab for an audio comparison report."
        )
        instructions = f"""Help a guitarist play along to these {job.duration_s:.5f}s. Trust the music. Hear the pulse, recurring phrases and sustained harmony under moving notes. Fix wrong chords, major/minor and change times. Keep what works. {mode}
Choose your own process. Reply in JSON only. Finish when satisfied with {{"tool":"submit"}} optionally adding "edits":[[start,end,"Am"]] or full "chart":[[0,"C"],[2,"Am"]] in concert pitch, seconds, N for silence.
If useful, ask {{"tool":"listen","start":0,"end":2}} or use ab (first vs current guide on source, or clean vs guide if unchanged), mix, consult, pitch, bass, beats, compare, spectrum or feedback. For several checks or to audition edits use {{"tool":"review","checks":[...],"edits":[...]}}. One playback per message. Optional "heard" saves a short musical note."""
        opening = "Independent estimate " + _pairs(sparse)
        if not native:
            acoustic_summary = evidence(wav, draft)
    else:
        mode = (
            "You hear the source first. Request any replays you need. One audio attachment (listen or mix) per batch, plus any measurements."
            if native
            else "You receive measurements. Ask an independent audio listener via consult or mix as often as useful."
        )
        instructions = f"""Improve the working guitar chart for this {job.duration_s:.5f}s clip in concert pitch. Prioritize correct major/minor chords and accurate change times. Test promising alternatives against sustained harmony and repeated phrases. Passing notes and overtones can mislead. Save supported corrections as you go. Keep good chords intact.
{mode}
Return one JSON object per turn without commentary or chain of thought. Examples are fictional.
{{"tool":"review","edits":[[1,2.5,"Am"]],"heard":"A and C sustained","checks":[{{"tool":"bass","start":1,"end":3}},{{"tool":"pitch","start":1,"end":3}}]}}
Edits overwrite ordered nonoverlapping [start,end,chord] intervals in seconds. Instead of edits use "keep":true or replace the entire "chart":[[0,"C"],[1,"Am"]] with increasing starts from 0, no end marker, N for silence. Checks run on the saved chart. Batch independent checks together. Optional heard records a short musical observation for later.
{TOOLS} Compare accepts up to 6 candidates.
{{"tool":"mix","start":0,"end":3}} auditions the working chart as a synthetic guitar with the source. {{"tool":"consult","start":0,"end":3,"question":"Which third is sustained?"}} asks a listener about the clean source. Use absolute clip seconds throughout.
Finish with {{"tool":"submit"}} or include final edits or chart. No turn or replay quota. If the remaining checks are unlikely to change your answer, submit. When stable, continue only for a concrete unresolved musical question.
Acoustic fit is a fallible signal heuristic, not correctness. Verify possible issues independently. Never optimize fit alone.
Initial draft {_pairs(draft)}
Independent detector {_pairs(sparse)}"""
        if not native:
            instructions += "\n" + evidence(wav, draft)
    history, actions, notes = [draft], [], []
    feedback = assess(wav, draft)
    scores = [feedback["score"]]
    state: dict = progress(history, scores, actions)
    attachment = wav if native else None
    observation = "Source recording attached." if native else ""
    unchanged = 0
    turn = 0
    while True:
        turn += 1
        if light:
            prompt = "\n".join(
                filter(
                    None,
                    [
                        instructions,
                        opening if not actions else "",
                        acoustic_summary,
                        "Current chart " + _pairs(history[-1]),
                        *notes[-6:],
                        *recent_evidence[-3:-1],
                        observation,
                        "Audio attached." if attachment else "",
                        "Recent checks left the chart stable or oscillating."
                        if state["stalled"]
                        else "",
                    ],
                )
            )
        else:
            prompt = "\n".join(
                [
                    instructions,
                    f"Turn {turn}. Working chart " + _pairs(history[-1]),
                    f"Acoustic fit {scores[-1]:.4f} (initial {scores[0]:.4f}, previous {scores[max(0, len(scores) - 2)]:.4f}).",
                    *feedback["issues"],
                    f"{unchanged} consecutive turns without a material change. "
                    + state["message"],
                    "Recent notes and checks:",
                    *notes[-6:],
                    "Last observations:",
                    observation,
                    "Audio attached." if attachment else "No new audio attached.",
                ]
            )
        reply = ask(prompt, attachment)
        attachment = None
        action = {}
        checks = []
        submitted = False
        events = history[-1]
        try:
            action = parse_review_action(reply, flexible=light)
            candidate = parse_revision(job, events, action, native=native)
            if candidate != events:
                for label in {event["chord"] for event in candidate}:
                    voicing(label)
                feedback = assess(wav, candidate)
            events = candidate
            checks = action.get("checks", [])
            submitted = action["tool"] == "submit"
            observation = "Submitted" if submitted else "Saved"
        except (ValueError, TypeError, KeyError, IndexError, OverflowError) as exc:
            observation = f"Invalid command. Chart unchanged. {str(exc)[:240]}"
            # Invalid commands consume a model call but give no evidence of
            # convergence. Keep them out of the history used by progress().
            state = dict(
                state,
                stalled=False,
                changed_seconds=0.0,
                repeat_queries=0,
                message="Correct the invalid request or submit the saved chart.",
            )
            checkpoint(
                dict(
                    action=action,
                    events=events,
                    feedback=feedback,
                    progress=state,
                    submitted=False,
                    observation=observation,
                )
            )
            continue
        history.append(events)
        actions.append(checks)
        scores.append(feedback["score"])
        state = progress(history, scores, actions)
        step = dict(
            action=action,
            events=events,
            feedback=feedback,
            progress=state,
            submitted=submitted,
        )
        if checks:
            digest = ", ".join(
                f"{c['tool']} {c.get('start', 0)}–{c.get('end', job.duration_s)}"
                for c in checks
            )
            notes.append(f"{turn}. {digest[:450]} {str(action.get('heard', ''))[:320]}")
            try:
                results = execute_batch(
                    wav,
                    events,
                    checks,
                    native=native,
                    overlay=overlay,
                    consult=consult,
                    original=draft if light else None,
                    feedback=feedback if light else None,
                )
            except Exception:
                checkpoint(dict(**step, observation="Checks interrupted"))
                raise
            observation = "\n".join(
                f"{check['tool']}: {note}"
                for check, (note, _) in zip(checks, results, strict=True)
            )
            if light:
                # Keep short excerpts of previous evidence. The latest observation
                # is sent intact and each original recording can be replayed.
                extracts = []
                for check, (note, _) in zip(checks, results, strict=True):
                    if note.startswith("Second ear:"):
                        extracts.append(note[:420])
                    elif "Harmonic change candidates" in note:
                        extracts.append(note.splitlines()[-1][:220])
                    elif check["tool"] in {"spectrum", "bass", "compare"}:
                        extracts.append(note[:250])
                recent_evidence.append(
                    f"Earlier check {turn} (excerpt) " + " ".join(extracts)[:480]
                    if extracts
                    else ""
                )
            attachment = next(
                (audio for _, audio in results if audio is not None), None
            )
            if events == history[-2] and all(
                note.startswith(
                    (
                        "Invalid command.",
                        "Local listening tool failed",
                        "Advisor tool failed",
                    )
                )
                for note, _ in results
            ):
                history.pop()
                scores.pop()
                actions.pop()
                state = dict(
                    state,
                    stalled=False,
                    repeat_queries=0,
                    message="No measurement returned. Check the tool arguments.",
                )
                checkpoint(dict(**step, observation=observation) | {"progress": state})
                continue
        unchanged = unchanged + 1 if state["changed_seconds"] <= 0.15 else 0
        checkpoint(dict(**step, observation=observation))
        if submitted:
            return events
