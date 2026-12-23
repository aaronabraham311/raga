import io
import json
import math
import sqlite3
import struct
import wave
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from runner.arrangement.performance import publish_result
from runner.arrangement.schemas import ArrangementConfig, ModelConfig
from scripts.convert_saved_arrangement import convert
from studio.api import create_app
from studio.enums import ArtifactKind
from studio.schemas import GenerationConfiguration
from studio.store import CorruptLibrary, Library, NotFound, data_directory


@pytest.fixture
def saved(tmp_path):
    source = tmp_path / "source.wav"
    with wave.open(str(source), "wb") as stream:
        stream.setparams((1, 2, 22050, 22050, "NONE", "not compressed"))
        stream.writeframes(
            b"".join(
                struct.pack("<h", round(4000 * math.sin(2 * math.pi * 220 * n / 22050)))
                for n in range(22050)
            )
        )
    bundle = tmp_path / "accepted"
    publish_result(
        b'{"guide":"Synthetic fixture", "events":[[0.1, 1, 0, 0.3, 0.5]]}',
        1,
        bundle,
    )
    # No extra file, private trace or provider credential may enter the library.
    (bundle / "session.json").write_text('{"provider_key":"do-not-copy"}')
    return source, bundle


def configuration(model="test/model"):
    return GenerationConfiguration(
        model=ModelConfig(model_id=model),
        arrangement=ArrangementConfig(),
        runtime_revision="a" * 40,
    )


def test_dedup_versions_restart_and_unknown_configuration(tmp_path, saved):
    source, bundle = saved
    library = Library(tmp_path / "library")
    first = library.import_result(source, bundle, "Fixture")
    assert not first.reused
    library = Library(library.root)
    repeat = library.import_result(source, bundle, "Other title")
    assert repeat.reused and repeat.result_id == first.result_id
    assert library.get_song(first.song_id).title == "Fixture"
    unknown = library.get_result(first.result_id)
    assert unknown.configuration_id is None
    known = library.import_result(
        source, bundle, "Fixture", configuration=configuration()
    )
    changed = library.import_result(
        source, bundle, "Fixture", configuration=configuration("test/other")
    )
    forced = library.import_result(source, bundle, "Fixture", new_version=True)
    assert (
        len({first.result_id, known.result_id, changed.result_id, forced.result_id})
        == 4
    )
    assert len({first.song_id, known.song_id, changed.song_id, forced.song_id}) == 1
    assert len(list((library.root / "audio").iterdir())) == 1
    assert library.get_song(first.song_id).result_count == 4
    assert (
        library.get_result(known.result_id).configuration_id
        != library.get_result(changed.result_id).configuration_id
    )
    stored = library.root / "results" / first.result_id
    assert {path.name for path in stored.iterdir()} == {
        "part.json",
        "guitar.wav",
        "provenance.json",
    }
    assert (stored / "guitar.wav").read_bytes() == (bundle / "guitar.wav").read_bytes()
    assert all("do-not-copy" not in path.read_text() for path in stored.glob("*.json"))


def test_prepared_audio_dedup_ignores_upload_metadata(tmp_path, saved):
    source, bundle = saved
    tagged = bytearray(source.read_bytes())
    tagged += b"LIST\x04\x00\x00\x00INFO"
    struct.pack_into("<I", tagged, 4, len(tagged) - 8)
    other = tmp_path / "tagged.wav"
    other.write_bytes(tagged)
    library = Library(tmp_path / "library")
    first = library.import_result(source, bundle, "Fixture")
    second = library.import_result(other, bundle, "Fixture")
    assert first.song_id == second.song_id
    assert first.result_id != second.result_id  # Distinct original-file provenance.
    assert len(list((library.root / "audio").iterdir())) == 1


def test_concurrent_import_and_initialization_are_serialized(tmp_path, saved):
    source, bundle = saved
    directory = tmp_path / "library"

    def import_one(_):
        return Library(directory).import_result(source, bundle, "Fixture")

    with ThreadPoolExecutor(max_workers=4) as executor:
        receipts = list(executor.map(import_one, range(8)))
    assert len({receipt.result_id for receipt in receipts}) == 1
    assert sum(not receipt.reused for receipt in receipts) == 1
    library = Library(directory)
    assert len(library.list_songs()) == 1
    assert len(list((directory / "results").iterdir())) == 1


@pytest.mark.parametrize("member", ["part.json", "guitar.wav", "provenance.json"])
@pytest.mark.parametrize("damage", ["missing", "altered", "symlink"])
def test_bundle_damage_is_explicit_without_internal_paths(
    tmp_path, saved, member, damage
):
    source, bundle = saved
    library = Library(tmp_path / "library")
    receipt = library.import_result(source, bundle, "Fixture")
    target = library.root / "results" / receipt.result_id / member
    original = target.read_bytes()
    target.unlink()
    if damage == "altered":
        target.write_bytes(original + b" ")
    elif damage == "symlink":
        outside = tmp_path / "outside"
        outside.write_bytes(original)
        target.symlink_to(outside)
    with pytest.raises(CorruptLibrary):
        library.get_result(receipt.result_id)
    with TestClient(
        create_app(library.root),
        base_url="http://127.0.0.1",
        client=("127.0.0.1", 1234),
    ) as client:
        response = client.get(f"/api/v1/results/{receipt.result_id}")
    assert response.status_code == 409
    assert str(tmp_path) not in response.text


def test_source_damage_and_parent_symlink_are_rejected(tmp_path, saved):
    source, bundle = saved
    library = Library(tmp_path / "library")
    receipt = library.import_result(source, bundle, "Fixture")
    path = library.artifact(receipt.result_id, ArtifactKind.SOURCE)
    path.write_bytes(b"corrupt")
    with pytest.raises(CorruptLibrary):
        library.artifact(receipt.result_id, ArtifactKind.SOURCE)
    original = library.root / "results" / receipt.result_id
    relocated = tmp_path / "relocated"
    original.rename(relocated)
    original.symlink_to(relocated, target_is_directory=True)
    with pytest.raises(CorruptLibrary):
        library.artifact(receipt.result_id, ArtifactKind.GUITAR)


@pytest.mark.parametrize(
    "fault", ["legacy", "duration", "checksum", "symlink", "audio"]
)
def test_bad_import_never_publishes_metadata(tmp_path, saved, fault):
    source, bundle = saved
    if fault == "legacy":
        (bundle / "part.json").write_text('{"guide":"legacy","events":[]}')
    elif fault == "duration":
        part = json.loads((bundle / "part.json").read_bytes())
        part["metrics"]["duration"] = 2
        (bundle / "part.json").write_text(json.dumps(part))
    elif fault == "checksum":
        (bundle / "guitar.wav").write_bytes(b"bad")
    elif fault == "symlink":
        (bundle / "guitar.wav").unlink()
        (bundle / "guitar.wav").symlink_to(source)
    elif fault == "audio":
        source.write_bytes(b"bad")
    library = Library(tmp_path / "library")
    with pytest.raises((ValueError, OSError)):
        library.import_result(source, bundle, "Fixture")
    assert library.list_songs() == []
    assert not list((library.root / "results").iterdir())
    assert not list((library.root / ".staging").iterdir())


def test_database_failure_rolls_back_publication(tmp_path, saved):
    source, bundle = saved
    library = Library(tmp_path / "library")
    with sqlite3.connect(library.root / "library.sqlite3") as connection:
        connection.executescript(
            "CREATE TRIGGER inject_failure BEFORE INSERT ON results "
            "BEGIN SELECT RAISE(ABORT, 'injected failure'); END;"
        )
    with pytest.raises(sqlite3.IntegrityError, match="injected failure"):
        library.import_result(source, bundle, "Fixture")
    assert library.list_songs() == []
    assert not list((library.root / "results").iterdir())
    assert not list((library.root / ".staging").iterdir())


def test_export_portability_delete_and_reimport(tmp_path, saved):
    source, bundle = saved
    library = Library(tmp_path / "library")
    first = library.import_result(source, bundle, "Fixture")
    library.import_result(source, bundle, "Fixture", new_version=True)
    archive = tmp_path / "song.zip"
    library.export_song(first.song_id, archive)
    original_export = archive.read_bytes()
    with pytest.raises(FileExistsError):
        library.export_song(first.song_id, archive)
    assert archive.read_bytes() == original_export
    with zipfile.ZipFile(io.BytesIO(original_export)) as zipped:
        names = zipped.namelist()
        assert len(names) == 8
        assert all("session" not in name and "sqlite" not in name for name in names)
        assert json.loads(zipped.read("library.json"))["song"]["result_count"] == 2
        assert zipped.read("source.wav") == source.read_bytes()
        exported = tmp_path / "exported"
        zipped.extractall(exported)
    portable = Library(tmp_path / "portable")
    imported = portable.import_result(
        exported / "source.wav", exported / "results" / first.result_id, "Portable"
    )
    assert (
        portable.get_result(imported.result_id).performance
        == library.get_result(first.result_id).performance
    )
    library.delete_song(first.song_id)
    assert library.list_songs() == []
    assert not list((library.root / "results").iterdir())
    assert not list((library.root / "audio").iterdir())
    with pytest.raises(NotFound):
        library.get_result(first.result_id)
    assert portable.get_result(imported.result_id)


def test_export_failure_does_not_leave_a_partial_archive(tmp_path, saved):
    source, bundle = saved
    library = Library(tmp_path / "library")
    receipt = library.import_result(source, bundle, "Fixture")
    library.artifact(receipt.result_id, ArtifactKind.GUITAR).unlink()
    archive = tmp_path / "song.zip"
    with pytest.raises(CorruptLibrary):
        library.export_song(receipt.song_id, archive)
    assert not archive.exists()


def test_schema_version_external_storage_and_pagination(tmp_path, saved, monkeypatch):
    source, bundle = saved
    with pytest.raises(ValueError, match="outside a Git"):
        Library(Path(__file__).resolve().parents[1] / "local-library")
    monkeypatch.setenv("RAGA_DATA_DIR", str(tmp_path / "library"))
    assert data_directory() == tmp_path / "library"
    library = Library()
    receipt = library.import_result(source, bundle, "Fixture")
    assert library.list_songs(limit=1)[0].id == receipt.song_id
    assert library.list_songs(limit=1, offset=1) == []
    for invalid in ("../x", "A" * 32, "", "x' OR '1'='1"):
        with pytest.raises(NotFound):
            library.get_song(invalid)
    with sqlite3.connect(library.root / "library.sqlite3") as connection:
        connection.execute("PRAGMA user_version=2")
    with pytest.raises(ValueError, match="Unsupported"):
        Library(library.root)


def test_read_api_ranges_restart_and_request_boundaries(tmp_path, saved):
    source, bundle = saved
    directory = tmp_path / "library"
    receipt = Library(directory).import_result(source, bundle, "Fixture")
    result_url = f"/api/v1/results/{receipt.result_id}"
    for _ in range(2):
        with TestClient(
            create_app(directory),
            base_url="http://127.0.0.1",
            client=("127.0.0.1", 1234),
        ) as client:
            songs = client.get("/api/v1/songs")
            assert songs.status_code == 200
            assert len(songs.json()) == 1
            assert (
                client.get(f"/api/v1/songs/{receipt.song_id}").json()["result_count"]
                == 1
            )
            result = client.get(result_url)
            assert result.status_code == 200
            assert str(directory) not in result.text
            assert "session" not in result.text and "do-not-copy" not in result.text
            for kind, url in result.json()["artifacts"].items():
                artifact = client.get(url)
                assert artifact.status_code == 200
                assert artifact.headers["x-content-type-options"] == "nosniff"
                if kind in ("source", "guitar"):
                    original = source if kind == "source" else bundle / "guitar.wav"
                    assert artifact.content == original.read_bytes()
                    ranged = client.get(url, headers={"Range": "bytes=4-19"})
                    assert ranged.status_code == 206
                    assert ranged.content == artifact.content[4:20]
                    assert ranged.headers["content-range"].startswith("bytes 4-19/")
                    assert client.head(url).content == b""
                    assert (
                        client.get(
                            url, headers={"Range": "bytes=99999999-"}
                        ).status_code
                        == 416
                    )
            assert client.get(result_url + "/artifacts/session").status_code == 422
            assert client.get("/api/v1/songs?limit=101").status_code == 422
            assert client.get("/api/v1/results/" + "f" * 32).status_code == 404
            assert (
                client.get(
                    "/api/v1/songs", headers={"Host": "evil.example"}
                ).status_code
                == 400
            )
            assert (
                client.get(
                    "/api/v1/songs", headers={"Origin": "https://evil.example"}
                ).status_code
                == 403
            )
            assert (
                client.get(
                    "/api/v1/songs", headers={"Sec-Fetch-Site": "cross-site"}
                ).status_code
                == 403
            )
            allowed = client.get(
                "/api/v1/songs",
                headers={
                    "Origin": "http://localhost:3000",
                    "Sec-Fetch-Site": "cross-site",
                },
            )
            preflight = client.options(
                "/api/v1/songs",
                headers={
                    "Origin": "http://localhost:3000",
                    "Sec-Fetch-Site": "cross-site",
                    "Access-Control-Request-Method": "GET",
                    "Access-Control-Request-Headers": "Range",
                },
            )
            assert preflight.status_code == 200
            assert (
                allowed.headers["access-control-allow-origin"]
                == "http://localhost:3000"
            )
            assert client.post("/api/v1/songs", json={}).status_code == 405
            assert client.delete(f"/api/v1/songs/{receipt.song_id}").status_code == 405
            schema = client.get("/api/v1/openapi.json").json()
            assert schema["info"]["version"] == "1.0.0"
            assert schema["paths"]["/api/v1/songs"]["get"]["responses"]["422"][
                "content"
            ]["application/json"]["schema"]["$ref"].endswith("/ApiError")
            assert "/api/v1/results/{result_id}/artifacts/{kind}" in schema["paths"]
            assert schema["components"]["schemas"]["ArtifactKind"]["enum"] == [
                "source",
                "part",
                "guitar",
                "provenance",
            ]
    with TestClient(
        create_app(directory), base_url="http://localhost", client=("203.0.113.1", 1234)
    ) as remote:
        assert remote.get("/api/v1/songs").status_code == 403


def test_committed_openapi_is_current_without_initializing_storage(
    tmp_path, monkeypatch
):
    directory = tmp_path / "never-created"
    monkeypatch.setenv("RAGA_DATA_DIR", str(directory))
    schema = create_app().openapi()
    expected = Path(__file__).resolve().parents[1] / "client" / "openapi.json"
    assert schema == json.loads(expected.read_bytes())
    assert not directory.exists()


def test_explicit_legacy_conversion_preserves_originals_and_requires_parity(
    tmp_path, saved
):
    source, bundle = saved
    accepted = json.loads((bundle / "part.json").read_bytes())
    legacy = {"score": accepted["score"], "events": accepted["events"]}
    (bundle / "part.json").write_text(json.dumps(legacy))
    originals = {path.name: path.read_bytes() for path in bundle.iterdir()}
    destination = tmp_path / "converted"
    convert(source, bundle, destination)
    assert (destination / "guitar.wav").read_bytes() == originals["guitar.wav"]
    assert {path.name: path.read_bytes() for path in bundle.iterdir()} == originals
    Library(tmp_path / "library").import_result(source, destination, "Converted")
    with pytest.raises(FileExistsError):
        convert(source, bundle, destination)
    (bundle / "guitar.wav").write_bytes(b"different")
    rejected = tmp_path / "rejected"
    with pytest.raises(ValueError, match="differs"):
        convert(source, bundle, rejected)
    assert not rejected.exists()


def test_oversized_provenance_and_symlinked_delete_do_not_publish_or_delete(
    tmp_path, saved
):
    source, bundle = saved
    library = Library(tmp_path / "library")
    with pytest.raises(ValueError, match="16 KiB"):
        library.import_result(
            source, bundle, "Large", configuration=configuration("x" * 20000)
        )
    assert library.list_songs() == []
    receipt = library.import_result(source, bundle, "Fixture")
    relocated = tmp_path / "moved-results"
    (library.root / "results").rename(relocated)
    (library.root / "results").symlink_to(relocated, target_is_directory=True)
    with pytest.raises(CorruptLibrary):
        library.delete_song(receipt.song_id)
    assert library.get_song(receipt.song_id).result_count == 1
    assert (relocated / receipt.result_id / "guitar.wav").is_file()
