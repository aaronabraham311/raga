from evals.refinement.enums import TargetKind
from evals.refinement.parsers import Clip
from evals.refinement.schemas import Target, Window
from evals.refinement.scoring import grade
from evals.schemas import NotesReference
from evals.scorers.chords import ChordScore
from runner.schemas import NotesPrediction


def locate(clip: Clip) -> Target | None:
    draft = clip.packet.draft
    score = grade(clip, draft)
    if isinstance(score, ChordScore):
        if not score.errors:
            return None
        error = max(score.errors, key=lambda e: e.end - e.start)
        return Target(
            kind=TargetKind.TRIAD_DISAGREEMENT,
            window=window_at((error.start + error.end) / 2, clip.job.duration_s),
        )
    if not isinstance(clip.reference, NotesReference) or not isinstance(
        draft, NotesPrediction
    ):
        raise ValueError("expected note pair")
    assignment = score.primary
    missed = set(assignment.scored_reference_indices) - {
        m.reference_index for m in assignment.matches
    }
    if missed:
        onset = min(clip.reference.events[i].start for i in missed)
        return Target(
            kind=TargetKind.MISSED_ONSET, window=window_at(onset, clip.job.duration_s)
        )
    excluded = set(assignment.ignored_prediction_indices) | {
        m.prediction_index for m in assignment.matches + assignment.explained
    }
    extra = [e.start for i, e in enumerate(draft.events) if i not in excluded]
    if extra:
        return Target(
            kind=TargetKind.EXTRA_ONSET,
            window=window_at(min(extra), clip.job.duration_s),
        )
    return None


def window_at(time: float, duration: float) -> Window:
    start = max(0.0, min(float(round(time)) - 1, duration - 2))
    return Window(start=start, end=min(duration, start + 2))
