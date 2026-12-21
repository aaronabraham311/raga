import json

import pytest
from pydantic import TypeAdapter, ValidationError

from runner.enums import ErrorCode, ResultStatus, TranscriptionTask
from runner.parsers import parse_prediction, parse_result
from runner.schemas import (
    ChordPrediction,
    CompletedResult,
    FailedResult,
    MelodyPrediction,
    Prediction,
    TranscriptionJob,
    TranscriptionResult,
)

JOB = {"v": 1, "id": "j07", "task": TranscriptionTask.CHORDS, "duration_s": 3}
CHORDS = [
    {"start": 0, "end": 1.5, "chord": "D"},
    {"start": 1.5, "end": 2.5, "chord": "Am"},
    {"start": 2.5, "end": 3, "chord": "N"},
]
MELODY = [
    {"start": 0.2, "end": 0.8, "midi": 69},
    {"start": 1.2, "end": 2.0, "midi": 72},
]


@pytest.mark.parametrize(
    "task,events",
    [(TranscriptionTask.CHORDS, CHORDS), (TranscriptionTask.MELODY, MELODY)],
)
def test_job_and_prediction_round_trip(tmp_path, task, events):
    job_path = tmp_path / "request.json"
    prediction_path = tmp_path / "prediction.json"
    result_path = tmp_path / "result.json"
    job_path.write_text(json.dumps(JOB | {"task": task}), encoding="utf-8")
    prediction_path.write_text(
        json.dumps({"v": 1, "task": task, "events": events}), encoding="utf-8"
    )

    job = TranscriptionJob.model_validate_json(job_path.read_bytes())
    assert job.task is task
    assert TranscriptionJob.model_validate_json(job.model_dump_json()) == job
    prediction = parse_prediction(job, prediction_path.read_bytes())
    assert prediction.task is task
    assert parse_prediction(job, prediction.model_dump_json()) == prediction
    assert prediction.model_dump(mode="json")["events"] == events

    result = CompletedResult(
        v=1, id=job.id, status=ResultStatus.COMPLETE, prediction=prediction
    )
    result_path.write_text(result.model_dump_json(), encoding="utf-8")
    assert parse_result(job, result_path.read_bytes()) == result


def test_explicit_failure_round_trip(tmp_path):
    job = TranscriptionJob.model_validate(JOB)
    failure = {
        "v": 1,
        "id": job.id,
        "status": "failed",
        "error": {"code": "timeout", "message": "Execution timed out."},
    }
    result = parse_result(job, json.dumps(failure))
    assert isinstance(result, FailedResult)
    assert result.status is ResultStatus.FAILED
    assert result.error.code is ErrorCode.TIMEOUT
    assert json.loads(result.model_dump_json()) == failure
    path = tmp_path / "result.json"
    path.write_text(result.model_dump_json(), encoding="utf-8")
    assert parse_result(job, path.read_bytes()) == result


def test_silent_clip_has_valid_successful_predictions():
    job = TranscriptionJob.model_validate(JOB)
    chords = parse_prediction(
        job,
        '{"v":1,"task":"chords","events":[{"start":0,"end":3,"chord":"N"}]}',
    )
    assert isinstance(chords, ChordPrediction)
    assert chords.events[0].chord == "N"
    melody_job = TranscriptionJob.model_validate(
        JOB | {"task": TranscriptionTask.MELODY}
    )
    melody = parse_prediction(melody_job, '{"v":1,"task":"melody","events":[]}')
    assert isinstance(melody, MelodyPrediction)
    assert melody.events == ()


def test_midi_boundaries_and_touching_notes():
    job = TranscriptionJob.model_validate(JOB | {"task": TranscriptionTask.MELODY})
    prediction = parse_prediction(
        job,
        json.dumps(
            {
                "v": 1,
                "task": "melody",
                "events": [
                    {"start": 0, "end": 1.5, "midi": 0},
                    {"start": 1.5, "end": 3, "midi": 127},
                ],
            }
        ),
    )
    assert isinstance(prediction, MelodyPrediction)
    assert tuple(event.midi for event in prediction.events) == (0, 127)


@pytest.mark.parametrize(
    "events",
    [
        [],
        [CHORDS[0] | {"start": 0.1}, *CHORDS[1:]],
        [CHORDS[0], CHORDS[1] | {"start": 1.4}, CHORDS[2]],
        [CHORDS[0], CHORDS[1] | {"start": 1.6}, CHORDS[2]],
        [CHORDS[1], CHORDS[0], CHORDS[2]],
        CHORDS[:-1],
        [*CHORDS[:-1], CHORDS[-1] | {"end": 3.1}],
        [CHORDS[0] | {"start": -0.1}, *CHORDS[1:]],
        [CHORDS[0] | {"end": 0}, *CHORDS[1:]],
        [CHORDS[0] | {"chord": ""}, *CHORDS[1:]],
        [CHORDS[0] | {"start": "0"}, *CHORDS[1:]],
        [CHORDS[0] | {"start": False}, *CHORDS[1:]],
        [CHORDS[0] | {"end": float("nan")}, *CHORDS[1:]],
    ],
)
def test_reject_invalid_chords(events):
    job = TranscriptionJob.model_validate(JOB)
    with pytest.raises(ValueError):
        parse_prediction(job, json.dumps({"v": 1, "task": "chords", "events": events}))


@pytest.mark.parametrize(
    "events",
    [
        [MELODY[0] | {"midi": -1}],
        [MELODY[0] | {"midi": 128}],
        [MELODY[0] | {"midi": 60.5}],
        [MELODY[0] | {"midi": 60.0}],
        [MELODY[0] | {"midi": "60"}],
        [MELODY[0] | {"midi": True}],
        [MELODY[0] | {"midi": None}],
        [MELODY[0], MELODY[1] | {"start": 0.5}],
        list(reversed(MELODY)),
        [MELODY[0] | {"start": -1}],
        [MELODY[0] | {"end": 0.1}],
        [MELODY[0] | {"end": 3.1}],
        [MELODY[0] | {"end": float("inf")}],
    ],
)
def test_reject_invalid_melody(events):
    job = TranscriptionJob.model_validate(JOB | {"task": TranscriptionTask.MELODY})
    with pytest.raises(ValueError):
        parse_prediction(job, json.dumps({"v": 1, "task": "melody", "events": events}))


@pytest.mark.parametrize(
    "changes",
    [
        {"v": 2},
        {"v": True},
        {"v": 1.0},
        {"v": "1"},
        {"duration_s": 0},
        {"duration_s": -1},
        {"duration_s": float("inf")},
        {"duration_s": "3.0"},
        {"duration_s": True},
        {"id": "../song.wav"},
        {"task": "tabs"},
        {"mode": "tools"},
        {"source_offset": 30.0},
        {"reference": CHORDS},
    ],
)
def test_reject_invalid_job(changes):
    with pytest.raises(ValidationError):
        TranscriptionJob.model_validate_json(json.dumps(JOB | changes))


@pytest.mark.parametrize(
    "changes",
    [
        {"v": 2},
        {"v": True},
        {"v": 1.0},
        {"v": "1"},
        {"task": "melody", "events": MELODY},
        {"capo": 3},
        {"source_offset": 30.0},
        {"hidden_labels": CHORDS},
        {"events": [CHORDS[0] | {"shape": [0, 0, 0, 2, 3, 2]}, *CHORDS[1:]]},
    ],
)
def test_reject_incompatible_or_private_prediction_fields(changes):
    job = TranscriptionJob.model_validate(JOB)
    with pytest.raises(ValueError):
        parse_prediction(
            job, json.dumps({"v": 1, "task": "chords", "events": CHORDS} | changes)
        )


@pytest.mark.parametrize("raw", ["{", "[]", '{"task":"chords","events":[]}'])
def test_reject_malformed_or_incomplete_submission(raw):
    job = TranscriptionJob.model_validate(JOB)
    with pytest.raises(ValidationError):
        parse_prediction(job, raw)


def test_reject_mismatched_or_invalid_archived_results():
    job = TranscriptionJob.model_validate(JOB)
    prediction = {"v": 1, "task": "chords", "events": CHORDS}
    result = {"v": 1, "id": job.id, "status": "complete", "prediction": prediction}
    with pytest.raises(ValueError, match="result ID"):
        parse_result(job, json.dumps(result | {"id": "another-job"}))
    truncated = prediction | {"events": CHORDS[:-1]}
    with pytest.raises(ValueError, match="entire clip"):
        parse_result(job, json.dumps(result | {"prediction": truncated}))
    with pytest.raises(ValidationError):
        parse_result(job, json.dumps(result | {"status": "failed"}))


def test_json_schema_discriminators_use_enum_values():
    prediction_schema = TypeAdapter(Prediction).json_schema()
    result_schema = TypeAdapter(TranscriptionResult).json_schema()
    assert set(prediction_schema["discriminator"]["mapping"]) == {
        task.value for task in TranscriptionTask
    }
    assert set(result_schema["discriminator"]["mapping"]) == {
        status.value for status in ResultStatus
    }
