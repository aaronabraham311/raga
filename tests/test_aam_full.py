import hashlib
import io
import json
import wave
import zlib

import pytest

from evals import aam_full
from evals.enums import DatasetSplit
from evals.manifest import load_manifest, prepare_job, read_reference
from evals.schemas import ChordReference

RATE = 1000
FRAMES = 8721


def fixture_track(root, track_id, sample):
    pcm = sample.to_bytes(3, "little", signed=True) * FRAMES
    packed = (RATE << 44) | (23 << 36) | FRAMES
    # STREAMINFO is sufficient for the integrity checks; the test supplies the decoder.
    flac = (
        b"fLaC\x80\x00\x00\x22"
        + b"\x00" * 10
        + packed.to_bytes(8, "big")
        + hashlib.md5(pcm).digest()
    )
    mix = root / "mixes" / f"{track_id}_mix.flac"
    mix.write_bytes(flac)
    beats = f"""@RELATION 'Beat information of {track_id}'
@ATTRIBUTE 'Start time in seconds' NUMERIC
@ATTRIBUTE 'Bar count' NUMERIC
@ATTRIBUTE 'Quarter count' NUMERIC
@ATTRIBUTE 'Chord name' STRING
0.0,1,1,'Cmaj'
1.0,1,2,'Cmaj'
2.0,1,3,'Dmin'
3.0,1,4,'Dmin'
4.0,2,1,'Fmaj'
5.0,2,2,'Fmaj'
""".encode()
    segments = f"""@RELATION 'Segment information of {track_id}'
@ATTRIBUTE 'Start time in seconds' NUMERIC
@ATTRIBUTE 'Mark' STRING
@ATTRIBUTE 'Tempo' NUMERIC
@ATTRIBUTE 'Key' STRING
@ATTRIBUTE 'Instruments' STRING
@ATTRIBUTE 'Generator' STRING
@DATA
0.0,'A',60,'Cmaj','[Piano]','[ChordPadsRanged]'
6.0,'end',0,'','[]','[]'
""".encode()
    annotations = {}
    for kind, data in [("beatinfo", beats), ("segments", segments)]:
        path = root / "annotations" / f"{track_id}_{kind}.arff"
        path.write_bytes(data)
        annotations[kind] = {
            "path": str(path.relative_to(root)),
            "sha256": hashlib.sha256(data).hexdigest(),
        }
    output = io.BytesIO()
    with wave.open(output, "wb") as wav:
        wav.setparams((1, 3, RATE, 0, "NONE", "not compressed"))
        wav.writeframes(pcm)
    archive = "0001-1000-audio-mixes.zip"
    record = {
        "track_id": track_id,
        "mix_path": str(mix.relative_to(root)),
        "sha256": hashlib.sha256(flac).hexdigest(),
        "archive": archive,
        "archive_md5": aam_full.ARCHIVE_MD5[archive],
        "zip_crc32": f"{zlib.crc32(flac):08x}",
        "sample_rate": RATE,
        "channels": 1,
        "bits_per_sample": 24,
        "frames": FRAMES,
        "annotations": annotations,
    }
    return record, output.getvalue()


def create_inventory(root, monkeypatch):
    (root / "mixes").mkdir()
    (root / "annotations").mkdir()
    tracks = [
        fixture_track(root, track_id, sample)
        for track_id, sample in [("0001", 123), ("0002", -234)]
    ]
    decoded = {record["track_id"]: wav for record, wav in tracks}
    monkeypatch.setattr(
        aam_full, "_decode_flac", lambda path, _decoder: decoded[path.name[:4]]
    )
    inventory = {
        "release": "v1.1.0",
        "source": "https://doi.org/10.5281/zenodo.5794629",
        "selected": ["0001", "0002"],
        "verified": [record for record, _ in tracks],
        "failed": {},
        "pending": [],
    }
    (root / "inventory.json").write_text(json.dumps(inventory))
    return inventory, decoded


def test_prepare_full_mix_preserves_pcm_and_reopens_stable_cases(tmp_path, monkeypatch):
    create_inventory(tmp_path, monkeypatch)
    manifest = aam_full.ingest_full_aam(tmp_path, duration_s=4, held_out_per_shard=1)
    prepared = tmp_path / "prepared"
    assert manifest == load_manifest(prepared)
    assert manifest.release == aam_full.RELEASE
    assert {case.split for case in manifest.cases} == {
        DatasetSplit.DEVELOPMENT,
        DatasetSplit.HELD_OUT,
    }
    for case in manifest.cases:
        assert case.group_id == case.recording_id
        assert 0 <= case.crop.start_frame < case.crop.end_frame <= 6000
        job, clip = prepare_job(prepared, case)
        assert job.duration_s == 4
        with wave.open(io.BytesIO(clip), "rb") as wav:
            assert (
                wav.getframerate(),
                wav.getnchannels(),
                wav.getsampwidth(),
                wav.getnframes(),
            ) == (RATE, 1, 3, 4000)
        reference = read_reference(prepared, case.references[0], job)
        assert isinstance(reference, ChordReference)
        assert reference.events[0].start == 0
        assert reference.events[-1].end == 4
        assert reference.unscored == ()
    assert (
        aam_full.ingest_full_aam(tmp_path, duration_s=4, held_out_per_shard=1)
        == manifest
    )
    with pytest.raises(ValueError, match="different release, inventory or crop/split"):
        aam_full.ingest_full_aam(tmp_path, duration_s=5, held_out_per_shard=1)


def test_wrong_decoded_pcm_leaves_no_prepared_manifest(tmp_path, monkeypatch):
    _, decoded = create_inventory(tmp_path, monkeypatch)
    monkeypatch.setattr(
        aam_full, "_decode_flac", lambda path, _decoder: decoded["0002"]
    )
    with pytest.raises(ValueError, match="PCM does not match FLAC STREAMINFO"):
        aam_full.ingest_full_aam(tmp_path, duration_s=4, held_out_per_shard=1)
    assert not (tmp_path / "prepared").exists()
    assert not list(tmp_path.glob(".prepared-*"))


@pytest.mark.parametrize(
    "change, message",
    [
        ("pending", "one verified entry"),
        ("wrong_archive", "archive mismatch"),
        ("wrong_hash", "SHA-256 mismatch"),
        ("wrong_annotation", "annotation does not match"),
    ],
)
def test_reject_bad_download_inventory(tmp_path, monkeypatch, change, message):
    inventory, _ = create_inventory(tmp_path, monkeypatch)
    if change == "pending":
        inventory["pending"] = ["0002"]
    elif change == "wrong_archive":
        inventory["verified"][0]["archive_md5"] = "0" * 32
    elif change == "wrong_hash":
        inventory["verified"][0]["sha256"] = "0" * 64
    else:
        inventory["verified"][0]["annotations"]["beatinfo"] = inventory["verified"][1][
            "annotations"
        ]["beatinfo"]
    (tmp_path / "inventory.json").write_text(json.dumps(inventory))
    with pytest.raises(ValueError, match=message):
        aam_full.ingest_full_aam(tmp_path, duration_s=4, held_out_per_shard=1)
    assert not (tmp_path / "prepared").exists()
