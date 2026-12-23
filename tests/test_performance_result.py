import json
from pathlib import Path

import pytest

from runner.arrangement.performance import load_result, publish_result


def payload(events=None):
    return json.dumps(
        dict(
            measures=[dict(start=0, end=1, numerator=4, denominator=4)],
            capo=2,
            guide="Let ring",
            events=events or [[0.1, 1, 2, 0.2, 0.5]],
        )
    ).encode()


def test_standalone_result_and_immutable_publication(tmp_path):
    directory = tmp_path / "result"
    accepted = publish_result(payload(), 1, directory)
    assert {file.name for file in directory.iterdir()} == {"part.json", "guitar.wav"}
    assert accepted == load_result(directory)
    assert accepted.schema_version == 2
    assert accepted.audio_file == "guitar.wav"
    original = {file.name: file.read_bytes() for file in directory.iterdir()}
    with pytest.raises(FileExistsError, match="already exists"):
        publish_result(payload([[0, 2, 3, 0.3, 0.8]]), 1, directory)
    assert {file.name: file.read_bytes() for file in directory.iterdir()} == original
    (directory / "guitar.wav").write_bytes(b"corrupt")
    with pytest.raises(ValueError, match="checksum mismatch"):
        load_result(directory)


@pytest.mark.parametrize("version", [1, True, 2.0, "2", None])
def test_unknown_version_is_not_silently_interpreted(tmp_path, version):
    directory = tmp_path / "result"
    publish_result(payload(), 1, directory)
    manifest = directory / "part.json"
    part = json.loads(manifest.read_text())
    part["schema_version"] = version
    manifest.write_text(json.dumps(part))
    with pytest.raises(ValueError, match="unsupported"):
        load_result(directory)


def test_render_or_publication_failure_never_exposes_result(tmp_path, monkeypatch):
    directory = tmp_path / "result"
    with pytest.raises(ValueError, match="absolute_fret"):
        publish_result(payload([[0, 2, 1, 0.2, 0.5]]), 1, directory)
    assert not list(tmp_path.iterdir())
    original = Path.write_text

    def fail(path, *args, **kwargs):
        if path.name == "part.json":
            raise OSError("injected manifest write failure")
        return original(path, *args, **kwargs)

    with monkeypatch.context() as context:
        context.setattr(Path, "write_text", fail)
        with pytest.raises(OSError, match="manifest write failure"):
            publish_result(payload(), 1, directory)
    assert not list(tmp_path.iterdir())
    accepted = publish_result(payload(), 1, directory)
    assert load_result(directory) == accepted


def test_result_parser_rejects_other_audio_paths(tmp_path):
    directory = tmp_path / "result"
    publish_result(payload(), 1, directory)
    (tmp_path / "other.wav").write_bytes((directory / "guitar.wav").read_bytes())
    manifest = directory / "part.json"
    part = json.loads(manifest.read_text())
    part["audio_file"] = "../other.wav"
    manifest.write_text(json.dumps(part))
    with pytest.raises(ValueError, match="unsupported"):
        load_result(directory)


@pytest.mark.parametrize("name", ["part.json", "guitar.wav"])
def test_missing_result_artifact_is_not_a_loadable_result(tmp_path, name):
    directory = tmp_path / "result"
    publish_result(payload(), 1, directory)
    (directory / name).unlink()
    with pytest.raises(FileNotFoundError):
        load_result(directory)
