from bisect import bisect_right
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from statistics import mean, median

from evals.schemas import UnscoredSpan
from runner.schemas import TimedEvent

TIME_EPSILON_S = 1e-9


@dataclass(frozen=True)
class AlignedSpan[R: TimedEvent, P: TimedEvent]:
    start: float
    end: float
    reference: R | None
    prediction: P | None

    @property
    def duration(self) -> float:
        return self.end - self.start


def aligned_spans[R: TimedEvent, P: TimedEvent](
    reference: Sequence[R],
    prediction: Sequence[P],
    unscored: Sequence[UnscoredSpan],
    duration_s: float,
) -> Iterator[AlignedSpan[R, P]]:
    def event_at[T: TimedEvent](
        events: Sequence[T], starts: list[float], time: float
    ) -> T | None:
        index = bisect_right(starts, time) - 1
        if index >= 0 and time < events[index].end:
            return events[index]
        return None

    boundaries = {0.0, duration_s}
    for timeline in (reference, prediction, unscored):
        previous_end = 0.0
        for event in timeline:
            if event.start < previous_end or event.end > duration_s:
                raise ValueError("invalid scoring timeline")
            boundaries.update((event.start, event.end))
            previous_end = event.end
    ref_starts = [event.start for event in reference]
    pred_starts = [event.start for event in prediction]
    mask_starts = [event.start for event in unscored]
    times = sorted(boundaries)
    for start, end in zip(times[:-1], times[1:], strict=True):
        if event_at(unscored, mask_starts, start) is None:
            yield AlignedSpan(
                start,
                end,
                event_at(reference, ref_starts, start),
                event_at(prediction, pred_starts, start),
            )


def detection_metrics(
    prefix: str, matched: int, reference_count: int, prediction_count: int
) -> dict[str, float]:
    metrics = {
        f"{prefix}_matches": float(matched),
        f"{prefix}_reference_count": float(reference_count),
        f"{prefix}_prediction_count": float(prediction_count),
    }
    if prediction_count:
        metrics[f"{prefix}_precision"] = matched / prediction_count
    elif reference_count:
        metrics[f"{prefix}_precision"] = 0.0
    if reference_count:
        metrics[f"{prefix}_recall"] = matched / reference_count
    elif prediction_count:
        metrics[f"{prefix}_recall"] = 0.0
    if reference_count + prediction_count:
        metrics[f"{prefix}_f1"] = 2 * matched / (reference_count + prediction_count)
    return metrics


def error_metrics(prefix: str, errors_s: Sequence[float]) -> dict[str, float]:
    if not errors_s:
        return {}
    return {
        f"{prefix}_mean_signed_error_ms": 1000 * mean(errors_s),
        f"{prefix}_mean_absolute_error_ms": 1000 * mean(map(abs, errors_s)),
        f"{prefix}_median_absolute_error_ms": 1000 * median(map(abs, errors_s)),
    }
