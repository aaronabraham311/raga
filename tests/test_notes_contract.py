import json

import pytest

from evals.parsers import parse_reference
from evals.schemas import NoteReferenceEvent, NotesReference
from runner.enums import TranscriptionTask
from runner.parsers import parse_prediction, parse_result
from runner.schemas import CompletedResult, NotesPrediction, TranscriptionJob


def job():
    return TranscriptionJob(
        v=1, id="notes", task=TranscriptionTask.NOTES, duration_s=10.0
    )


def prediction(events):
    return json.dumps({"v": 1, "task": "notes", "events": events})


def test_polyphony_fractional_pitch_and_stable_multiplicity():
    events = [
        {"start": 0.6, "end": 1.1, "midi": 60.1},
        {"start": 0.2, "end": 0.7, "midi": 64.0},
        {"start": 0.2, "end": 0.9, "midi": 60.1},
        {"start": 0.2, "end": 0.9, "midi": 60.1},
    ]
    result = parse_prediction(job(), prediction(events))
    assert isinstance(result, NotesPrediction)
    assert [event.midi for event in result.events] == [60.1, 60.1, 64, 60.1]
    assert len(result.events) == 4
    completed = parse_result(
        job(),
        json.dumps(
            {
                "v": 1,
                "id": "notes",
                "status": "complete",
                "prediction": json.loads(prediction(events)),
            }
        ),
    )
    assert isinstance(completed, CompletedResult)
    assert completed.prediction == result


@pytest.mark.parametrize(
    "event",
    [
        {"start": -0.1, "end": 0.5, "midi": 60},
        {"start": 0.1, "end": 0.1, "midi": 60},
        {"start": 0.1, "end": 11, "midi": 60},
        {"start": 0.1, "end": 0.5, "midi": 128},
        {"start": 0.1, "end": float("nan"), "midi": 60},
        {"start": 0.1, "end": 0.5, "midi": float("inf")},
    ],
)
def test_invalid_note_is_not_hidden_by_final_event(event):
    with pytest.raises(ValueError):
        parse_prediction(job(), prediction([event, {"start": 1, "end": 2, "midi": 62}]))


def test_empty_notes_are_valid_but_melody_stays_monophonic():
    assert parse_prediction(job(), prediction([])).events == ()
    melody_job = job().model_copy(update={"task": TranscriptionTask.MELODY})
    with pytest.raises(ValueError, match="overlaps"):
        parse_prediction(
            melody_job,
            json.dumps(
                {
                    "v": 1,
                    "task": "melody",
                    "events": [
                        {"start": 0, "end": 1, "midi": 60},
                        {"start": 0, "end": 1, "midi": 64},
                    ],
                }
            ),
        )


def test_source_boundary_flags_are_validated():
    reference = NotesReference(
        v=1,
        task=TranscriptionTask.NOTES,
        crop_start_s=5.0,
        events=(
            NoteReferenceEvent(
                start=0.0,
                end=0.4,
                midi=60.2,
                source_start=4.7,
                source_end=5.4,
                track=0,
                source_index=0,
                onset_censored=True,
                offset_censored=False,
            ),
        ),
    )
    assert parse_reference(job(), reference.model_dump_json()) == reference
    changed = reference.model_dump(mode="json")
    changed["events"][0]["onset_censored"] = False
    with pytest.raises(ValueError, match="boundary flags"):
        parse_reference(job(), json.dumps(changed))
