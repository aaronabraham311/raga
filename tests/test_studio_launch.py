import io
import math
import struct
import sys
import wave
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from scripts import studio_browser
from studio import __main__ as cli
from studio.launch import DEMO_MARKER, demo_directory, personal_directory
from studio.store import Library


@pytest.fixture
def launch(tmp_path, monkeypatch):
    site = tmp_path / "site"
    site.mkdir()
    (site / "index.html").write_text("Studio test shell")
    monkeypatch.setattr("studio.api.client_directory", lambda: site)
    monkeypatch.setattr(studio_browser, "client_directory", lambda: site)
    monkeypatch.setenv("RAGA_DATA_DIR", str(tmp_path / "personal"))
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)


def test_default_start_imports_and_persists_without_demo_or_inference(
    tmp_path, monkeypatch, launch
):
    audio = io.BytesIO()
    with wave.open(audio, "wb") as output:
        output.setparams((1, 2, 22050, 0, "NONE", "not compressed"))
        output.writeframes(
            b"".join(
                struct.pack("<h", round(4000 * math.sin(2 * math.pi * 220 * n / 22050)))
                for n in range(22050)
            )
        )
    starts = []

    def first_start(app, **options):
        starts.append("import")
        assert options["port"] == 8000
        with TestClient(
            app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 1)
        ) as client:
            assert client.get("/").text == "Studio test shell"
            assert client.get("/api/v1/capabilities").json() == {
                "imports": True,
                "models": [],
                "offline_fixture": False,
            }
            assert client.get("/api/v1/songs").json() == []
            response = client.post(
                "/api/v1/songs",
                headers={"Origin": "http://127.0.0.1:8000", "X-Raga-Studio": "1"},
                data={"title": "My own song"},
                files={"audio": ("song.wav", audio.getvalue())},
            )
            assert response.status_code == 200, response.text

    monkeypatch.setattr(sys, "argv", ["studio"])
    monkeypatch.setattr(cli.uvicorn, "run", first_start)
    cli.main()
    assert starts == ["import"]

    def restart(app, **options):
        starts.append("restart")
        with TestClient(
            app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 1)
        ) as client:
            assert client.get("/api/v1/songs").json()[0]["title"] == "My own song"
            assert app.state.jobs is None

    monkeypatch.setattr(cli.uvicorn, "run", restart)
    cli.main()
    assert starts == ["import", "restart"]
    assert not (tmp_path / "personal" / DEMO_MARKER).exists()


def test_personal_model_enables_real_idle_worker(tmp_path, monkeypatch, launch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "unused-test-key")
    monkeypatch.setattr(sys, "argv", ["studio", "start", "--model", "test/model"])

    def inspect(app, **options):
        with TestClient(
            app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 1)
        ) as client:
            config = client.get("/api/v1/capabilities").json()
            assert config["offline_fixture"] is False
            assert config["models"][0]["model_id"] == "test/model"
            assert app.state.jobs.thread.is_alive()
            assert client.get("/api/v1/songs").json() == []

    monkeypatch.setattr(cli.uvicorn, "run", inspect)
    cli.main()


def test_personal_model_requires_key_before_startup(monkeypatch, launch):
    monkeypatch.setattr(sys, "argv", ["studio", "start", "--model", "test/model"])
    with pytest.raises(SystemExit, match="2"):
        cli.main()


def test_personal_start_discovers_all_catalog_pairs_with_key(
    tmp_path, monkeypatch, launch
):
    from runner.arrangement.schemas import ModelConfig

    models = [
        ModelConfig(model_id=f"test/model-{n}", reasoning_effort="high")
        for n in range(40)
    ]
    models.append(ModelConfig(model_id="openai/gpt-6.3-astra"))
    monkeypatch.setenv("OPENROUTER_API_KEY", "unused-test-key")
    monkeypatch.setattr(cli, "available_models", lambda: models)
    monkeypatch.setattr(sys, "argv", ["studio", "start"])

    def inspect(app, **options):
        with TestClient(
            app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 1)
        ) as client:
            assert client.get("/api/v1/capabilities").json()["models"] == [
                m.model_dump() for m in models
            ]
            assert client.get("/api/v1/songs").json() == []

    monkeypatch.setattr(cli.uvicorn, "run", inspect)
    cli.main()


def test_catalog_failure_still_opens_saved_library(monkeypatch, launch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "unused-test-key")
    monkeypatch.setattr(sys, "argv", ["studio", "start"])

    def fail():
        raise OSError("Catalog offline")

    def inspect(app, **options):
        with TestClient(
            app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 1)
        ) as client:
            assert client.get("/api/v1/capabilities").json()["models"] == []
            assert client.get("/api/v1/songs").status_code == 200

    monkeypatch.setattr(cli, "available_models", fail)
    monkeypatch.setattr(cli.uvicorn, "run", inspect)
    cli.main()


def test_demo_entrypoint_is_temporary_and_does_not_touch_personal(
    tmp_path, monkeypatch, launch
):
    personal = tmp_path / "personal"
    personal.mkdir()
    sentinel = personal / "my-song.wav"
    sentinel.write_bytes(b"private recording")
    directories: list[Path] = []

    def inspect(app, **options):
        assert options["port"] == 8136
        with TestClient(
            app, base_url="http://127.0.0.1:8136", client=("127.0.0.1", 1)
        ) as client:
            assert client.get("/api/v1/capabilities").json()["offline_fixture"] is True
            songs = client.get("/api/v1/songs").json()
            assert {song["title"] for song in songs} == set(studio_browser.TITLES)
            directories.append(app.state.library.root.parent)

    monkeypatch.setattr(sys, "argv", ["studio", "demo", "--port", "8136"])
    monkeypatch.setattr(cli.uvicorn, "run", inspect)
    cli.main()
    assert not directories[0].exists()
    assert list(personal.iterdir()) == [sentinel]
    assert sentinel.read_bytes() == b"private recording"


def test_retained_demo_restarts_without_duplicate_versions(
    tmp_path, monkeypatch, launch
):
    root = tmp_path / "demo"
    snapshots = []

    def inspect(app, **options):
        with TestClient(
            app, base_url="http://127.0.0.1:8135", client=("127.0.0.1", 1)
        ) as client:
            snapshots.append(client.get("/api/v1/songs").json())

    monkeypatch.setattr(sys, "argv", ["studio", "--data-dir", str(root), "demo"])
    monkeypatch.setattr(cli.uvicorn, "run", inspect)
    cli.main()
    cli.main()
    assert snapshots[0] == snapshots[1]
    library = Library(root / "library")
    assert len(library.list_songs()) == 8
    library.close()


@pytest.mark.parametrize("entrypoint", ["studio", "legacy"])
def test_demo_reports_assigned_port_and_accepts_its_origin(
    monkeypatch, launch, capsys, entrypoint
):
    ports = []

    def inspect(app, **options):
        port = options["port"]
        assert 0 < port <= 65535
        ports.append(port)
        origin = f"http://127.0.0.1:{port}"
        with TestClient(app, base_url=origin, client=("127.0.0.1", 1)) as client:
            response = client.get("/api/v1/capabilities", headers={"Origin": origin})
            assert response.status_code == 200
            assert response.json()["offline_fixture"] is True

    monkeypatch.setattr(cli.uvicorn, "run", inspect)
    if entrypoint == "studio":
        monkeypatch.setattr(sys, "argv", ["studio", "demo", "--port", "0"])
        cli.main()
    else:
        monkeypatch.setattr(sys, "argv", ["studio_browser", "--port", "0"])
        studio_browser.main()
    assert len(ports) == 1
    output = capsys.readouterr().out
    assert f"RAGA_FIXTURE_URL=http://127.0.0.1:{ports[0]}" in output
    assert f"Open http://127.0.0.1:{ports[0]}" in output


@pytest.mark.parametrize("target", ["personal", "personal/nested", "."])
def test_demo_rejects_personal_overlap(tmp_path, monkeypatch, target):
    monkeypatch.setenv("RAGA_DATA_DIR", str(tmp_path / "personal"))
    with pytest.raises(ValueError, match="separate"):
        demo_directory(tmp_path / target)
    assert not (tmp_path / "personal").exists()


def test_unmarked_library_is_preserved_and_personal_rejects_demo(tmp_path, monkeypatch):
    monkeypatch.setenv("RAGA_DATA_DIR", str(tmp_path / "personal"))
    unknown = tmp_path / "existing"
    unknown.mkdir()
    (unknown / "song.wav").write_bytes(b"keep me")
    with pytest.raises(ValueError, match="empty"):
        demo_directory(unknown)
    assert (unknown / "song.wav").read_bytes() == b"keep me"
    assert not (unknown / DEMO_MARKER).exists()
    demo = demo_directory(tmp_path / "demo")
    with pytest.raises(ValueError, match="demo library"):
        personal_directory(demo / "library")
