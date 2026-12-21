import json
import wave
from pathlib import Path

import pytest

from evals.enums import DatasetSplit, ReferenceExclusion
from evals.guitarset import ingest_guitarset
from evals.manifest import load_manifest, prepare_job, read_reference
from evals.schemas import ChordReference, SourceCrop

RECORDING = "00_SS3-84-Bb_comp"
RATE = 1000
CROP = SourceCrop(start_frame=2000, end_frame=27000)


def chord(start, end, label):
    return {"time": start, "duration": end - start, "value": label, "confidence": None}


def write_pair(root: Path, recording=RECORDING):
    with wave.open(str(root / f"{recording}_mic.wav"), "wb") as audio:
        audio.setparams((1, 2, RATE, 0, "NONE", "not compressed"))
        audio.writeframes(b"\x00\x01" * 30000)
    jams = {
        "file_metadata": {"title": recording, "duration": 30.0},
        "annotations": [
            {"namespace": "chord", "data": [chord(0, 30, "C:maj")]},
            {
                "namespace": "chord",
                "data": [
                    chord(0, 5, "A#:maj/1"),
                    chord(5, 10, "X"),
                    chord(11, 15, "N"),
                    chord(15, 30, "F:maj(#11)/5"),
                ],
            },
        ],
    }
    (root / f"{recording}.jams").write_text(json.dumps(jams))
    return jams


def test_ingest_performed_chords_clips_both_edges_and_keeps_unknown(tmp_path):
    write_pair(tmp_path)
    manifest = ingest_guitarset(tmp_path, RECORDING, CROP, DatasetSplit.DEVELOPMENT)
    assert manifest == load_manifest(tmp_path)
    case = manifest.cases[0]
    assert case.recording_id == RECORDING
    assert case.group_id == "SS3"
    assert case.source_path == f"{RECORDING}_mic.wav"
    job, clip = prepare_job(tmp_path, case)
    assert job.duration_s == 25
    assert RECORDING.encode() not in clip
    reference = read_reference(tmp_path, case.references[0], job)
    assert isinstance(reference, ChordReference)
    assert [(e.start, e.end, e.chord) for e in reference.events] == [
        (0, 3, "A#:maj/1"),
        (9, 13, "N"),
        (13, 25, "F:maj(#11)/5"),
    ]
    assert [(e.start, e.end, e.reason) for e in reference.unscored] == [
        (3, 8, ReferenceExclusion.UNKNOWN),
        (8, 9, ReferenceExclusion.UNKNOWN),
    ]
    assert (
        ingest_guitarset(tmp_path, RECORDING, CROP, DatasetSplit.DEVELOPMENT)
        == manifest
    )


@pytest.mark.parametrize(
    "change, message",
    [
        ("title", "title"),
        ("duration", "duration"),
        ("tracks", "tracks"),
        ("overlap", "overlap"),
        ("outside", "exceed"),
        ("unknown", "no scored"),
    ],
)
def test_reject_misaligned_or_unusable_annotations(tmp_path, change, message):
    jams = write_pair(tmp_path)
    if change == "title":
        jams["file_metadata"]["title"] = "another-recording"
    elif change == "duration":
        jams["file_metadata"]["duration"] = 29.0
    elif change == "tracks":
        jams["annotations"].pop()
    elif change == "overlap":
        jams["annotations"][1]["data"][1]["time"] = 4
    elif change == "outside":
        jams["annotations"][1]["data"][-1]["duration"] = 25
    else:
        jams["annotations"][1]["data"] = [chord(0, 30, "X")]
    (tmp_path / f"{RECORDING}.jams").write_text(json.dumps(jams))
    with pytest.raises(ValueError, match=message):
        ingest_guitarset(tmp_path, RECORDING, CROP, DatasetSplit.DEVELOPMENT)
    assert not (tmp_path / "manifest.json").exists()


@pytest.mark.parametrize("recording", ["04_BN3-154-E_comp", "04_Jazz1-200-B_comp"])
def test_known_timing_problem_rejected(tmp_path, recording):
    with pytest.raises(ValueError, match="known GuitarSet annotation timing error"):
        ingest_guitarset(tmp_path, recording, CROP, DatasetSplit.DEVELOPMENT)


def test_grouping_prevents_split_leakage_across_players_and_tempo(tmp_path):
    write_pair(tmp_path)
    manifest = ingest_guitarset(tmp_path, RECORDING, CROP, DatasetSplit.DEVELOPMENT)
    alternate = "05_SS3-98-C_solo"
    write_pair(tmp_path, alternate)
    with pytest.raises(ValueError, match="cross-split group leakage"):
        ingest_guitarset(tmp_path, alternate, CROP, DatasetSplit.HELD_OUT)
    assert load_manifest(tmp_path) == manifest


def test_append_new_crop_preserves_existing_case_ids(tmp_path):
    write_pair(tmp_path)
    original = ingest_guitarset(tmp_path, RECORDING, CROP, DatasetSplit.DEVELOPMENT)
    other_crop = SourceCrop(start_frame=3000, end_frame=28000)
    updated = ingest_guitarset(
        tmp_path, RECORDING, other_crop, DatasetSplit.DEVELOPMENT
    )
    assert updated == load_manifest(tmp_path)
    assert updated.cases[0] == original.cases[0]
    assert updated.cases[1].crop == other_crop
    assert updated.manifest_version != original.manifest_version
