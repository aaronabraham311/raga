import io
import json
import struct
import wave
from zipfile import ZipFile

import pytest

from evals.enums import PilotSystem
from evals.experiment_plan import validate_experiment
from evals.manifest import load_manifest, prepare_job, read_reference
from evals.parsers import parse_experiment_plan, parse_guitarset_notes
from evals.pilot_inputs import prepare_pilot
from evals.schemas import NotesReference
from runner.enums import TranscriptionTask

RECORDINGS = (
    "00_BN1-100-C_comp",
    "00_BN2-100-C_comp",
    "00_Funk1-100-C_comp",
    "00_Jazz1-100-C_comp",
    "00_Rock1-100-C_comp",
    "00_SS1-100-C_comp",
)


def jams(recording):
    return {
        "file_metadata": {"title": recording, "duration": 14.0},
        "annotations": [
            {
                "namespace": "chord",
                "data": [{"time": 0.0, "duration": 14.0, "value": "C:maj"}],
            },
            {
                "namespace": "chord",
                "data": [{"time": 0.0, "duration": 14.0, "value": "C:maj"}],
            },
            *(
                {
                    "namespace": "note_midi",
                    "data": [
                        {"time": 1.5, "duration": 1.0, "value": 60.1 + track},
                        {"time": 2.2, "duration": 1.5, "value": 60.1 + track},
                        {"time": 11.5, "duration": 1.0, "value": 60.1 + track},
                        {"time": 12.0, "duration": 0.3, "value": 60.1 + track},
                    ],
                }
                for track in range(6)
            ),
        ],
    }


def write_archives(root, *, identical_audio=False, missing_track=False):
    audio_path = root / "audio.zip"
    annotation_path = root / "annotations.zip"
    with (
        ZipFile(audio_path, "w") as audio,
        ZipFile(annotation_path, "w") as annotations,
    ):
        for i, recording in enumerate(RECORDINGS):
            stream = io.BytesIO()
            with wave.open(stream, "wb") as wav:
                wav.setparams((1, 2, 100, 0, "NONE", "not compressed"))
                wav.writeframes(
                    struct.pack("<h", 1 if identical_audio else i + 1) * 1400
                )
            annotation = jams(recording)
            if missing_track:
                annotation["annotations"].pop()
            audio.writestr(f"{recording}_mic.wav", stream.getvalue())
            annotations.writestr(f"{recording}.jams", json.dumps(annotation))
    return audio_path, annotation_path


def test_note_reference_preserves_sources_and_half_open_edges():
    annotation = jams(RECORDINGS[0])
    annotation["annotations"][2]["data"].extend(
        [
            {"time": 1.0, "duration": 1.0, "value": 50.0},
            {"time": 2.0, "duration": 0.1, "value": 51.0},
        ]
    )
    reference = parse_guitarset_notes(
        json.dumps(annotation).encode(), RECORDINGS[0], 14.0, 2.0, 10.0
    )
    assert len(reference.events) == 19
    carry = [event for event in reference.events if event.onset_censored]
    assert len(carry) == 6 and all(event.start == 0 for event in carry)
    tails = [event for event in reference.events if event.offset_censored]
    assert len(tails) == 6 and all(event.end == 10 for event in tails)
    assert any(
        event.source_start == 2 and not event.onset_censored
        for event in reference.events
    )
    assert not any(event.midi == 50 for event in reference.events)
    assert not any(event.source_start == 12 for event in reference.events)


def test_two_independent_preparations_have_identical_inputs_and_66_preview_ids(
    tmp_path,
):
    paths = write_archives(tmp_path)
    first = prepare_pilot(*paths, tmp_path / "first")
    second = prepare_pilot(*paths, tmp_path / "second")
    assert first.selected_recordings == second.selected_recordings
    assert len(first.selected_groups) == len(set(first.selected_groups)) == 6
    assert [output.id for output in first.outputs] == [
        output.id for output in second.outputs
    ]
    assert len(first.outputs) == len(set(output.id for output in first.outputs)) == 66
    assert sum(output.system == PilotSystem.MODEL for output in first.outputs) == 48
    assert (
        sum(output.system == PilotSystem.NOTE_BASELINE for output in first.outputs) == 6
    )
    assert not first.annotation_manually_reviewed and first.dispatched == 0
    for task in (TranscriptionTask.CHORDS, TranscriptionTask.NOTES):
        assert first.manifests[task].sha256 == second.manifests[task].sha256
        manifest = load_manifest(tmp_path / "first" / task.value)
        assert len(manifest.cases) == 6
        for case in manifest.cases:
            job, audio = prepare_job(tmp_path / "first" / task.value, case)
            assert job.duration_s == 10.0 and case.recording_id.encode() not in audio
            if task == TranscriptionTask.NOTES:
                assert isinstance(
                    read_reference(
                        tmp_path / "first" / task.value, case.references[0], job
                    ),
                    NotesReference,
                )
        for plan_path in (tmp_path / "first" / "plans").glob(f"*-{task}-*.json"):
            if plan_path.name.endswith("config.json"):
                continue
            plan = parse_experiment_plan(plan_path.read_bytes())
            validate_experiment(plan)
    with pytest.raises(FileExistsError):
        prepare_pilot(*paths, tmp_path / "first")


def test_known_history_never_becomes_an_untouched_reserve(tmp_path):
    paths = write_archives(tmp_path)
    prepare_pilot(*paths, tmp_path / "before")
    result = prepare_pilot(
        *paths,
        tmp_path / "after",
        history_manifests=(tmp_path / "before" / "chords" / "manifest.json",),
    )
    assert set(result.historical_groups) == set(result.selected_groups)
    assert not result.reserve_candidate_groups


@pytest.mark.parametrize(
    "change,match", [("duplicate", "duplicate PCM"), ("tracks", "six GuitarSet")]
)
def test_unusable_inputs_fail_before_a_successful_preview(tmp_path, change, match):
    paths = write_archives(
        tmp_path,
        identical_audio=change == "duplicate",
        missing_track=change == "tracks",
    )
    with pytest.raises(ValueError, match=match):
        prepare_pilot(*paths, tmp_path / "out")
    assert not (tmp_path / "out" / "preparation.json").exists()


def test_source_archives_are_not_extracted_by_untrusted_paths(tmp_path):
    paths = write_archives(tmp_path)
    with ZipFile(paths[1], "a") as archive:
        archive.writestr("../escape.jams", "{}")
    prepare_pilot(*paths, tmp_path / "out")
    assert not (tmp_path.parent / "escape.jams").exists()
