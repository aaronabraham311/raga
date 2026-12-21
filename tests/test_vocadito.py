import hashlib
import io
import math
import wave
from zipfile import ZipFile

import pytest

from evals import vocadito
from evals.enums import DatasetSplit
from evals.manifest import load_manifest, prepare_job, read_reference
from evals.parsers import parse_vocadito_reference
from evals.schemas import MelodyReference, SourceCrop
from runner.enums import TranscriptionTask

RATE = 44100
A1 = b"0.5,440,1\n2,445,0.5\n3,220,1.5\n"
A2 = b"0.6,441,0.8\n2.1,448,0.4\n3.1,225,1.4\n"


@pytest.fixture
def dataset(tmp_path, monkeypatch):
    wav_buffer = io.BytesIO()
    with wave.open(wav_buffer, "wb") as wav:
        wav.setparams((1, 2, RATE, 0, "NONE", "not compressed"))
        wav.writeframes(b"\x00\x01" * RATE * 5)
    archive_path = tmp_path / "vocadito.zip"
    with ZipFile(archive_path, "w") as archive:
        archive.writestr(
            "vocadito_metadata.csv", "track_id,singer_id\n1,S1\n2,S1\n3,S2\n"
        )
        for track_id in (1, 2, 3):
            # Distinct sources ensure leakage checks are based on the singer.
            wav = bytearray(wav_buffer.getvalue())
            wav[-1] = track_id
            archive.writestr(f"Audio/vocadito_{track_id}.wav", wav)
            archive.writestr(f"Annotations/Notes/vocadito_{track_id}_notesA1.csv", A1)
            archive.writestr(f"Annotations/Notes/vocadito_{track_id}_notesA2.csv", A2)
            archive.writestr(
                f"Annotations/Lyrics/vocadito_{track_id}_lyrics.txt", "private lyrics"
            )
    monkeypatch.setattr(
        vocadito, "ARCHIVE_MD5", hashlib.md5(archive_path.read_bytes()).hexdigest()
    )
    return tmp_path


def test_boundary_crop_pause_pitch_and_private_annotators(dataset):
    crop = SourceCrop(start_frame=RATE, end_frame=4 * RATE)
    manifest = vocadito.ingest_vocadito(dataset, {"S1"}, "1", crop)
    case = manifest.cases[0]
    assert case.group_id == "S1"
    assert case.split == DatasetSplit.DEVELOPMENT
    job, clip = prepare_job(dataset, case)
    assert job.task == TranscriptionTask.MELODY
    assert job.duration_s == 3
    assert set(job.model_dump()) == {"v", "id", "task", "duration_s"}
    assert b"vocadito" not in clip and b"private lyrics" not in clip
    assert [ref.id.split("-")[0] for ref in case.references] == ["A1", "A2"]
    a1, a2 = [read_reference(dataset, ref, job) for ref in case.references]
    assert isinstance(a1, MelodyReference) and isinstance(a2, MelodyReference)
    assert [(event.start, event.end) for event in a1.events] == [
        (0, 0.5),
        (1, 1.5),
        (2, 3),
    ]
    assert a1.events[0].midi == 69
    assert a1.events[1].midi == pytest.approx(69 + 12 * math.log2(445 / 440))
    assert a1.events[2].midi == 57
    assert a2.events[0].end == pytest.approx(0.4)
    assert a2.events[0].midi != a1.events[0].midi
    assert not a1.unscored and not a2.unscored
    assert load_manifest(dataset) == manifest
    assert vocadito.ingest_vocadito(dataset, {"S1"}, "1", crop) == manifest


def test_all_tracks_grouped_by_singer_and_idempotent(dataset):
    manifest = vocadito.ingest_vocadito(dataset, {"S1"})
    assert [(c.recording_id, c.split) for c in manifest.cases] == [
        ("1", DatasetSplit.DEVELOPMENT),
        ("2", DatasetSplit.DEVELOPMENT),
        ("3", DatasetSplit.HELD_OUT),
    ]
    assert all(
        c.crop.end_frame == 5 * RATE and len(c.references) == 2 for c in manifest.cases
    )
    assert vocadito.ingest_vocadito(dataset, {"S1"}) == manifest
    with pytest.raises(ValueError, match="different singer or split"):
        vocadito.ingest_vocadito(dataset, {"S2"})
    assert load_manifest(dataset) == manifest


def test_all_rest_crop_and_small_release_timing_discrepancies():
    assert not parse_vocadito_reference(A1, 5, 1.6, 0.3).events
    reference = parse_vocadito_reference(b"0,440,1.00002\n1,440,1.005\n", 2, 0, 2)
    assert [(n.start, n.end) for n in reference.events] == [(0, 1), (1, 2)]


@pytest.mark.parametrize(
    "raw", [b"0,440,1\n0.5,440,1\n", b"0,0,1\n", b"0,440,2.1\n", b"0,440\n", b""]
)
def test_reject_invalid_or_misaligned_notes(raw):
    with pytest.raises(ValueError):
        parse_vocadito_reference(raw, 2, 0, 2)


def test_reject_wrong_archive(dataset):
    with (dataset / "vocadito.zip").open("ab") as archive:
        archive.write(b"bad")
    with pytest.raises(ValueError, match="checksum"):
        vocadito.ingest_vocadito(dataset, {"S1"})
    assert not (dataset / "manifest.json").exists()
