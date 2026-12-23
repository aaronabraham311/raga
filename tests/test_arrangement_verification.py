import json

import pytest

from runner.arrangement.performance import submit_bytes
from runner.arranger import digest
from scripts.verify_arrangement_extraction import fingerprint, verify


def test_saved_submission_verification_is_read_only_and_detects_drift(tmp_path):
    root = tmp_path / "saved"
    attempt = root / "attempts/song01/selected"
    attempt.mkdir(parents=True)
    document = submit_bytes(
        json.dumps(
            dict(
                measures=[dict(start=0, end=1, numerator=4, denominator=4)],
                capo=0,
                guide="Synthetic",
                events=[[0, 1, 0, 0.2, 0.5]],
            )
        ).encode(),
        1,
        attempt / "guitar.wav",
    )
    part = attempt / "part.json"
    part.write_text(document.model_dump_json())
    manifest = tmp_path / "baseline.json"
    manifest.write_text(
        json.dumps(
            dict(
                saved_performances=[
                    dict(
                        song="song01",
                        model="selected",
                        duration=1,
                        part_sha256=digest(part.read_bytes()),
                        guitar_sha256=digest((attempt / "guitar.wav").read_bytes()),
                    )
                ]
            )
        )
    )
    original = fingerprint(root)
    result = verify(root, manifest)
    assert result["originals_unchanged"] and result["original_files_checked"] == 2
    assert result["performances"][0]["byte_identical"]
    assert fingerprint(root) == original
    (attempt / "guitar.wav").write_bytes(b"changed")
    changed = fingerprint(root)
    with pytest.raises(ValueError, match="Render changed"):
        verify(root, manifest)
    assert fingerprint(root) == changed
    part.write_text("changed submission")
    changed = fingerprint(root)
    with pytest.raises(ValueError, match="submission differs"):
        verify(root, manifest)
    assert fingerprint(root) == changed
