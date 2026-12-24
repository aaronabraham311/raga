from evals.refinement.enums import Arm, Decision
from evals.refinement.parsers import Clip
from evals.refinement.schemas import (
    ChordChanges,
    Comparison,
    Measurement,
    NoteChanges,
    Report,
    Review,
)
from evals.schemas import ChordReference, NotesReference
from evals.scorers.chords import ChordScore, score_chords
from evals.scorers.notes import score_notes
from evals.scorers.schemas import NotesScore
from runner.schemas import ChordPrediction, NotesPrediction


def grade(
    clip: Clip, prediction: ChordPrediction | NotesPrediction
) -> NotesScore | ChordScore:
    if isinstance(clip.reference, NotesReference) and isinstance(
        prediction, NotesPrediction
    ):
        return score_notes(clip.reference, prediction.events, clip.job.duration_s)
    if isinstance(clip.reference, ChordReference) and isinstance(
        prediction, ChordPrediction
    ):
        return score_chords(
            clip.reference, prediction, clip.job.duration_s, rich_harmony=False
        )
    raise ValueError("task mismatch")


def changes(
    before: NotesScore | ChordScore, after: NotesScore | ChordScore
) -> NoteChanges | ChordChanges:
    if isinstance(before, NotesScore) and isinstance(after, NotesScore):
        previous = {m.reference_index for m in before.primary.matches}
        current = {m.reference_index for m in after.primary.matches}
        return NoteChanges(
            recovered=tuple(sorted(current - previous)),
            lost=tuple(sorted(previous - current)),
        )
    if isinstance(before, ChordScore) and isinstance(after, ChordScore):
        overlap = sum(
            max(0.0, min(a.end, b.end) - max(a.start, b.start))
            for a in before.errors
            for b in after.errors
        )
        return ChordChanges(
            corrected_triad_s=max(
                0.0, sum(e.end - e.start for e in before.errors) - overlap
            ),
            introduced_triad_s=max(
                0.0, sum(e.end - e.start for e in after.errors) - overlap
            ),
        )
    raise ValueError("scores must cover the same task")


def difference(a: dict[str, float], b: dict[str, float]) -> dict[str, float]:
    return {k: v - b[k] for k, v in a.items() if k in b}


def compare(
    clip: Clip,
    reviews: dict[Arm, Review],
    measurement: Measurement,
    costs: dict[Arm, float],
) -> Report:
    original = grade(clip, clip.packet.draft)
    results = {}
    for arm, review in reviews.items():
        revised = grade(clip, review.prediction)
        cost = costs.get(arm)
        delta = difference(revised.metrics, original.metrics)
        results[arm] = Comparison(
            standalone_usd=cost,
            gain_per_usd={
                k: v / cost
                for k, v in delta.items()
                if k.endswith(("_accuracy", "_f1"))
            }
            if cost
            else {},
            metrics=revised.metrics,
            changes=changes(original, revised),
            change_from_draft=delta,
            failure_as_zero={
                k: 0.0 if review.decision == Decision.INVALID else v
                for k, v in revised.metrics.items()
                if k.endswith(("_accuracy", "_f1"))
            },
            decision=review.decision,
        )
    return Report(
        id=clip.job.id,
        task=clip.job.task,
        draft=original.metrics,
        reviews=results,
        refocus_minus_review=difference(
            results[Arm.REFOCUS].metrics, results[Arm.REVIEW].metrics
        ),
        measurement_error=measurement.error,
    )
