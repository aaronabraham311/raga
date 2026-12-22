import json
from collections.abc import Callable

from runner.listening_tools import TOOLS, inspect_clip
from runner.parsers import parse_chord_starts, parse_listening_action
from runner.relisten import evidence
from runner.revision import _pairs
from runner.schemas import TranscriptionJob


def explore(
    job: TranscriptionJob,
    wav: bytes,
    draft: list[dict],
    sparse: list[dict],
    *,
    native: bool,
    ask: Callable[[str, bytes | None], str],
    consult: Callable[[str, bytes], str],
    overlay: Callable[[bytes, list[dict]], bytes],
    checkpoint: Callable[[dict], None],
) -> list[dict]:
    """Let the listener direct its own reviews until submission or external budget stop."""
    mode = (
        "Ask to hear any passage again at any time. If useful, include a short heard field with an audible observation to retain it for later turns."
        if native
        else "You receive signal measurements, not native audio. Use consult for a human-like second ear on any passage. You can ask follow-ups."
    )
    instructions = f"""You are in charge of a music transcription session. Improve this concert chord draft over the entire {job.duration_s:.5f}s clip. Maximize correct major/minor harmony and exact change times. You choose the strategy. Work through the hard parts, test alternatives, check repeated phrases and try your own ideas. You decide when to finish. There is no required number of turns or listens. Investigate before committing. Do not change a good chart just for variety.
{mode}
Return ONE JSON command each turn. No commentary, markdown or chain of thought.
{TOOLS}
Additional commands:
{{"tool":"revise","chart":[[0,"C"],[2.1,"Dm"]]}} saves your full working chart for further review.
{{"tool":"mix","start":0,"end":3}} plays your working chart on a synthesized guitar with this part of the recording. It is a test, not evidence. A text listener gets a listening report from another model.
{{"tool":"consult","start":0,"end":3,"question":"Which bass and third are sustained?"}} asks an independent audio listener your specific question on the clean source. Use absolute clip times.
{{"tool":"submit","chart":[[0,"C"],[2.1,"Dm"]]}} finishes. Omit chart to submit your saved version. Use increasing start seconds, begin at 0, no end marker, N for silence. Examples above are fictional.
Independent local model {_pairs(sparse)}
Original draft {_pairs(draft)}
"""
    if not native:
        instructions += evidence(wav, draft) + "\n"
    events = draft
    history = []
    attachment = wav if native else None
    while True:
        prompt = (
            instructions
            + (
                "\nAudio attached: original recording."
                if native and not history
                else "\nAudio attached: requested passage described in the last observation."
                if attachment is not None
                else "\nNo new audio is attached on this turn."
            )
            + "\nWorking chart "
            + _pairs(events)
            + "\nPrior commands and observations\n"
            + "\n".join(history)
        )
        reply = ask(prompt, attachment)
        attachment = None
        action = {}
        done = False
        try:
            action = parse_listening_action(reply)
            tool = action["tool"]
            if tool in {"submit", "revise"}:
                if "chart" in action or tool == "revise":
                    events = parse_chord_starts(job, action.get("chart", []))
                done = tool == "submit"
                note = (
                    "Submitted"
                    if done
                    else "Saved. You can now audition it or continue investigating."
                )
            elif tool in {"mix", "consult"}:
                mixed = tool == "mix"
                source = overlay(wav, events) if mixed else wav
                start = action.get("start", 0)
                end = action.get("end", job.duration_s)
                description, part = inspect_clip(
                    source,
                    events,
                    dict(tool="listen", start=start, end=end),
                    audio=True,
                )
                if part is None:
                    raise ValueError("No valid audio returned for this interval")
                if mixed and native:
                    note = "Synthetic mix. " + description
                    attachment = part
                else:
                    question = (
                        "Listen for clashes between this recording and a synthetic guide from the proposed chart. Name any likely errors."
                        if mixed
                        else str(
                            action.get("question", "Check chords and change times.")
                        )
                    )
                    request = f"This is seconds {start} to {end} of a longer recording. Report absolute times from its start. {question} Reply with concise measured musical observations only. Do not invent details."
                    if mixed:
                        request += " Guide chart " + _pairs(events)
                    note = "Second ear: " + consult(request, part)
            else:
                note, attachment = inspect_clip(wav, events, action, audio=native)
        except (TypeError, ValueError, KeyError, OverflowError, IndexError) as exc:
            note = f"Invalid command. {str(exc)[:230]}. Please correct it or use another tool."
        checkpoint(dict(action=action, observation=note, events=events, submitted=done))
        if done:
            return events
        history.append(json.dumps(action, separators=(",", ":")) + " → " + note)
