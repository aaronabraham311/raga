from pydantic import TypeAdapter

from runner.schemas import (
    ChordPrediction,
    CompletedResult,
    Prediction,
    TranscriptionJob,
    TranscriptionResult,
)

_prediction_adapter = TypeAdapter[Prediction](Prediction)
_result_adapter = TypeAdapter[TranscriptionResult](TranscriptionResult)


def validate_prediction(job: TranscriptionJob, prediction: Prediction) -> None:
    if prediction.task != job.task:
        raise ValueError("prediction task does not match job task")
    if prediction.events and prediction.events[-1].end > job.duration_s:
        raise ValueError("event end exceeds clip duration")
    if isinstance(prediction, ChordPrediction):
        if prediction.events[-1].end != job.duration_s:
            raise ValueError(
                "chord events must cover the entire clip; use N for silence"
            )


def parse_prediction(job: TranscriptionJob, raw_json: str | bytes) -> Prediction:
    prediction = _prediction_adapter.validate_json(raw_json, strict=True)
    validate_prediction(job, prediction)
    return prediction


def parse_result(job: TranscriptionJob, raw_json: str | bytes) -> TranscriptionResult:
    result = _result_adapter.validate_json(raw_json, strict=True)
    if result.id != job.id:
        raise ValueError("result ID does not match job ID")
    if isinstance(result, CompletedResult):
        validate_prediction(job, result.prediction)
    return result
