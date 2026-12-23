import hashlib
import io
import json
import math
import sqlite3
import struct
import subprocess
import sys
import wave
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from alembic.script import ScriptDirectory
from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError

from runner.arrangement.audio import prepare_audio
from runner.arrangement.performance import publish_result
from runner.arrangement.schemas import ArrangementConfig, ModelConfig
from scripts.convert_saved_arrangement import convert
from studio import database
from studio.api import create_app
from studio.database import alembic_config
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
        b'{"guide": "Synthetic fixture", "events": [[0.1, 1, 0, 0.3, 0.5]], "measures": [{"start": 0, "end": 1, "numerator": 4, "denominator": 4}]}',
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


@pytest.fixture
def legacy_library(tmp_path, saved):
    # Frozen schema from the actual pre-rename commit, not the new initializer.
    source, bundle = saved
    prepared = prepare_audio(source.read_bytes())
    root = tmp_path / "legacy-library"
    (root / "audio").mkdir(parents=True)
    (root / "audio" / f"{prepared.metadata.sha256}.wav").write_bytes(prepared.wav)
    provenance = json.dumps(
        {
            "schema_version": 1,
            "origin": "saved_import",
            "source_association": "operator_paired",
            "source_sha256": prepared.source_sha256,
            "prepared_sha256": prepared.metadata.sha256,
            "configuration": None,
        }
    ).encode()
    members = {
        "part.json": (bundle / "part.json").read_bytes(),
        "guitar.wav": (bundle / "guitar.wav").read_bytes(),
        "provenance.json": provenance,
    }
    identities = {
        name: hashlib.sha256(data).hexdigest() for name, data in members.items()
    }
    bundle_sha = hashlib.sha256(
        json.dumps(identities, sort_keys=True).encode()
    ).hexdigest()
    song_id = "1" * 32
    version_ids = ("2" * 32, "3" * 32)
    schema = Path(__file__).parent / "fixtures/studio/library_v1.sql"
    with sqlite3.connect(root / "library.sqlite3") as connection:
        connection.executescript(schema.read_text())
        connection.execute(
            "INSERT INTO audio VALUES (?, ?, ?, ?)",
            (prepared.metadata.sha256, 22050, 22050, len(prepared.wav)),
        )
        connection.execute(
            "INSERT INTO songs VALUES (?, ?, ?, ?)",
            (
                song_id,
                prepared.metadata.sha256,
                "Existing song",
                "2026-12-23T00:00:00Z",
            ),
        )
        for version_id in version_ids:
            directory = root / "results" / version_id
            directory.mkdir(parents=True)
            for name, data in members.items():
                (directory / name).write_bytes(data)
            connection.execute(
                "INSERT INTO results VALUES (?, ?, ?, ?, NULL)",
                (version_id, song_id, "2026-12-23T00:00:00Z", bundle_sha),
            )
    return root, song_id, version_ids, members


def test_dedup_versions_restart_and_unknown_configuration(tmp_path, saved):
    source, bundle = saved
    library = Library(tmp_path / "library")
    first = library.import_song_version(source, bundle, "Fixture")
    assert not first.reused
    library = Library(library.root)
    repeat = library.import_song_version(source, bundle, "Other title")
    assert repeat.reused and repeat.song_version_id == first.song_version_id
    assert library.get_song(first.song_id).title == "Fixture"
    unknown = library.get_song_version(first.song_version_id)
    assert unknown.configuration_id is None
    known = library.import_song_version(
        source, bundle, "Fixture", configuration=configuration()
    )
    changed = library.import_song_version(
        source, bundle, "Fixture", configuration=configuration("test/other")
    )
    forced = library.import_song_version(source, bundle, "Fixture", new_version=True)
    assert (
        len(
            {
                first.song_version_id,
                known.song_version_id,
                changed.song_version_id,
                forced.song_version_id,
            }
        )
        == 4
    )
    assert len({first.song_id, known.song_id, changed.song_id, forced.song_id}) == 1
    assert len(list((library.root / "audio").iterdir())) == 1
    assert library.get_song(first.song_id).version_count == 4
    assert (
        library.get_song_version(known.song_version_id).configuration_id
        != library.get_song_version(changed.song_version_id).configuration_id
    )
    stored = library.root / "song_versions" / first.song_version_id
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
    first = library.import_song_version(source, bundle, "Fixture")
    second = library.import_song_version(other, bundle, "Fixture")
    assert first.song_id == second.song_id
    assert (
        first.song_version_id != second.song_version_id
    )  # Distinct original-file provenance.
    assert len(list((library.root / "audio").iterdir())) == 1


def test_concurrent_import_and_initialization_are_serialized(tmp_path, saved):
    source, bundle = saved
    directory = tmp_path / "library"

    def import_one(_):
        return Library(directory).import_song_version(source, bundle, "Fixture")

    with ThreadPoolExecutor(max_workers=4) as executor:
        receipts = list(executor.map(import_one, range(8)))
    assert len({receipt.song_version_id for receipt in receipts}) == 1
    assert sum(not receipt.reused for receipt in receipts) == 1
    library = Library(directory)
    assert len(library.list_songs()) == 1
    assert len(list((directory / "song_versions").iterdir())) == 1


@pytest.mark.parametrize("member", ["part.json", "guitar.wav", "provenance.json"])
@pytest.mark.parametrize("damage", ["missing", "altered", "symlink"])
def test_bundle_damage_is_explicit_without_internal_paths(
    tmp_path, saved, member, damage
):
    source, bundle = saved
    library = Library(tmp_path / "library")
    receipt = library.import_song_version(source, bundle, "Fixture")
    target = library.root / "song_versions" / receipt.song_version_id / member
    original = target.read_bytes()
    target.unlink()
    if damage == "altered":
        target.write_bytes(original + b" ")
    elif damage == "symlink":
        outside = tmp_path / "outside"
        outside.write_bytes(original)
        target.symlink_to(outside)
    with pytest.raises(CorruptLibrary):
        library.get_song_version(receipt.song_version_id)
    with TestClient(
        create_app(library.root),
        base_url="http://127.0.0.1",
        client=("127.0.0.1", 1234),
    ) as client:
        response = client.get(f"/api/v1/song-versions/{receipt.song_version_id}")
    assert response.status_code == 409
    assert str(tmp_path) not in response.text


def test_source_damage_and_parent_symlink_are_rejected(tmp_path, saved):
    source, bundle = saved
    library = Library(tmp_path / "library")
    receipt = library.import_song_version(source, bundle, "Fixture")
    path = library.song_version_artifact(receipt.song_version_id, ArtifactKind.SOURCE)
    path.write_bytes(b"corrupt")
    with pytest.raises(CorruptLibrary):
        library.song_version_artifact(receipt.song_version_id, ArtifactKind.SOURCE)
    original = library.root / "song_versions" / receipt.song_version_id
    relocated = tmp_path / "relocated"
    original.rename(relocated)
    original.symlink_to(relocated, target_is_directory=True)
    with pytest.raises(CorruptLibrary):
        library.song_version_artifact(receipt.song_version_id, ArtifactKind.GUITAR)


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
        library.import_song_version(source, bundle, "Fixture")
    assert library.list_songs() == []
    assert not list((library.root / "song_versions").iterdir())
    assert not list((library.root / ".staging").iterdir())


def test_database_failure_rolls_back_publication(tmp_path, saved):
    source, bundle = saved
    library = Library(tmp_path / "library")
    with sqlite3.connect(library.root / "library.sqlite3") as connection:
        connection.executescript(
            "CREATE TRIGGER inject_failure BEFORE INSERT ON song_versions "
            "BEGIN SELECT RAISE(ABORT, 'injected failure'); END;"
        )
    with pytest.raises(IntegrityError, match="injected failure"):
        library.import_song_version(source, bundle, "Fixture")
    assert library.list_songs() == []
    assert not list((library.root / "song_versions").iterdir())
    assert not list((library.root / ".staging").iterdir())


def test_export_portability_delete_and_reimport(tmp_path, saved):
    source, bundle = saved
    library = Library(tmp_path / "library")
    first = library.import_song_version(source, bundle, "Fixture")
    library.import_song_version(source, bundle, "Fixture", new_version=True)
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
        manifest = json.loads(zipped.read("library.json"))
        assert manifest["schema_version"] == 2
        assert manifest["song"]["version_count"] == 2
        assert len(manifest["song"]["versions"]) == 2
        assert "results" not in manifest["song"]
        assert all(not name.startswith("results/") for name in names)
        assert zipped.read("source.wav") == source.read_bytes()
        exported = tmp_path / "exported"
        zipped.extractall(exported)
    portable = Library(tmp_path / "portable")
    imported = portable.import_song_version(
        exported / "source.wav",
        exported / "song_versions" / first.song_version_id,
        "Portable",
    )
    assert (
        portable.get_song_version(imported.song_version_id).performance
        == library.get_song_version(first.song_version_id).performance
    )
    library.delete_song(first.song_id)
    assert library.list_songs() == []
    assert not list((library.root / "song_versions").iterdir())
    assert not list((library.root / "audio").iterdir())
    with pytest.raises(NotFound):
        library.get_song_version(first.song_version_id)
    assert portable.get_song_version(imported.song_version_id)


def test_export_failure_does_not_leave_a_partial_archive(tmp_path, saved):
    source, bundle = saved
    library = Library(tmp_path / "library")
    receipt = library.import_song_version(source, bundle, "Fixture")
    library.song_version_artifact(receipt.song_version_id, ArtifactKind.GUITAR).unlink()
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
    receipt = library.import_song_version(source, bundle, "Fixture")
    assert library.list_songs(limit=1)[0].id == receipt.song_id
    assert library.list_songs(limit=1, offset=1) == []
    for invalid in ("../x", "A" * 32, "", "x' OR '1'='1"):
        with pytest.raises(NotFound):
            library.get_song(invalid)
    with sqlite3.connect(library.root / "library.sqlite3") as connection:
        connection.execute(
            "UPDATE alembic_version SET version_num='unknown_future_revision'"
        )
    before = (library.root / "library.sqlite3").read_bytes()
    with pytest.raises(CorruptLibrary, match="Unsupported"):
        Library(library.root)
    assert (library.root / "library.sqlite3").read_bytes() == before


def test_read_api_ranges_restart_and_request_boundaries(tmp_path, saved):
    source, bundle = saved
    directory = tmp_path / "library"
    receipt = Library(directory).import_song_version(source, bundle, "Fixture")
    song_version_url = f"/api/v1/song-versions/{receipt.song_version_id}"
    for _ in range(2):
        with TestClient(
            create_app(directory),
            base_url="http://127.0.0.1",
            client=("127.0.0.1", 1234),
        ) as client:
            songs = client.get("/api/v1/songs")
            assert songs.status_code == 200
            assert len(songs.json()) == 1
            song = client.get(f"/api/v1/songs/{receipt.song_id}").json()
            assert song["version_count"] == 1
            assert song["versions"][0]["id"] == receipt.song_version_id
            assert "result_count" not in song and "results" not in song
            old_url = f"/api/v1/results/{receipt.song_version_id}"
            assert client.get(old_url).status_code == 404
            assert client.get(old_url + "/artifacts/guitar").status_code == 404
            version = client.get(song_version_url)
            assert version.status_code == 200
            assert str(directory) not in version.text
            assert "session" not in version.text and "do-not-copy" not in version.text
            for kind, url in version.json()["artifacts"].items():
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
            assert (
                client.get(song_version_url + "/artifacts/session").status_code == 422
            )
            assert client.get("/api/v1/songs?limit=101").status_code == 422
            assert client.get("/api/v1/song-versions/" + "f" * 32).status_code == 404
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
            assert (
                "/api/v1/song-versions/{song_version_id}/artifacts/{kind}"
                in schema["paths"]
            )
            assert all("/results" not in path for path in schema["paths"])
            assert "SongVersion" in schema["components"]["schemas"]
            assert not any(
                name.startswith("Result") for name in schema["components"]["schemas"]
            )
            assert (
                schema["paths"]["/api/v1/song-versions/{song_version_id}"]["get"][
                    "operationId"
                ]
                == "getSongVersion"
            )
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
    Library(tmp_path / "library").import_song_version(source, destination, "Converted")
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
        library.import_song_version(
            source, bundle, "Large", configuration=configuration("x" * 20000)
        )
    assert library.list_songs() == []
    receipt = library.import_song_version(source, bundle, "Fixture")
    relocated = tmp_path / "moved-song-versions"
    (library.root / "song_versions").rename(relocated)
    (library.root / "song_versions").symlink_to(relocated, target_is_directory=True)
    with pytest.raises(CorruptLibrary):
        library.delete_song(receipt.song_id)
    assert library.get_song(receipt.song_id).version_count == 1
    assert (relocated / receipt.song_version_id / "guitar.wav").is_file()


@pytest.mark.parametrize(
    "legacy_version,already_renamed", [(1, False), (1, True), (2, True)]
)
def test_legacy_migration_preserves_ids_and_bundle_bytes(
    legacy_library, legacy_version, already_renamed
):
    root, song_id, version_ids, members = legacy_library
    if already_renamed:
        (root / "results").rename(root / "song_versions")
    if legacy_version == 2:
        with sqlite3.connect(root / "library.sqlite3") as connection:
            connection.executescript(
                "ALTER TABLE results RENAME TO song_versions;"
                "DROP INDEX result_song; DROP INDEX result_import;"
                "CREATE INDEX song_version_song ON song_versions(song_id, created_at, id);"
                "CREATE INDEX song_version_import ON song_versions(song_id, bundle_sha256);"
                "PRAGMA user_version=2;"
            )
    with ThreadPoolExecutor(max_workers=4) as executor:
        libraries = list(executor.map(Library, [root] * 4))
    library = libraries[0]
    assert [version.id for version in library.get_song(song_id).versions] == list(
        version_ids
    )
    assert library.get_song(song_id).version_count == 2
    assert not (root / "results").exists()
    for version_id in version_ids:
        assert library.get_song_version(version_id).id == version_id
        for name, data in members.items():
            assert (root / "song_versions" / version_id / name).read_bytes() == data
    assert Library(root).get_song(song_id) == library.get_song(song_id)
    with sqlite3.connect(root / "library.sqlite3") as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 0
        assert (
            connection.execute("SELECT version_num FROM alembic_version").fetchone()[0]
            == ScriptDirectory.from_config(alembic_config()).get_current_head()
        )
        names = {row[0] for row in connection.execute("SELECT name FROM sqlite_master")}
        assert "song_versions" in names and "results" not in names
        assert "song_version_song" in names and "result_song" not in names
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    with TestClient(
        create_app(root), base_url="http://127.0.0.1", client=("127.0.0.1", 1234)
    ) as client:
        url = f"/api/v1/song-versions/{version_ids[0]}"
        assert client.get(url).status_code == 200
        guitar = client.get(url + "/artifacts/guitar", headers={"Range": "bytes=4-19"})
        assert (
            guitar.status_code == 206 and guitar.content == members["guitar.wav"][4:20]
        )
        assert client.get(f"/api/v1/results/{version_ids[0]}").status_code == 404
    archive = root.parent / "migrated.zip"
    library.export_song(song_id, archive)
    with zipfile.ZipFile(archive) as exported:
        assert json.loads(exported.read("library.json"))["song"]["version_count"] == 2
        for version_id in version_ids:
            assert (
                exported.read(f"song_versions/{version_id}/guitar.wav")
                == members["guitar.wav"]
            )
    library.delete_song(song_id)
    assert not list((root / "song_versions").iterdir())
    assert not list((root / "audio").iterdir())


def test_interrupted_migration_rolls_back_database_and_resumes(
    legacy_library, monkeypatch
):
    root, song_id, version_ids, members = legacy_library
    migrate = database.command.upgrade

    def interrupt(config, revision):
        migrate(config, revision)
        raise OSError("injected interruption before database commit")

    with monkeypatch.context() as patch:
        patch.setattr(database.command, "upgrade", interrupt)
        with pytest.raises(OSError, match="injected interruption"):
            Library(root)
    with sqlite3.connect(root / "library.sqlite3") as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 1
        assert connection.execute("SELECT count(*) FROM results").fetchone()[0] == 2
    assert not (root / "results").exists()
    library = Library(root)
    assert library.get_song(song_id).version_count == 2
    for version_id in version_ids:
        assert (
            library.song_version_artifact(version_id, ArtifactKind.GUITAR).read_bytes()
            == members["guitar.wav"]
        )


@pytest.mark.parametrize("damage", ["both_directories", "legacy_symlink"])
def test_migration_refuses_ambiguous_or_symlinked_storage(legacy_library, damage):
    root, _, version_ids, members = legacy_library
    legacy = root / "results"
    actual = legacy
    if damage == "both_directories":
        (root / "song_versions").mkdir()
    else:
        actual = root.parent / "external-results"
        legacy.rename(actual)
        legacy.symlink_to(actual, target_is_directory=True)
    with pytest.raises(CorruptLibrary):
        Library(root)
    with sqlite3.connect(root / "library.sqlite3") as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 1
        assert connection.execute("SELECT count(*) FROM results").fetchone()[0] == 2
    assert (actual / version_ids[0] / "guitar.wav").read_bytes() == members[
        "guitar.wav"
    ]


def test_song_version_cli_contract(tmp_path, saved):
    source, bundle = saved
    command = [
        sys.executable,
        "-m",
        "studio",
        "--data-dir",
        str(tmp_path / "cli-library"),
    ]
    imported = subprocess.run(
        [
            *command,
            "import-song-version",
            "--audio",
            str(source),
            "--bundle",
            str(bundle),
            "--title",
            "CLI song",
        ],
        check=True,
        capture_output=True,
        text=True,
        timeout=20,
    )
    receipt = json.loads(imported.stdout)
    assert set(receipt) == {"song_id", "song_version_id", "reused"}
    assert not receipt["reused"]
    listed = subprocess.run(
        [*command, "list"], check=True, capture_output=True, text=True, timeout=20
    )
    assert json.loads(listed.stdout)[0]["version_count"] == 1
    old = subprocess.run(
        [*command, "import-result"], capture_output=True, text=True, timeout=20
    )
    assert old.returncode == 2
    assert "invalid choice" in old.stderr


def test_studio_web_import_is_local_opt_in_and_validated(tmp_path, saved):
    source, bundle = saved
    files = {"audio": ("../../track.wav", source.read_bytes())}
    form = {"title": "Web song"}
    headers = {"Origin": "http://127.0.0.1:8000", "X-Raga-Studio": "1"}
    directory = tmp_path / "web-library"
    with TestClient(
        create_app(directory, allow_imports=True),
        base_url="http://127.0.0.1",
        client=("127.0.0.1", 1234),
    ) as client:
        assert client.get("/api/v1/capabilities").json() == {
            "imports": True,
            "models": [],
            "offline_fixture": False,
        }
        for bad in (
            {},
            {"Origin": headers["Origin"]},
            {**headers, "Origin": "https://evil.example"},
        ):
            assert (
                client.post(
                    "/api/v1/songs", headers=bad, files=files, data=form
                ).status_code
                == 403
            )
        client.headers.update(headers)
        assert (
            client.post(
                "/api/v1/songs", files={"audio": ("bad.mp3", b"bad")}, data=form
            ).status_code
            == 422
        )
        assert client.get("/api/v1/songs").json() == []
        song = client.post("/api/v1/songs", files=files, data=form).json()
        assert song["version_count"] == 0
        files["part"] = ("part.json", (bundle / "part.json").read_bytes())
        assert client.post("/api/v1/songs", files=files, data=form).status_code == 422
        files["guitar"] = ("guitar.wav", (bundle / "guitar.wav").read_bytes())
        for _ in range(2):
            paired = client.post("/api/v1/songs", files=files, data=form).json()
            assert paired["id"] == song["id"]
            assert paired["version_count"] == 1
        assert not list((directory / ".staging").iterdir())
        assert (
            client.post(f"/api/v1/songs/{song['id']}/jobs", json={}).status_code == 405
        )
    with TestClient(
        create_app(directory),
        base_url="http://127.0.0.1",
        client=("127.0.0.1", 1234),
    ) as client:
        assert client.get("/api/v1/songs").json()[0]["version_count"] == 1
        assert (
            client.post(
                "/api/v1/songs", headers=headers, files=files, data=form
            ).status_code
            == 405
        )


def test_source_only_delete_is_idempotent_and_reimport_gets_a_new_id(tmp_path, saved):
    source, _ = saved
    library = Library(tmp_path / "library")
    song = library.import_audio(source, "Source only")
    library.delete_song(song.id)
    library.delete_song(song.id)
    assert library.list_songs() == []
    assert not list((library.root / "audio").iterdir())
    replacement = library.import_audio(source, "Imported again")
    assert replacement.id != song.id
    assert library.source_audio(replacement.id).read_bytes() == source.read_bytes()


@pytest.mark.parametrize("restart", [False, True])
def test_delete_cleanup_survives_file_failure_and_retries(
    tmp_path, saved, monkeypatch, restart
):
    from sqlalchemy import select
    from sqlalchemy.orm import Session

    from studio.models import SongRecord, SongVersionRecord

    source, bundle = saved
    library = Library(tmp_path / "library")
    receipt = library.import_song_version(source, bundle, "Cleanup study")
    second = library.import_song_version(
        source, bundle, "Cleanup study", new_version=True
    )
    version = library.root / "song_versions" / receipt.song_version_id
    with monkeypatch.context() as patch:
        patch.setattr(
            "studio.store.shutil.rmtree",
            _fail_cleanup,
        )
        with pytest.raises(PermissionError):
            library.delete_song(receipt.song_id)
        assert library.list_songs() == []
        assert version.is_dir()
        with Session(library.engine) as session:
            song = session.get(SongRecord, receipt.song_id)
            assert song is not None and song.deleted_at is not None
            assert session.get(SongVersionRecord, receipt.song_version_id) is not None
            assert session.get(SongVersionRecord, second.song_version_id) is not None
        with pytest.raises(NotFound):
            library.get_song(receipt.song_id)
        with pytest.raises(NotFound):
            library.source_audio(receipt.song_id)
        with pytest.raises(NotFound):
            library.get_song_version(receipt.song_version_id)
    if restart:
        library.close()
        library = Library(tmp_path / "library")
    else:
        library.delete_song(receipt.song_id)
    assert not version.exists()
    assert not (library.root / "song_versions" / second.song_version_id).exists()
    assert not list((library.root / "audio").iterdir())
    with Session(library.engine) as session:
        assert session.scalar(select(SongRecord)) is None
        assert session.scalar(select(SongVersionRecord)) is None


def test_pending_deletion_preserves_reimported_audio(tmp_path, saved, monkeypatch):
    source, bundle = saved
    library = Library(tmp_path / "library")
    receipt = library.import_song_version(source, bundle, "Original")
    with monkeypatch.context() as patch:
        patch.setattr(
            library,
            "_finish_deletion",
            _fail_cleanup,
        )
        with pytest.raises(OSError):
            library.delete_song(receipt.song_id)
    replacement = library.import_song_version(source, bundle, "Replacement")
    library.delete_song(receipt.song_id)
    assert library.get_song(replacement.song_id).version_count == 1
    assert library.source_audio(replacement.song_id).read_bytes() == source.read_bytes()
    assert library.get_song_version(replacement.song_version_id)


@pytest.mark.parametrize("crash_point", ["directory", "commit"])
def test_process_crash_during_cleanup_resumes_with_related_rows(
    tmp_path, saved, crash_point
):
    from sqlalchemy.orm import Session

    from studio.models import SongRecord, SongVersionRecord

    source, bundle = saved
    library = Library(tmp_path / "library")
    first = library.import_song_version(source, bundle, "Crash study")
    second = library.import_song_version(
        source, bundle, "Crash study", new_version=True
    )
    program = """
import os
import shutil
import sys
from pathlib import Path
from sqlalchemy import event
from sqlalchemy.orm import Session
from studio.models import SongRecord
from studio.store import Library

library = Library(Path(sys.argv[1]))
original = shutil.rmtree
def crash_after_directory(path):
    original(path)
    os._exit(91)
def crash_before_commit(session):
    if session.get(SongRecord, sys.argv[2]) is None:
        os._exit(91)
if sys.argv[3] == "directory":
    shutil.rmtree = crash_after_directory
else:
    event.listen(Session, "before_commit", crash_before_commit)
library.delete_song(sys.argv[2])
"""
    completed = subprocess.run(
        [sys.executable, "-c", program, str(library.root), first.song_id, crash_point],
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert completed.returncode == 91, completed.stderr
    remaining = list((library.root / "song_versions").iterdir())
    assert len(remaining) == (1 if crash_point == "directory" else 0)
    with Session(library.engine) as session:
        song = session.get(SongRecord, first.song_id)
        assert song is not None and song.deleted_at is not None
        assert session.get(SongVersionRecord, first.song_version_id) is not None
        assert session.get(SongVersionRecord, second.song_version_id) is not None
    assert library.list_songs() == []
    library.close()
    library = Library(tmp_path / "library")
    assert not list((library.root / "song_versions").iterdir())
    assert not list((library.root / "audio").iterdir())
    with Session(library.engine) as session:
        assert session.get(SongRecord, first.song_id) is None
        assert session.get(SongVersionRecord, first.song_version_id) is None
        assert session.get(SongVersionRecord, second.song_version_id) is None


def test_http_delete_origin_read_only_and_pending_cleanup(tmp_path, saved, monkeypatch):
    source, bundle = saved
    root = tmp_path / "library"
    headers = {"Origin": "http://127.0.0.1:8000", "X-Raga-Studio": "1"}
    app = create_app(root, allow_imports=True)
    with TestClient(
        app, client=("127.0.0.1", 1), base_url="http://127.0.0.1:8000"
    ) as client:
        library = app.state.library
        receipt = library.import_song_version(source, bundle, "Delete via HTTP")
        url = f"/api/v1/songs/{receipt.song_id}"
        assert client.delete(url).status_code == 403
        assert (
            client.delete(
                url, headers={**headers, "Origin": "https://outside.example"}
            ).status_code
            == 403
        )
        with monkeypatch.context() as patch:
            patch.setattr(
                "studio.store.shutil.rmtree",
                _fail_cleanup,
            )
            response = client.delete(url, headers=headers)
            assert response.status_code == 503
            assert "cleanup is pending" in response.json()["detail"]
            assert str(tmp_path) not in response.text
        assert client.delete(url, headers=headers).status_code == 204
        assert client.delete(url, headers=headers).status_code == 204
        assert client.get(url).status_code == 404
        assert (
            client.get(f"/api/v1/song-versions/{receipt.song_version_id}").status_code
            == 404
        )
        assert not list((root / "song_versions").iterdir())
    with TestClient(
        create_app(root), client=("127.0.0.1", 1), base_url="http://127.0.0.1:8000"
    ) as client:
        assert client.delete(url, headers=headers).status_code == 405


def _fail_cleanup(_):
    raise PermissionError("Injected disk access failure")
