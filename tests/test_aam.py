import hashlib
import io
import wave
from zipfile import ZipFile

import pytest

from evals import aam
from evals.enums import DatasetSplit, ReferenceExclusion
from evals.manifest import load_manifest, prepare_job, read_reference
from evals.parsers import parse_aam_reference
from evals.schemas import ChordReference, SourceCrop

BEATS = b"""@RELATION 'Beat information of 0001'

@ATTRIBUTE 'Start time in seconds' NUMERIC
@ATTRIBUTE 'Bar count' NUMERIC
@ATTRIBUTE 'Quarter count' NUMERIC
@ATTRIBUTE 'Chord name' STRING

0.0,1,1,'Cmaj'
1.0,1,2,'Cmaj'
2.0,1,3,'Dmin'
3.0,1,4,'Dmin'
4.0,1,1,'N.C.'
4.5,1,2,'N.C.'
5.0,1,3,'F#maj'
5.5,1,4,'F#maj'
"""
SEGMENTS = b"""@RELATION 'Segment information of 0001'

@ATTRIBUTE 'Start time in seconds' NUMERIC
@ATTRIBUTE 'Mark' STRING
@ATTRIBUTE 'Tempo' NUMERIC
@ATTRIBUTE 'Key' STRING
@ATTRIBUTE 'Instruments' STRING
@ATTRIBUTE 'Generator' STRING

@DATA
0.0,'A',60,'Cmaj','[Piano,Bass]','[ChordPadsRanged,BassLine]'
4.0,'B',120,'Dmaj','[Piano,Bass]','[ChordPadsRanged,BassLine]'
6.0,'end',0,'','[]','[]'
"""
RATE = 1000
DURATION = 8.721
CROP = SourceCrop(start_frame=1500, end_frame=5500)


def fixture_wav():
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav:
        wav.setparams((1, 2, RATE, 0, "NONE", "not compressed"))
        wav.writeframes(b"\x01\x00" * round(DURATION * RATE))
    return buffer.getvalue()


def create_archive(root, monkeypatch, *, beats=BEATS, segments=SEGMENTS, extra=False):
    archive_path = root / "tinyAAM.zip"
    with ZipFile(archive_path, "w") as archive:
        archive.writestr("audio-mixes-mp3/0001_mix.mp3", b"mix")
        archive.writestr("annotations/0001_beatinfo.arff", beats)
        archive.writestr("annotations/0001_segments.arff", segments)
        archive.writestr("audio-multitracks-mp3/0001_Piano.mp3", b"private stem")
        archive.writestr("midis/0001_Piano.mid", b"private midi")
        if extra:
            archive.writestr("audio-mixes-mp3/0002_mix.mp3", b"missing annotations")
            archive.writestr("audio-mixes-mp3/0003_mix.mp3", b"mix")
            archive.writestr("annotations/0003_beatinfo.arff", beats)
            archive.writestr("annotations/0003_segments.arff", segments)
    monkeypatch.setattr(
        aam, "ARCHIVE_MD5", hashlib.md5(archive_path.read_bytes()).hexdigest()
    )

    def decode(data, _library):
        assert data == b"mix"
        return fixture_wav()

    monkeypatch.setattr(aam, "_decode_mix", decode)


def test_ingest_correct_mix_and_crop(tmp_path, monkeypatch):
    create_archive(tmp_path, monkeypatch)
    manifest = aam.ingest_aam(tmp_path, "0001", CROP, DatasetSplit.DEVELOPMENT)
    assert manifest == load_manifest(tmp_path)
    assert manifest.release == aam.RELEASE
    case = manifest.cases[0]
    assert case.recording_id == case.group_id == "0001"
    assert case.source_path == "0001_mix.wav"
    job, clip = prepare_job(tmp_path, case)
    assert job.duration_s == 4
    assert job.id == case.id and job.id != case.recording_id
    assert b"private stem" not in clip and b"private midi" not in clip
    reference = read_reference(tmp_path, case.references[0], job)
    assert isinstance(reference, ChordReference)
    assert [(e.start, e.end, e.chord) for e in reference.events] == [
        (0, 0.5, "C:maj"),
        (0.5, 2.5, "D:min"),
        (2.5, 3.5, "N"),
        (3.5, 4, "F#:maj"),
    ]
    assert reference.unscored == ()
    assert aam.ingest_aam(tmp_path, "0001", CROP, DatasetSplit.DEVELOPMENT) == manifest
    with pytest.raises(ValueError, match="different split"):
        aam.ingest_aam(tmp_path, "0001", CROP, DatasetSplit.HELD_OUT)
    updated = aam.ingest_aam(
        tmp_path,
        "0001",
        SourceCrop(start_frame=2000, end_frame=6000),
        DatasetSplit.DEVELOPMENT,
    )
    assert updated.cases[0] == case
    assert updated.cases[1].id != case.id
    assert updated == load_manifest(tmp_path)


def test_inventory_reports_missing_and_invalid_pairs(tmp_path, monkeypatch):
    create_archive(tmp_path, monkeypatch, extra=True)
    report = aam.inventory_aam(tmp_path)
    assert report["eligible"] == ["0001"]
    assert list(report["missing"]) == ["0002"]
    assert list(report["excluded"]) == ["0003"]
    assert not (tmp_path / "manifest.json").exists()


def test_reject_unverified_release(tmp_path, monkeypatch):
    create_archive(tmp_path, monkeypatch)
    with (tmp_path / "tinyAAM.zip").open("ab") as archive:
        archive.write(b"changed")
    with pytest.raises(ValueError, match="checksum"):
        aam.ingest_aam(tmp_path, "0001", CROP, DatasetSplit.DEVELOPMENT)


def test_tail_is_unknown_and_last_chord_ends_at_segment_marker():
    reference = parse_aam_reference(BEATS, SEGMENTS, "0001", DURATION, 5, 3)
    assert [(e.start, e.end, e.chord) for e in reference.events] == [(0, 1, "F#:maj")]
    assert [(e.start, e.end, e.reason) for e in reference.unscored] == [
        (1, 3, ReferenceExclusion.UNKNOWN)
    ]
    with pytest.raises(ValueError, match="no scored chord"):
        parse_aam_reference(BEATS, SEGMENTS, "0001", DURATION, 6, 2)


@pytest.mark.parametrize(
    "beats,segments,duration,match",
    [
        (BEATS.replace(b"of 0001", b"of 0002"), SEGMENTS, DURATION, "relation"),
        (BEATS, SEGMENTS.replace(b"of 0001", b"of 0002"), DURATION, "relation"),
        (BEATS, SEGMENTS, 10, "duration"),
        (BEATS.replace(b"4.5,1,2", b"4.6,1,2"), SEGMENTS, DURATION, "timing"),
        (BEATS.replace(b"4.5,1,2", b"4.0,1,2"), SEGMENTS, DURATION, "increase"),
        (BEATS.replace(b"F#maj", b"unknown"), SEGMENTS, DURATION, "unsupported"),
        (BEATS, SEGMENTS.replace(b"'end'", b"'C'"), DURATION, "end marker"),
    ],
)
def test_reject_mismatched_annotations(beats, segments, duration, match):
    with pytest.raises(ValueError, match=match):
        parse_aam_reference(beats, segments, "0001", duration, 0, 6)
