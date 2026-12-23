import math
import struct
import wave
from functools import partial
from unittest.mock import Mock
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from runner.arrangement.schemas import ArrangementConfig, ModelConfig
from studio import preflight
from studio.api import create_app
from studio.jobs import Jobs
from studio.schemas import GenerationConfiguration, JobRequest, WorkerSettings
from studio.store import Library
from studio.worker import GenerationWorker, execute_job, runtime_revision

MODEL = ModelConfig(model_id="test/audio")
HEADERS = {"Origin": "http://127.0.0.1:8000", "X-Raga-Studio": "1"}


def endpoint(tag="provider", **changes):
    return {
        "tag": tag,
        "status": 0,
        "context_length": 200000,
        "max_prompt_tokens": 180000,
        "max_completion_tokens": 20000,
        "supported_parameters": ["max_tokens", "reasoning"],
        "pricing": {"prompt": "0.000001", "completion": "0.000002"},
        **changes,
    }


class Metadata:
    def __init__(self, routes=None):
        self.routes = [endpoint()] if routes is None else routes
        self.efforts = ["low", "high"]
        self.calls = []

    def __call__(self, path, **kwargs):
        self.calls.append(path)
        architecture = {
            "input_modalities": ["text", "audio"],
            "output_modalities": ["text"],
        }
        if path == "models":
            return {
                "data": [
                    {
                        "id": MODEL.model_id,
                        "architecture": architecture,
                        "endpoints": ["/api/v1/responses"],
                        "reasoning": {"supported_efforts": self.efforts},
                        "pricing": {"prompt": "0.000001", "completion": "0.000002"},
                    }
                ]
            }
        assert path == "models/test/audio/endpoints"
        return {
            "data": {
                "id": MODEL.model_id,
                "architecture": architecture,
                "endpoints": self.routes,
            }
        }


@pytest.fixture
def audio(tmp_path):
    path = tmp_path / "source.wav"
    with wave.open(str(path), "wb") as output:
        output.setparams((1, 2, 22050, 0, "NONE", "not compressed"))
        output.writeframes(
            b"".join(
                struct.pack("<h", round(5000 * math.sin(i * 2 * math.pi * 220 / 22050)))
                for i in range(22050)
            )
        )
    return path


@pytest.mark.parametrize(
    "change,reason",
    [
        ({"max_completion_tokens": 1024}, "output tokens"),
        ({"context_length": 16384}, "context window"),
        ({"max_prompt_tokens": 0}, "context window"),
        ({"supported_parameters": ["max_tokens"]}, "reasoning"),
        ({"supported_parameters": ["reasoning"]}, "output-token"),
        ({"status": -1}, "unavailable"),
        (
            {
                "pricing": {
                    "prompt": "0.000001",
                    "completion": "0.000002",
                    "request": "0.01",
                }
            },
            "price restrictions",
        ),
        ({"pricing": {"prompt": "0.1", "completion": "0.2"}}, "price restrictions"),
    ],
)
def test_known_route_incompatibilities_are_rejected(audio, change, reason):
    with pytest.raises(preflight.IncompatibleGeneration, match=reason):
        preflight.check_generation(
            MODEL, ArrangementConfig(), audio, Metadata([endpoint(**change)])
        )


def test_constraints_must_be_satisfied_by_one_route_and_provider_pin(audio):
    metadata = Metadata(
        [
            endpoint("one", max_completion_tokens=1024),
            endpoint("two", supported_parameters=["max_tokens"]),
        ]
    )
    with pytest.raises(preflight.IncompatibleGeneration, match="No provider route"):
        preflight.check_generation(MODEL, ArrangementConfig(), audio, metadata)
    metadata.routes.append(endpoint("good/region"))
    selected = preflight.check_generation(MODEL, ArrangementConfig(), audio, metadata)
    assert selected.allowed == ["good/region"]
    with pytest.raises(preflight.IncompatibleGeneration):
        preflight.check_generation(
            MODEL.model_copy(update={"provider": "one"}),
            ArrangementConfig(),
            audio,
            metadata,
        )
    assert preflight.check_generation(
        MODEL.model_copy(update={"provider": "good"}),
        ArrangementConfig(),
        audio,
        metadata,
    ).allowed == ["good/region"]


def test_bad_descendant_routes_are_excluded_and_duplicate_tags_fail_closed(audio):
    metadata = Metadata(
        [endpoint("provider"), endpoint("provider/short", max_completion_tokens=100)]
    )
    result = preflight.check_generation(MODEL, ArrangementConfig(), audio, metadata)
    assert result.allowed == ["provider"] and result.ignored == ["provider/short"]
    metadata.routes.append(endpoint("provider", max_completion_tokens=100))
    with pytest.raises(preflight.IncompatibleGeneration):
        preflight.check_generation(MODEL, ArrangementConfig(), audio, metadata)


def test_metadata_failure_and_stale_reasoning_do_not_pass(audio):
    metadata = Metadata()
    metadata.efforts = ["high"]
    with pytest.raises(preflight.IncompatibleGeneration, match="reasoning level"):
        preflight.check_generation(MODEL, ArrangementConfig(), audio, metadata)
    broken = Mock(side_effect=OSError("private-provider-diagnostics"))
    with pytest.raises(
        preflight.PreflightUnavailable, match="Could not verify"
    ) as error:
        preflight.check_generation(MODEL, ArrangementConfig(), audio, broken)
    assert "private-provider" not in str(error.value)


def test_silent_or_corrupt_recording_blocks_before_metadata(audio):
    raw = bytearray(audio.read_bytes())
    raw[44:] = bytes(len(raw) - 44)
    audio.write_bytes(raw)
    metadata = Mock()
    with pytest.raises(preflight.IncompatibleGeneration, match="silent"):
        preflight.check_generation(MODEL, ArrangementConfig(), audio, metadata)
    audio.write_bytes(b"bad WAV")
    with pytest.raises(preflight.IncompatibleGeneration, match="recording limits"):
        preflight.check_generation(MODEL, ArrangementConfig(), audio, metadata)
    metadata.assert_not_called()


def test_recording_duration_and_byte_limits_are_checked_locally(audio, monkeypatch):
    metadata = Mock()
    with wave.open(str(audio), "wb") as output:
        output.setparams((1, 2, 22050, 0, "NONE", "not compressed"))
        output.writeframes(b"\x01\x00" * (22050 * 901))
    with pytest.raises(preflight.IncompatibleGeneration, match="recording limits"):
        preflight.check_generation(MODEL, ArrangementConfig(), audio, metadata)
    metadata.assert_not_called()
    with wave.open(str(audio), "wb") as output:
        output.setparams((1, 2, 22050, 0, "NONE", "not compressed"))
        output.writeframes(b"\x01\x00" * (22050 * 31))
    assert preflight.check_generation(
        MODEL, ArrangementConfig(), audio, Metadata()
    ).allowed == ["provider"]
    monkeypatch.setattr(preflight, "MAX_UPLOAD_BYTES", audio.stat().st_size - 1)
    with pytest.raises(preflight.IncompatibleGeneration, match="recording limits"):
        preflight.check_generation(MODEL, ArrangementConfig(), audio, metadata)
    metadata.assert_not_called()


def test_preflight_and_direct_job_submission_block_without_enqueuing(
    tmp_path, monkeypatch, audio
):
    metadata = Metadata([endpoint(max_completion_tokens=1024)])
    execute = Mock()
    monkeypatch.setattr("studio.worker.api", metadata)
    monkeypatch.setattr(
        "studio.api.GenerationWorker", partial(GenerationWorker, execute=execute)
    )
    app = create_app(
        tmp_path / "library",
        allow_imports=True,
        generation=WorkerSettings(models=[MODEL]),
    )
    with TestClient(
        app, client=("127.0.0.1", 1), base_url="http://127.0.0.1:8000"
    ) as client:
        client.headers.update(HEADERS)
        song = client.post(
            "/api/v1/songs",
            data={"title": "Preflight recording"},
            files={"audio": ("song.wav", audio.read_bytes())},
        ).json()
        root = "/api/v1/songs/" + song["id"]
        check = client.post(root + "/preflight", json={"model": MODEL.model_dump()})
        assert check.status_code == 200
        assert check.json()["compatible"] is False
        payload = JobRequest(
            request_id=str(uuid4()), model=MODEL, regenerate=False
        ).model_dump()
        response = client.post(root + "/jobs", json=payload)
        assert (
            response.status_code == 422 and "output tokens" in response.json()["detail"]
        )
        assert client.get("/api/v1/jobs").json() == []
        assert client.get(root).json()["version_count"] == 0
        execute.assert_not_called()
        metadata.routes = [endpoint()]
        assert (
            client.post(root + "/preflight", json={"model": MODEL.model_dump()}).json()[
                "compatible"
            ]
            is True
        )
        metadata.routes = []
        assert client.post(root + "/jobs", json=payload).status_code == 422
        assert client.get("/api/v1/jobs").json() == []
        metadata_failure = Mock(side_effect=OSError("offline"))
        app.state.jobs.catalog_transport = metadata_failure
        assert (
            client.post(
                root + "/preflight", json={"model": MODEL.model_dump()}
            ).status_code
            == 503
        )
        assert client.post(root + "/jobs", json=payload).status_code == 503
        execute.assert_not_called()


def test_queued_job_rechecks_routes_before_sandbox_or_paid_request(
    tmp_path, monkeypatch, audio
):
    library = Library(tmp_path / "library")
    song = library.import_audio(audio, "Queued recording")
    jobs = Jobs(library)
    job = jobs.submit(
        song.id,
        JobRequest(request_id=str(uuid4()), model=MODEL, regenerate=False),
        GenerationConfiguration(
            model=MODEL,
            arrangement=ArrangementConfig(),
            runtime_revision=runtime_revision(),
        ),
    )
    metadata = Metadata([])
    monkeypatch.setattr("studio.worker.api", metadata)
    sandbox = Mock()
    monkeypatch.setattr("runner.arranger.ModalSandbox.create", sandbox)
    with pytest.raises(preflight.IncompatibleGeneration):
        execute_job(library, jobs.get(job.id), lambda: False)
    sandbox.assert_not_called()
    assert not list((library.root / "jobs").glob("*/attempt/requests/*"))
    assert metadata.calls == ["models", "models/test/audio/endpoints"]
