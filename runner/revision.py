import io
import json
import wave
from collections.abc import Callable
from dataclasses import dataclass

import numpy as np

from runner.parsers import parse_prediction
from runner.relisten import evidence
from runner.schemas import TranscriptionJob


@dataclass(frozen=True)
class ListeningTurn:
    prompt: str
    audio: bytes


def _pairs(events):
    return json.dumps(
        [[round(e["start"], 4), e["chord"]] for e in events], separators=(",", ":")
    )


def review_turn(
    wav: bytes,
    draft: list[dict],
    sparse: list[dict],
    *,
    revised: list[dict] | None = None,
    playback: bytes | None = None,
    peer: list[dict] | None = None,
    critic: bool = False,
) -> ListeningTurn:
    """Build a revision from actual prior decisions, with no access to a score."""
    if (revised is None) != (playback is None) or (peer and revised is None):
        raise ValueError("Playback and the corresponding revision must travel together")
    with wave.open(io.BytesIO(wav)) as source:
        duration = source.getnframes() / source.getframerate()
    if playback is not None:
        with wave.open(io.BytesIO(playback)) as check:
            if check.getnframes() / check.getframerate() != duration:
                raise ValueError("A sound check must preserve the original duration")
    context = [
        f"Revise a guitar chord chart for this {duration:.5f} second recording. "
        "Use concert pitch. All positions are seconds from the start, possibly mid-bar.",
        "First chart " + _pairs(draft),
        "Independent local chord detector " + _pairs(sparse),
    ]
    if revised is None:
        context.append(
            (
                "Review another musician's draft as the second listener. "
                if critic
                else "This is your previous draft. Listen to the original again and revise it. "
            )
            + "Check the competing changes, especially when one chart sustains through "
            "a real attack. Find the pulse and repeated phrases. Resolve root and third "
            "from sustained pitches, allowing inversions, passing bass and vocal runs. "
            "Treat measurements as fallible. Fix missed chords, extra changes and drift."
        )
    else:
        context.append("Revision now playing " + _pairs(revised))
        if peer:
            context.append("Another listener's independent revision " + _pairs(peer))
        context.append(
            "Sound check. The recording now includes a soft synthetic guide playing "
            "your revision. Listen for clashes, missing changes, and early or late "
            "entries. The guide itself is NOT evidence for your chord. Audit every "
            "disagreement against the original unmixed measurements and repeated phrases. "
            "Keep good edits. Revert regressions or make new corrections where justified."
        )
    context.extend(
        [
            "Measurements on the original only",
            evidence(wav, revised if revised is not None else draft),
            'Return ONLY the complete corrected timeline as JSON [[0,"Dm"],[1.24,"G"]]. '
            "Use major or minor triads (C, Bb, F#m) or N for no harmony. Start at 0. "
            "Strictly increasing changes only, no end marker. Do not invent changes.",
        ]
    )
    return ListeningTurn("\n".join(context), wav if playback is None else playback)


def mix_guide(wav: bytes, guide: np.ndarray) -> bytes:
    """Mix a mono guide at the original sample rate and preserve the clip clock."""
    with wave.open(io.BytesIO(wav)) as source:
        rate, count = source.getframerate(), source.getnframes()
        if (
            not count
            or source.getsampwidth() != 2
            or guide.shape != (count,)
            or not np.isfinite(guide).all()
        ):
            raise ValueError("Expected PCM16 and a finite sample-aligned mono guide")
        song = (
            np.frombuffer(source.readframes(count), dtype="<i2")
            .reshape(count, source.getnchannels())
            .mean(axis=1)
        )
    rms = np.sqrt(np.mean(guide.astype(float) ** 2))
    if rms:
        song += guide * (0.45 * np.sqrt(np.mean(song**2)) / rms)
    song *= min(1.0, 31000 / max(1.0, np.max(np.abs(song))))
    out = io.BytesIO()
    with wave.open(out, "wb") as dest:
        dest.setparams((1, 2, rate, count, "NONE", "not compressed"))
        dest.writeframes(np.rint(song).astype("<i2").tobytes())
    return out.getvalue()


def iterate(
    job: TranscriptionJob,
    wav: bytes,
    draft: list[dict],
    sparse: list[dict],
    *,
    listen: Callable[[ListeningTurn], list[dict]],
    overlay: Callable[[bytes, list[dict]], bytes],
    critic: Callable[[ListeningTurn], list[dict]] | None = None,
    sound_checks: int = 1,
) -> list[list[dict]]:
    """Return each validated chart. Callers own model selection, billing and retries.

    Reuse the original recording for every mix. A critic can supply an independent
    counterproposal before each sound check. Stop when playback yields an earlier
    chart, so a repeated decision or an A/B cycle does not buy more model calls.
    """
    if sound_checks < 1:
        raise ValueError("At least one playback review is required")
    with wave.open(io.BytesIO(wav)) as source:
        if abs(source.getnframes() / source.getframerate() - job.duration_s) > 1e-7:
            raise ValueError("Recording and job have different durations")

    def checked(events: list[dict]) -> list[dict]:
        parse_prediction(job, json.dumps(dict(v=1, task="chords", events=events)))
        return events

    history = [checked(draft)]
    checked(sparse)
    history.append(checked(listen(review_turn(wav, draft, sparse))))
    for _ in range(sound_checks):
        current = history[-1]
        peer = None
        if critic is not None:
            peer = checked(critic(review_turn(wav, history[-2], sparse, critic=True)))
        turn = review_turn(
            wav,
            draft,
            sparse,
            revised=current,
            playback=overlay(wav, current),
            peer=peer,
        )
        updated = checked(listen(turn))
        repeated = updated in history
        history.append(updated)
        if repeated:
            break
    return history


def clean_audit(
    wav: bytes, earlier: list[dict], current: list[dict], sparse: list[dict]
) -> ListeningTurn:
    """Return from a playback review to the clean source, flagging disputed spans."""
    from itertools import pairwise

    times = sorted(
        {
            t
            for seq in (earlier, current)
            for event in seq
            for t in (event["start"], event["end"])
        }
    )
    changes = []
    for a, b in pairwise(times):
        old, new = [
            next(e["chord"] for e in seq if e["start"] <= a < e["end"])
            for seq in (earlier, current)
        ]
        if old != new:
            changes.append((a, b, old, new))
    focus = sorted(sorted(changes, key=lambda x: x[0] - x[1])[:8])
    intervals = (
        ", ".join(f"{a:.2f}-{b:.2f} {old} to {new}" for a, b, old, new in focus)
        or "none"
    )
    prompt = "\n".join(
        [
            f"Final audit for this {times[-1]:.5f} second recording. You hear the original again, without your synthesized guitar. "
            "Check whether your last edits overfit the guide. Keep the current chart unless the clean recording contradicts it. "
            "Check the pulse around each early or late change and the sustained third where quality differs. "
            "Do not turn single passing notes into extra chords.",
            "Current concert pitch chart after listening with the guide and a second musician's review "
            + _pairs(current),
            "Earlier clean-audio revision " + _pairs(earlier),
            "Longest changed intervals in seconds, earlier to current: " + intervals,
            "Local detector " + _pairs(sparse),
            evidence(wav, current),
            'Return only the complete chart as JSON [[0,"C"],[1.5,"Dm"]]. Major or minor triads or N for silence. '
            "Begin at 0. List increasing start times in seconds. No end marker.",
        ]
    )
    return ListeningTurn(prompt, wav)
