import io
import json
import math
import struct
import threading
import time
import wave
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from runner.arrangement.performance import publish_result
from runner.arrangement.schemas import ArrangementConfig, ArrangementStep, ModelConfig
from runner.enums import ArrangementStage
from scripts.studio_worker_fixture import fixture_catalog, fixture_job
from studio.api import create_app
from studio.enums import BillingStatus, JobStatus, SongVersionOrigin
from studio.jobs import Jobs
from studio.models import JobRecord
from studio.schemas import GenerationConfiguration, JobRequest, WorkerSettings
from studio.store import Conflict, Library
from studio.worker import GenerationWorker, runtime_revision

MODEL = ModelConfig(model_id="fixture/acoustic")
SETTINGS = WorkerSettings(models=[MODEL])
HEADERS = {"Origin": "http://127.0.0.1:8000", "X-Raga-Studio": "1"}


@pytest.fixture(autouse=True)
def provider_metadata(monkeypatch):
    monkeypatch.setattr("studio.worker.api", fixture_catalog)


def synthetic_wav():
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as stream:
        stream.setparams((1, 2, 22050, 0, "NONE", "not compressed"))
        stream.writeframes(
            b"".join(
                struct.pack("<h", round(5000 * math.sin(i * 2 * math.pi * 220 / 22050)))
                for i in range(22050)
            )
        )
    return buffer.getvalue()


def request(**changes):
    return JobRequest(
        request_id=str(uuid4()), model=MODEL, budget_usd=1.0, regenerate=False
    ).model_copy(update=changes)


def setup_song(tmp_path):
    source = tmp_path / "source.wav"
    source.write_bytes(synthetic_wav())
    library = Library(tmp_path / "library")
    song = library.import_audio(source, "Worker study")
    jobs = Jobs(library)
    configuration = GenerationConfiguration(
        model=MODEL,
        arrangement=ArrangementConfig(),
        runtime_revision=runtime_revision(),
    )
    return library, song.id, jobs, configuration


def wait_for(worker, job_id, status):
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        job = worker.get(job_id)
        if job.status == status:
            return job
        time.sleep(0.02)
    pytest.fail(f"Job stayed {worker.get(job_id)}")


def test_missing_audio_decoder_returns_unavailable_without_saving_song(
    tmp_path, monkeypatch
):
    monkeypatch.setattr("runner.arrangement.audio.shutil.which", lambda _: None)
    source = bytearray(synthetic_wav())
    struct.pack_into("<I", source, 24, 11025)
    struct.pack_into("<I", source, 28, 22050)
    app = create_app(tmp_path / "library", allow_imports=True)
    with TestClient(
        app, client=("127.0.0.1", 1), base_url="http://127.0.0.1:8000"
    ) as client:
        response = client.post(
            "/api/v1/songs",
            headers=HEADERS,
            data={"title": "Needs conversion"},
            files={"audio": ("song.wav", bytes(source))},
        )
        assert response.status_code == 503
        assert str(tmp_path) not in response.text
        assert client.get("/api/v1/songs").json() == []


@pytest.mark.parametrize("cap", [None, 1.0])
def test_real_worker_api_import_generate_reopen_and_no_duplicate_dispatch(
    tmp_path, monkeypatch, cap
):
    monkeypatch.setattr(
        "studio.api.GenerationWorker", partial(GenerationWorker, execute=fixture_job)
    )
    directory = tmp_path / "library"
    app = create_app(directory, allow_imports=True, generation=SETTINGS)
    with TestClient(
        app,
        client=("127.0.0.1", 1),
        base_url="http://127.0.0.1:8000",
    ) as client:
        client.headers.update(HEADERS)
        assert (
            client.get("/api/v1/capabilities").json()["models"][0]["model_id"]
            == MODEL.model_id
        )
        bad = client.post(
            "/api/v1/songs",
            data={"title": "Broken"},
            files={"audio": ("bad.wav", b"bad")},
        )
        assert bad.status_code == 422
        assert not list((directory / "jobs").iterdir())
        song = client.post(
            "/api/v1/songs",
            data={"title": "Worker study"},
            files={"audio": ("source.wav", synthetic_wav())},
        ).json()
        body = request(budget_usd=cap).model_dump(mode="json", exclude_none=True)
        endpoint = f"/api/v1/songs/{song['id']}/jobs"
        first = client.post(endpoint, json=body)
        assert first.status_code == 200
        job_id = first.json()["id"]
        assert client.post(endpoint, json=body).json()["id"] == job_id
        worker = app.state.jobs
        job = wait_for(worker, job_id, JobStatus.COMPLETED)
        assert job.billing_status == BillingStatus.KNOWN and job.cost_usd == 0
        assert job.cleanup_confirmed is True
        assert job.finished_at >= job.created_at
        elapsed = json.loads(
            (directory / "jobs" / job_id / "attempt/session.json").read_text()
        )["elapsed_seconds"]
        summary = client.get("/api/v1/jobs").json()[0]
        assert summary["id"] == job_id
        assert summary["cost_usd"] == 0
        assert summary["duration_seconds"] == job.duration_seconds == elapsed > 0
        assert worker.jobs.get(job_id).submission.budget_usd == cap
        for ledger in (directory / "jobs" / job_id).rglob("ledger.json"):
            entries = json.loads(ledger.read_text())
            assert entries
            assert all(
                ("reserved" in row) == (cap is not None) for row in entries.values()
            )
        assert job.narration[-1].text == "Guitar part submitted for final checks."
        version_id = job.song_version_id
        version = client.get(f"/api/v1/song-versions/{version_id}").json()
        assert version["provenance"]["origin"] == SongVersionOrigin.GENERATED
        assert len(version["performance"]["events"]) > 0
        assert (
            client.get(
                version["artifacts"]["guitar"], headers={"Range": "bytes=0-15"}
            ).status_code
            == 206
        )
        receipt_paths = list((directory / "jobs").glob("*/attempt/requests/*.response"))
        assert len(receipt_paths) == 1
        # Different request, same recording/configuration: reuse, no dispatch.
        reused = client.post(endpoint, json=request().model_dump(mode="json")).json()
        assert (
            reused["status"] == "completed" and reused["song_version_id"] == version_id
        )
        regenerated = client.post(
            endpoint, json=request(regenerate=True).model_dump(mode="json")
        ).json()
        newer = wait_for(worker, regenerated["id"], JobStatus.COMPLETED)
        assert newer.song_version_id != version_id
        assert client.get(f"/api/v1/songs/{song['id']}").json()["version_count"] == 2
        assert (
            len(list((directory / "jobs").glob("*/attempt/requests/*.response"))) == 2
        )
    # Reopening read-only needs neither the worker nor credentials.
    (directory / "jobs" / job_id / "attempt/session.json").unlink()
    with TestClient(
        create_app(directory), client=("127.0.0.1", 1), base_url="http://127.0.0.1:8000"
    ) as client:
        job_url = f"/api/v1/jobs/{job_id}"
        saved = client.get(job_url).json()
        assert saved["status"] == "completed"
        assert saved["duration_seconds"] == elapsed
        summaries = {row["id"]: row for row in client.get("/api/v1/jobs").json()}
        assert summaries[job_id]["duration_seconds"] == elapsed
        assert summaries[reused["id"]]["duration_seconds"] == 0
        assert summaries[reused["id"]]["cost_usd"] == 0
        stream = client.get(job_url + "/events")
        assert stream.headers["content-type"].startswith("text/event-stream")
        assert [
            json.loads(line[6:])
            for line in stream.text.splitlines()
            if line.startswith("data: ")
        ] == [saved]
        assert client.get("/api/v1/jobs/" + "0" * 32 + "/events").status_code == 404
        assert client.get(f"/api/v1/song-versions/{version_id}").json() == version
        assert (
            len(list((directory / "jobs").glob("*/attempt/requests/*.response"))) == 2
        )


def test_concurrent_idempotency_claims_and_conflicting_request_id(tmp_path):
    library, song_id, jobs, config = setup_song(tmp_path)
    body = request()
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda _: jobs.submit(song_id, body, config), range(4)))
        assert len({job.id for job in results}) == 1
        claims = list(pool.map(lambda _: jobs.claim(), range(4)))
    assert sum(job is not None for job in claims) == 1
    with pytest.raises(Conflict, match="different work"):
        jobs.submit(song_id, body.model_copy(update={"budget_usd": 2.0}), config)
    with pytest.raises(Conflict, match="active"):
        jobs.submit(song_id, request(), config)
    with pytest.raises(Conflict, match="active"):
        library.delete_song(song_id)
    jobs.cancel(results[0].id)
    with pytest.raises(Conflict):
        library.delete_song(song_id)
    jobs.finish(results[0].id, JobStatus.CANCELLED)
    library.delete_song(song_id)


def test_exclusive_worker_and_queued_cancel_never_executes(tmp_path):
    library, song_id, jobs, config = setup_song(tmp_path)
    queued = jobs.submit(song_id, request(), config)
    assert jobs.cancel(queued.id).status == JobStatus.CANCELLED
    calls = []
    worker = GenerationWorker(
        library, SETTINGS, execute=lambda *args: calls.append(args)
    )
    worker.start()
    other = GenerationWorker(Library(library.root), SETTINGS)
    try:
        with pytest.raises(BlockingIOError):
            other.start()
        assert jobs.claim() is None and not calls
    finally:
        worker.close()
        other.close()


def test_running_cancel_waits_for_boundary_and_suppresses_publication(tmp_path):
    library, song_id, _, _ = setup_song(tmp_path)
    entered, release = threading.Event(), threading.Event()

    def executing(library, job, cancelled, progress, notify):
        entered.set()
        assert release.wait(5)
        assert cancelled()
        directory = library.root / "jobs" / job.id / "attempt"
        directory.mkdir()
        publish_result(
            b'{"capo": 0, "guide": "Fixture", "events": [[0.1, 1, 0, 0.2, 0.5]], "measures": [{"start": 0, "end": 1, "numerator": 4, "denominator": 4}]}',
            1.0,
            directory / "result",
        )

    worker = GenerationWorker(library, SETTINGS, execute=executing)
    worker.start()
    try:
        job = worker.submit(song_id, request())
        assert entered.wait(5)
        pending = worker.cancel(job.id)
        assert pending.status == JobStatus.RUNNING and pending.cancel_requested
        release.set()
        cancelled = wait_for(worker, job.id, JobStatus.CANCELLED)
        assert cancelled.song_version_id is None
        assert library.get_song(song_id).version_count == 0
    finally:
        release.set()
        worker.close()


@pytest.mark.parametrize("accepted", [False, True])
def test_restart_recovers_accepted_bundle_or_marks_interrupted_without_dispatch(
    tmp_path, accepted
):
    library, song_id, jobs, config = setup_song(tmp_path)
    job = jobs.submit(song_id, request(), config)
    stored = jobs.claim()
    if accepted:
        fixture_job(library, stored, lambda: False)
    calls = []
    worker = GenerationWorker(
        library, SETTINGS, execute=lambda *args: calls.append(args)
    )
    worker.start()
    try:
        recovered = worker.get(job.id)
        assert recovered.status == (
            JobStatus.COMPLETED if accepted else JobStatus.INTERRUPTED
        )
        if accepted:
            elapsed = json.loads(
                (jobs.directory(job.id) / "attempt/session.json").read_text()
            )["elapsed_seconds"]
            assert recovered.duration_seconds == elapsed > 0
        else:
            assert recovered.duration_seconds == 0
        assert not calls
        assert library.get_song(song_id).version_count == int(accepted)
        assert jobs.claim() is None
    finally:
        worker.close()


def test_recorded_duration_survives_unknown_billing_and_missing_attempt_log(tmp_path):
    library, song_id, jobs, config = setup_song(tmp_path)
    job = jobs.submit(song_id, request(), config)
    assert job.duration_seconds == 0
    jobs.claim()
    with library._write() as session:
        row = session.get(JobRecord, job.id)
        assert row is not None
        row.duration_seconds = 180
    directory = jobs.directory(job.id)
    attempt = directory / "attempt/session.json"
    attempt.parent.mkdir(parents=True)
    attempt.write_text('{"elapsed_seconds":12.5,"sandbox_cleanup_confirmed":true}')
    ledger = directory / "ledger.json"
    ledger.write_text("invalid")
    jobs.record_accounting(job.id)
    saved = jobs.get(job.id)
    assert saved.billing_status == BillingStatus.UNKNOWN
    assert saved.cost_usd is None
    assert saved.duration_seconds == 12.5

    attempt.unlink()
    ledger.write_text('{"request":{"cost":0.25,"state":"settled"}}')
    jobs.record_accounting(job.id)
    saved = jobs.get(job.id)
    assert saved.billing_status == BillingStatus.KNOWN
    assert saved.cost_usd == 0.25
    assert saved.duration_seconds == 12.5
    assert jobs.list_jobs()[0].duration_seconds == 12.5
    library.close()


def test_unknown_billing_blocks_new_and_already_queued_work_until_manual_reconciliation(
    tmp_path,
):
    library, song_id, jobs, config = setup_song(tmp_path)
    first = jobs.submit(song_id, request(), config)
    jobs.claim()
    root = jobs.directory(first.id)
    root.mkdir()
    (root / "ledger.json").write_text(
        json.dumps({"request": {"reserved": 0.5, "cost": None, "state": "pending"}})
    )
    jobs.recover()
    assert jobs.get(first.id).billing_status == BillingStatus.UNKNOWN
    with pytest.raises(Conflict, match="billing"):
        jobs.submit(song_id, request(), config)
    with pytest.raises(Conflict):
        library.delete_song(song_id)
    assert jobs.claim() is None
    jobs.reconcile(first.id, 0.12)
    assert jobs.get(first.id).cost_usd == 0.12
    assert jobs.get(first.id).status == JobStatus.INTERRUPTED
    assert json.loads((root / "ledger.json").read_text())["request"]["cost"] is None
    assert jobs.submit(song_id, request(), config).status == JobStatus.QUEUED


def test_failure_is_safe_and_does_not_expose_paths_or_secrets(tmp_path):
    library, song_id, _, _ = setup_song(tmp_path)

    def broken(*args):
        raise RuntimeError("/Users/private/song.wav secret-provider-text")

    worker = GenerationWorker(library, SETTINGS, execute=broken)
    worker.start()
    try:
        job = worker.submit(song_id, request())
        failed = wait_for(worker, job.id, JobStatus.FAILED)
        assert "private" not in failed.model_dump_json()
        assert "secret-provider-text" not in failed.model_dump_json()
        assert (
            failed.cost_usd == 0 and failed.billing_status == BillingStatus.NOT_STARTED
        )
    finally:
        worker.close()


def test_restart_rejects_result_from_wrong_source_and_preserves_previous_version(
    tmp_path,
):
    library, song_id, jobs, config = setup_song(tmp_path)
    job = jobs.submit(song_id, request(), config)
    stored = jobs.claim()
    fixture_job(library, stored, lambda: False)
    session_file = jobs.directory(job.id) / "attempt/session.json"
    metadata = json.loads(session_file.read_text())
    metadata["source_sha256"] = "f" * 64
    session_file.write_text(json.dumps(metadata))
    jobs.recover()
    assert jobs.get(job.id).status == JobStatus.INTERRUPTED
    assert library.get_song(song_id).version_count == 0
    assert (jobs.directory(job.id) / "attempt/result/guitar.wav").exists()


def test_runtime_cancellation_after_paid_reply_prevents_python_execution(
    tmp_path, monkeypatch
):
    from runner import arranger
    from scripts.studio_worker_fixture import FixtureSandbox, FixtureStudio

    stopped = threading.Event()
    executions = []

    class Studio(FixtureStudio):
        def execute(self, code):
            executions.append(code)
            return super().execute(code)

    def paid_reply(*args):
        stopped.set()
        return "```python\npass\n```", "paid-response"

    monkeypatch.setattr(arranger, "ModalStudio", Studio)
    with pytest.raises(KeyboardInterrupt):
        arranger.run_arrangement(
            synthetic_wav(),
            "test",
            tmp_path / "attempt",
            paid_reply,
            cancelled=stopped.is_set,
            create_sandbox=FixtureSandbox,
        )
    assert not executions
    metadata = json.loads((tmp_path / "attempt/session.json").read_text())
    assert (
        metadata["status"] == "cancelled"
        and metadata["sandbox_cleanup_confirmed"] is True
    )


def test_conflicting_orphan_bundle_is_never_deleted_or_overwritten(tmp_path):
    library, song_id, jobs, config = setup_song(tmp_path)
    job = jobs.submit(song_id, request(), config)
    stored = jobs.claim()
    fixture_job(library, stored, lambda: False)
    orphan = library.root / "song_versions" / job.id
    orphan.mkdir()
    original = b"private existing result"
    (orphan / "part.json").write_bytes(original)
    jobs.recover()
    assert jobs.get(job.id).status == JobStatus.INTERRUPTED
    assert (orphan / "part.json").read_bytes() == original


def test_restart_reuses_identical_bundle_left_before_database_commit(
    tmp_path, monkeypatch
):
    from contextlib import contextmanager

    library, song_id, jobs, config = setup_song(tmp_path)
    job = jobs.submit(song_id, request(), config)
    fixture_job(library, jobs.claim(), lambda: False)
    write = library._write

    @contextmanager
    def interrupted_commit():
        with write() as session:
            yield session
            raise RuntimeError("Injected stop before commit")

    with monkeypatch.context() as local:
        local.setattr(library, "_write", interrupted_commit)
        with pytest.raises(RuntimeError, match="before commit"):
            jobs.publish(job.id)
    orphan = library.root / "song_versions" / job.id
    original = (orphan / "guitar.wav").read_bytes()
    assert library.get_song(song_id).version_count == 0
    jobs.recover()
    assert jobs.get(job.id).status == JobStatus.COMPLETED
    assert library.get_song(song_id).version_count == 1
    assert (orphan / "guitar.wav").read_bytes() == original


def test_accepted_part_remains_playable_after_cleanup_failure(tmp_path):
    library, song_id, _, _ = setup_song(tmp_path)

    def cleanup_failure(library, job, cancelled, progress, notify):
        fixture_job(library, job, cancelled)
        path = library.root / "jobs" / job.id / "attempt/session.json"
        metadata = json.loads(path.read_text())
        metadata["sandbox_cleanup_confirmed"] = False
        path.write_text(json.dumps(metadata))
        raise RuntimeError("Injected teardown failure after accepted submission")

    worker = GenerationWorker(library, SETTINGS, execute=cleanup_failure)
    worker.start()
    try:
        job = worker.submit(song_id, request())
        completed = wait_for(worker, job.id, JobStatus.COMPLETED)
        assert completed.cleanup_confirmed is False
        assert library.get_song_version(completed.song_version_id).performance.events
    finally:
        worker.close()


def test_provider_credit_rejection_is_actionable_without_automatic_retry(tmp_path):
    from runner.arrangement.model import ProviderRejected

    library, song_id, _, _ = setup_song(tmp_path)
    calls = []

    def rejected(*args):
        calls.append(1)
        raise ProviderRejected(402)

    worker = GenerationWorker(library, SETTINGS, execute=rejected)
    worker.start()
    try:
        job = worker.submit(song_id, request())
        failed = wait_for(worker, job.id, JobStatus.FAILED)
        assert "HTTP 402" in failed.message and "in-flight" in failed.message
        assert calls == [1] and failed.cost_usd == 0
    finally:
        worker.close()


def test_job_events_replay_only_recent_public_activity_and_stop_on_failure(
    tmp_path, monkeypatch
):
    library, song_id, _, _ = setup_song(tmp_path)
    library.close()
    ready, release = threading.Event(), threading.Event()

    def execute(library, job, cancelled, progress, notify):
        for turn in range(1, 7):
            progress(ArrangementStep(stage=ArrangementStage.ARRANGING, turn=turn))
        ready.set()
        assert release.wait(5)
        raise ValueError("private failure text")

    monkeypatch.setattr(
        "studio.api.GenerationWorker", partial(GenerationWorker, execute=execute)
    )
    app = create_app(library.root, generation=SETTINGS)
    with TestClient(
        app, client=("127.0.0.1", 1), base_url="http://127.0.0.1:8000"
    ) as client:
        job = app.state.jobs.submit(song_id, request())
        assert ready.wait(5)
        url = f"/api/v1/jobs/{job.id}"
        snapshot = client.get(url).json()
        assert [step["turn"] for step in snapshot["activity"]] == [3, 4, 5, 6]
        assert "configuration" not in snapshot and "submission" not in snapshot
        listed = client.get("/api/v1/jobs").json()
        assert len(listed) == 1
        assert listed[0]["song_title"] == "Worker study"
        assert listed[0]["activity"] == snapshot["activity"]
        with ThreadPoolExecutor(max_workers=1) as pool:
            response = pool.submit(client.get, url + "/events")
            try:
                deadline = time.monotonic() + 3
                while job.id not in app.state.jobs._listeners:
                    assert time.monotonic() < deadline
                    time.sleep(0.01)
            finally:
                release.set()
            stream = response.result(timeout=5)
        updates = [
            json.loads(line[6:])
            for line in stream.text.splitlines()
            if line.startswith("data: ")
        ]
        assert updates[0] == snapshot
        assert updates[-1]["status"] == "failed" and not updates[-1]["activity"]
        assert "private failure text" not in stream.text
        assert not app.state.jobs._listeners


def test_job_list_is_paginated_active_first_and_survives_read_only_restart(tmp_path):
    library, song_id, jobs, config = setup_song(tmp_path)
    cancelled = jobs.submit(song_id, request(), config)
    jobs.cancel(cancelled.id)
    failed = jobs.submit(song_id, request(), config)
    jobs.finish(failed.id, JobStatus.FAILED, "Could not finish")
    queued = jobs.submit(song_id, request(), config)
    with Session(library.engine) as session:
        row = session.get(JobRecord, queued.id)
        assert row is not None
        row.created_at = "2000-01-01T00:00:00+00:00"
        session.commit()
    library.close()

    for _ in range(2):
        with TestClient(
            create_app(library.root),
            client=("127.0.0.1", 1),
            base_url="http://127.0.0.1:8000",
        ) as client:
            response = client.get("/api/v1/jobs")
            assert response.status_code == 200
            summaries = response.json()
            assert [row["id"] for row in summaries] == [
                queued.id,
                failed.id,
                cancelled.id,
            ]
            assert all(row["song_title"] == "Worker study" for row in summaries)
            assert summaries[0]["status"] == "queued"
            assert summaries[1]["message"] == "Could not finish"
            assert all(row["duration_seconds"] == 0 for row in summaries)
            for row in summaries:
                assert set(row) == {
                    "song_title",
                    "created_at",
                    *client.get("/api/v1/jobs/" + row["id"]).json(),
                }
            assert str(tmp_path) not in response.text
            assert client.get("/api/v1/jobs?limit=1").json() == summaries[:1]
            assert client.get("/api/v1/jobs?limit=2&offset=1").json() == summaries[1:]
            assert client.get("/api/v1/jobs?offset=3").json() == []
            for query in ("limit=0", "limit=101", "offset=-1"):
                assert client.get("/api/v1/jobs?" + query).status_code == 422


def test_empty_job_list_without_generation(tmp_path):
    with TestClient(
        create_app(tmp_path / "library"),
        client=("127.0.0.1", 1),
        base_url="http://127.0.0.1:8000",
    ) as client:
        assert client.get("/api/v1/jobs").json() == []


def test_delete_removes_all_terminal_jobs_files_and_versions(tmp_path):
    from sqlalchemy import select

    from studio.models import SongRecord, SongVersionRecord
    from studio.store import NotFound

    library, song_id, jobs, config = setup_song(tmp_path)
    job = jobs.submit(song_id, request(), config)
    fixture_job(library, jobs.claim(), lambda: False)
    jobs.record_accounting(job.id)
    jobs.publish(job.id)
    bundle = jobs.directory(job.id) / "attempt/result"
    library.import_song_version(
        tmp_path / "source.wav", bundle, "Second version", new_version=True
    )
    ids = [job.id]
    for status in (JobStatus.FAILED, JobStatus.CANCELLED, JobStatus.INTERRUPTED):
        other = jobs.submit(song_id, request(regenerate=True), config)
        directory = jobs.directory(other.id) / "attempt"
        directory.mkdir(parents=True)
        (directory / "receipt.response").write_text("private request")
        jobs.finish(other.id, status)
        ids.append(other.id)
    untouched = library.import_audio(_different_source(tmp_path), "Keep this song")
    library.delete_song(song_id)
    assert [song.id for song in library.list_songs()] == [untouched.id]
    assert not list((library.root / "song_versions").iterdir())
    assert not list((library.root / "jobs").iterdir())
    for job_id in ids:
        with pytest.raises(NotFound):
            jobs.get(job_id)
    with Session(library.engine) as session:
        assert session.get(SongRecord, song_id) is None
        assert session.scalar(select(JobRecord)) is None
        assert session.scalar(select(SongVersionRecord)) is None
    assert library.source_audio(untouched.id).is_file()


def _different_source(tmp_path):
    source = tmp_path / "different.wav"
    data = bytearray(synthetic_wav())
    data[-2:] = b"\x01\x00"
    source.write_bytes(data)
    return source


def test_pending_cleanup_retains_jobs_and_hides_all_related_resources(
    tmp_path, monkeypatch, caplog
):
    import shutil

    from studio.models import SongRecord, SongVersionRecord
    from studio.store import NotFound

    library, song_id, jobs, config = setup_song(tmp_path)
    submission = request()
    job = jobs.submit(song_id, submission, config)
    fixture_job(library, jobs.claim(), lambda: False)
    jobs.record_accounting(job.id)
    jobs.publish(job.id)
    completed = jobs.get(job.id)
    version_id = completed.song_version_id
    kept = library.import_audio(_different_source(tmp_path), "Still available")
    with monkeypatch.context() as patch:
        patch.setattr(
            "studio.store.shutil.rmtree", partial(_fail_job_cleanup, shutil.rmtree)
        )
        with pytest.raises(PermissionError):
            library.delete_song(song_id)
        assert not (library.root / "song_versions" / version_id).exists()
        assert jobs.directory(job.id).is_dir()
        with Session(library.engine) as session:
            song = session.get(SongRecord, song_id)
            retained_job = session.get(JobRecord, job.id)
            assert song is not None and retained_job is not None
            marked_at = song.deleted_at
            assert marked_at is not None
            assert session.get(SongVersionRecord, version_id) is not None
            assert retained_job.submission_json == submission.model_dump_json()
        with pytest.raises(PermissionError):
            library.delete_song(song_id)
        with Session(library.engine) as session:
            song = session.get(SongRecord, song_id)
            assert song is not None and song.deleted_at == marked_at
        for method, arguments in (
            (jobs.get, (job.id,)),
            (jobs.cancel, (job.id,)),
            (jobs.publish, (job.id,)),
            (jobs.submit, (song_id, submission, config)),
            (jobs.submit, (song_id, request(), config)),
        ):
            with pytest.raises(NotFound):
                method(*arguments)
        assert jobs.list_jobs() == []
        assert jobs.claim() is None
        with pytest.raises(Conflict, match="cannot publish"):
            library.import_song_version(
                tmp_path / "source.wav",
                jobs.directory(job.id) / "attempt/result",
                "Late publication",
                configuration=config,
                _job_id=job.id,
            )
        with TestClient(
            create_app(library.root, allow_imports=True),
            client=("127.0.0.1", 1),
            base_url="http://127.0.0.1:8000",
        ) as client:
            assert "cleanup is pending" in caplog.text
            assert [song["id"] for song in client.get("/api/v1/songs").json()] == [
                kept.id
            ]
            assert client.get("/api/v1/jobs").json() == []
            for path in (
                f"songs/{song_id}",
                f"song-versions/{version_id}",
                f"song-versions/{version_id}/artifacts/source",
                f"song-versions/{version_id}/artifacts/guitar",
                f"jobs/{job.id}",
                f"jobs/{job.id}/events",
            ):
                assert client.get("/api/v1/" + path).status_code == 404
            assert (
                client.delete(f"/api/v1/songs/{song_id}", headers=HEADERS).status_code
                == 503
            )
        assert jobs.directory(job.id).is_dir()
        with Session(library.engine) as session:
            assert session.get(JobRecord, job.id) is not None
    library.close()
    library = Library(tmp_path / "library")
    assert library.get_song(kept.id)
    assert not (library.root / "jobs" / job.id).exists()
    with Session(library.engine) as session:
        assert session.get(SongRecord, song_id) is None
        assert session.get(SongVersionRecord, version_id) is None
        assert session.get(JobRecord, job.id) is None


def _fail_job_cleanup(remove, directory, **kwargs):
    if Path(directory).parent.name == "jobs":
        raise PermissionError("Injected job-file access failure")
    remove(directory, **kwargs)


def test_inaccessible_job_directory_is_not_treated_as_already_removed(
    tmp_path, monkeypatch
):
    from studio.models import SongRecord

    library, song_id, jobs, config = setup_song(tmp_path)
    job = jobs.submit(song_id, request(), config)
    jobs.cancel(job.id)
    jobs.directory(job.id).mkdir()
    with monkeypatch.context() as patch:
        patch.setattr(Path, "stat", partial(_inaccessible_job_stat, Path.stat))
        patch.setattr(Path, "lstat", partial(_inaccessible_job_stat, Path.lstat))
        with pytest.raises(PermissionError):
            library.delete_song(song_id)
        with Session(library.engine) as session:
            song = session.get(SongRecord, song_id)
            assert song is not None and song.deleted_at is not None
            assert session.get(JobRecord, job.id) is not None
    assert jobs.directory(job.id).is_dir()
    library.delete_song(song_id)
    assert not jobs.directory(job.id).exists()


def _inaccessible_job_stat(original, path, **kwargs):
    if path.parent.name == "jobs":
        raise PermissionError("Injected inaccessible job directory")
    return original(path, **kwargs)


@pytest.mark.parametrize(
    "blocker", ["queued", "running", "stopping", "billing", "cleanup"]
)
def test_http_delete_rejects_blocked_jobs_without_removing_evidence(tmp_path, blocker):
    app = create_app(tmp_path / "library", allow_imports=True)
    with TestClient(
        app, client=("127.0.0.1", 1), base_url="http://127.0.0.1:8000"
    ) as client:
        library = app.state.library
        source = tmp_path / "source.wav"
        source.write_bytes(synthetic_wav())
        song = library.import_audio(source, "Blocked")
        jobs = Jobs(library)
        config = GenerationConfiguration(
            model=MODEL,
            arrangement=ArrangementConfig(),
            runtime_revision=runtime_revision(),
        )
        job = jobs.submit(song.id, request(), config)
        directory = jobs.directory(job.id)
        directory.mkdir()
        (directory / "ledger.json").write_text("evidence")
        if blocker in ("running", "stopping"):
            jobs.claim()
        if blocker == "stopping":
            jobs.cancel(job.id)
        if blocker in ("billing", "cleanup"):
            jobs.finish(job.id, JobStatus.INTERRUPTED)
            with library._write() as session:
                row = session.get(JobRecord, job.id)
                if blocker == "billing":
                    row.billing_status = BillingStatus.UNKNOWN
                else:
                    row.cleanup_confirmed = False
        response = client.delete(f"/api/v1/songs/{song.id}", headers=HEADERS)
        assert response.status_code == 409
        assert (directory / "ledger.json").read_text() == "evidence"
        assert library.get_song(song.id)
        assert jobs.get(job.id)


def test_delete_after_running_cancel_waits_and_blocks_late_publication(tmp_path):
    from studio.store import NotFound

    library, song_id, jobs, _ = setup_song(tmp_path)
    entered, release = threading.Event(), threading.Event()

    def execute(library, job, cancelled, progress, notify):
        entered.set()
        assert release.wait(5)
        directory = jobs.directory(job.id) / "attempt/result"
        publish_result(
            b'{"guide": "Late result", "events": [[0.1, 1, 0, 0.3, 0.5]], "measures": [{"start": 0, "end": 1, "numerator": 4, "denominator": 4}]}',
            1.0,
            directory,
        )
        assert cancelled()

    worker = GenerationWorker(library, SETTINGS, execute=execute)
    worker.start()
    try:
        job = worker.submit(song_id, request())
        assert entered.wait(5)
        worker.cancel(job.id)
        with pytest.raises(Conflict):
            library.delete_song(song_id)
        release.set()
        wait_for(worker, job.id, JobStatus.CANCELLED)
        assert library.get_song(song_id).version_count == 0
        library.delete_song(song_id)
        assert not jobs.directory(job.id).exists()
        with pytest.raises(NotFound):
            jobs.publish(job.id)
        worker.jobs.recover()
        assert library.list_songs() == []
    finally:
        release.set()
        worker.close()


def test_delete_and_submission_serialize_across_library_instances(tmp_path):
    from studio.store import NotFound

    library, song_id, jobs, config = setup_song(tmp_path)
    other = Library(library.root)
    start = threading.Barrier(2)

    def submit():
        start.wait()
        try:
            return Jobs(other).submit(song_id, request(), config)
        except NotFound:
            return None

    def remove():
        start.wait()
        try:
            library.delete_song(song_id)
            return True
        except Conflict:
            return False

    with ThreadPoolExecutor(max_workers=2) as pool:
        submitted = pool.submit(submit)
        deleted = pool.submit(remove)
        job, removed = submitted.result(), deleted.result()
    if removed:
        assert job is None and library.list_songs() == []
    else:
        assert job is not None and jobs.get(job.id).status == JobStatus.QUEUED
        assert library.source_audio(song_id).is_file()
    other.close()


def test_delete_job_symlinks_do_not_remove_external_files(tmp_path):
    library, song_id, jobs, config = setup_song(tmp_path)
    job = jobs.submit(song_id, request(), config)
    jobs.cancel(job.id)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.txt").write_text("keep")
    jobs.directory(job.id).symlink_to(outside, target_is_directory=True)
    library.delete_song(song_id)
    assert not jobs.directory(job.id).is_symlink()
    assert (outside / "keep.txt").read_text() == "keep"


def test_delete_rejects_redirected_job_storage_before_removing_records(tmp_path):
    from studio.store import CorruptLibrary

    library, song_id, jobs, config = setup_song(tmp_path)
    job = jobs.submit(song_id, request(), config)
    jobs.cancel(job.id)
    moved = tmp_path / "moved-jobs"
    (library.root / "jobs").rename(moved)
    (library.root / "jobs").symlink_to(moved, target_is_directory=True)
    with pytest.raises(CorruptLibrary):
        library.delete_song(song_id)
    assert library.get_song(song_id)
    assert jobs.get(job.id)


def test_publication_and_delete_serialize_without_orphaning_new_result(tmp_path):
    from studio.store import NotFound

    library, song_id, jobs, config = setup_song(tmp_path)
    job = jobs.submit(song_id, request(), config)
    fixture_job(library, jobs.claim(), lambda: False)
    jobs.record_accounting(job.id)
    other = Library(library.root)
    start = threading.Barrier(2)

    def publish():
        start.wait()
        Jobs(other).publish(job.id)

    def remove():
        start.wait()
        try:
            library.delete_song(song_id)
        except Conflict:
            return False
        return True

    with ThreadPoolExecutor(max_workers=2) as pool:
        publication = pool.submit(publish)
        deletion = pool.submit(remove)
        publication.result()
        removed = deletion.result()
    if not removed:
        assert jobs.get(job.id).status == JobStatus.COMPLETED
        library.delete_song(song_id)
    with pytest.raises(NotFound):
        jobs.get(job.id)
    assert library.list_songs() == []
    assert not list((library.root / "song_versions").iterdir())
    assert not list((library.root / "jobs").iterdir())
    other.close()


@pytest.mark.parametrize(
    "status", [JobStatus.FAILED, JobStatus.INTERRUPTED, JobStatus.CANCELLED]
)
def test_job_total_timestamps_survive_reopen_and_repeated_finish(tmp_path, status):
    library, song_id, jobs, config = setup_song(tmp_path)
    queued = jobs.submit(song_id, request(), config)
    assert queued.created_at and queued.finished_at is None
    jobs.claim()
    jobs.finish(queued.id, status)
    finished = jobs.get(queued.id)
    assert finished.finished_at >= finished.created_at
    jobs.finish(queued.id, status)
    assert jobs.get(queued.id).finished_at == finished.finished_at
    library.close()
    reopened = Library(tmp_path / "library")
    saved = Jobs(reopened).get(queued.id)
    assert saved.created_at == queued.created_at
    assert saved.finished_at == finished.finished_at
    reopened.close()


def test_queued_cancellation_saves_total_end(tmp_path):
    library, song_id, jobs, config = setup_song(tmp_path)
    queued = jobs.submit(song_id, request(), config)
    cancelled = jobs.cancel(queued.id)
    assert cancelled.finished_at >= queued.created_at
    assert jobs.cancel(queued.id).finished_at == cancelled.finished_at
    library.close()
