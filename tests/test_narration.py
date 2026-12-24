import json
import threading
from functools import partial
from uuid import uuid4

import numpy as np
import pytest
from fastapi.testclient import TestClient
from scipy.io import wavfile

from runner.arrangement.errors import IncompleteModelResponse
from runner.arrangement.model import Budget, OpenRouterPythonModel, RequestNotDispatched
from runner.arrangement.narration import Narrator
from runner.arrangement.schemas import (
    ActionObservation,
    ArrangementConfig,
    ModelConfig,
    ProgressMessage,
)
from studio.api import create_app
from studio.enums import BillingStatus
from studio.jobs import Jobs
from studio.schemas import GenerationConfiguration, JobRequest
from studio.store import Library
from studio.worker import _narration_api, _publish_progress, runtime_revision


def test_background_requests_are_text_only_redacted_and_chronological(monkeypatch):
    monkeypatch.setenv("TEST_API_KEY", "private-test-credential")
    entered, release, complete = threading.Event(), threading.Event(), threading.Event()
    requests, messages = [], []

    def request(prompt, audio, limit):
        assert audio is None and limit == 100
        requests.append(json.loads(prompt.split("\n\n")[-1]))
        if len(requests) == 1:
            entered.set()
            assert release.wait(5)
        return "Estimating the pulse." if len(
            requests
        ) == 1 else "Mapping bass movement.", "receipt"

    def publish(message):
        messages.append(message)
        if len(messages) == 2:
            complete.set()

    narrator = Narrator(request, publish, lambda: False)
    try:
        narrator.submit(
            ActionObservation(
                turn=1, code="print('private-test-credential')", output="first"
            )
        )
        assert entered.wait(5)
        narrator.submit(
            ActionObservation(turn=2, code="future-program", output="second")
        )
        assert not messages
        release.set()
        assert complete.wait(5)
        assert [message.turn for message in messages] == [1, 2]
        assert "private-test-credential" not in json.dumps(requests)
        assert "future-program" not in json.dumps(requests[0])
        assert requests[1]["recent_messages"] == ["Estimating the pulse."]
    finally:
        release.set()
        narrator.close()


def test_provider_failure_stops_requests_but_keeps_error_updates():
    calls, messages = [], []

    def request(*args):
        calls.append(args)
        raise TimeoutError("provider unavailable")

    narrator = Narrator(request, messages.append, lambda: False)
    try:
        narrator.submit(
            ActionObservation(turn=1, code="", output="", error="empty response")
        )
        assert narrator.stopped.wait(5)
        narrator.submit(
            ActionObservation(turn=2, code="", output="", error="another error")
        )
        narrator.submit(ActionObservation(turn=3, code="pass", output=""))
        assert len(calls) == 1
        assert [message.turn for message in messages] == [1, 2]
        assert all(message.error for message in messages)
    finally:
        narrator.close()


def test_incomplete_narration_does_not_stop_later_updates():
    complete = threading.Event()
    messages = []
    replies = iter(
        [
            IncompleteModelResponse("first", "incomplete", "max_output_tokens"),
            "Checking timing.",
        ]
    )

    def request(*args):
        reply = next(replies)
        if isinstance(reply, BaseException):
            raise reply
        return reply, "receipt"

    def publish(message):
        messages.append(message)
        complete.set()

    narrator = Narrator(request, publish, lambda: False)
    try:
        narrator.submit(ActionObservation(turn=1, code="pass", output=""))
        narrator.submit(ActionObservation(turn=2, code="pass", output=""))
        assert complete.wait(5)
        assert [message.turn for message in messages] == [2]
        assert not narrator.stopped.is_set()
    finally:
        narrator.close()


def test_same_subject_updates_remain_and_only_exact_repeats_are_suppressed():
    messages = []
    complete = threading.Event()
    replies = iter(
        [
            "Mapping bass movement for chord choices.",
            "Mapping bass and midrange harmony across another section.",
            "Mapping bass movement for chord choices.",
            "Revising the guitar part.",
        ]
    )

    def request(*args):
        return next(replies), "receipt"

    def publish(message):
        messages.append(message)
        if message.turn == 4:
            complete.set()

    narrator = Narrator(request, publish, lambda: False)
    try:
        for turn in range(1, 5):
            narrator.submit(
                ActionObservation(
                    turn=turn,
                    code="pass",
                    output="",
                )
            )
        assert complete.wait(5)
        assert [message.turn for message in messages] == [1, 2, 4]
    finally:
        narrator.close()


def test_cancellation_discards_inflight_reply_and_queued_work():
    entered, release, cancelled = (
        threading.Event(),
        threading.Event(),
        threading.Event(),
    )
    calls, messages = [], []

    def request(*args):
        calls.append(args)
        entered.set()
        assert release.wait(5)
        return "Late narration must not appear.", "receipt"

    narrator = Narrator(request, messages.append, cancelled.is_set)
    try:
        narrator.submit(ActionObservation(turn=1, code="pass", output=""))
        assert entered.wait(5)
        narrator.submit(ActionObservation(turn=2, code="pass", output=""))
        cancelled.set()
        release.set()
        narrator.close()
        assert not messages and len(calls) == 1
    finally:
        release.set()
        narrator.close()


def test_stop_during_credit_checks_cannot_dispatch_paid_narration(
    tmp_path, monkeypatch
):
    stopped = threading.Event()
    calls = []

    def transport(path, body=None, **kwargs):
        calls.append(path)
        if path == "credits":
            return {"data": {"total_credits": 100, "total_usage": 0}}
        assert path == "auth/key"
        stopped.set()
        return {"data": {"limit_remaining": 100}}

    monkeypatch.setattr("studio.worker.api", transport)
    guarded = partial(_narration_api, stopped, lambda: False)
    budget = Budget(tmp_path, 0.05, transport=guarded)
    model = OpenRouterPythonModel(
        config=ModelConfig(model_id="fixture/narrator", reasoning_effort="none"),
        request_prefix="cancelled-narration",
        folder=tmp_path,
        budget=budget,
        catalog_entry={"pricing": {"prompt": "0.0000001", "completion": "0.0000005"}},
        transport=guarded,
    )
    with pytest.raises(RequestNotDispatched):
        model("Synthetic progress evidence", None, 100)
    assert calls == ["credits", "auth/key"]
    assert budget.total() == 0
    assert next(iter(budget.rows.values()))["state"] == "settled"


@pytest.mark.parametrize("reservation", [None, 0.05])
def test_persisted_narration_and_both_ledgers_survive_read_only_restart(
    tmp_path, reservation
):
    source = tmp_path / "source.wav"
    samples = (5000 * np.sin(np.arange(22050) * 2 * np.pi * 220 / 22050)).astype(
        np.int16
    )
    wavfile.write(source, 22050, samples)
    library = Library(tmp_path / "library")
    song = library.import_audio(source, "Narration study")
    model = ModelConfig(model_id="fixture/model")
    jobs = Jobs(library)
    job = jobs.submit(
        song.id,
        JobRequest(
            request_id=str(uuid4()), model=model, budget_usd=1.0, regenerate=False
        ),
        GenerationConfiguration(
            model=model,
            arrangement=ArrangementConfig(),
            runtime_revision=runtime_revision(),
        ),
    )
    notified = threading.Event()
    _publish_progress(
        library,
        job.id,
        notified.set,
        ProgressMessage(turn=1, text="Mapping bass movement."),
    )
    assert notified.is_set()
    _publish_progress(
        library,
        job.id,
        None,
        ProgressMessage(turn=1, text="Estimating bass movement for chord choices."),
    )
    assert len(jobs.get(job.id).narration) == 1
    directory = jobs.directory(job.id)
    (directory / "narration").mkdir()
    for path, cost in [
        (directory / "ledger.json", 0.04),
        (directory / "narration/ledger.json", 0.01),
    ]:
        path.write_text(
            json.dumps(
                {
                    "request": {
                        **({"reserved": reservation} if reservation else {}),
                        "cost": cost,
                        "state": "settled",
                    }
                }
            )
        )
    jobs.record_accounting(job.id)
    assert jobs.get(job.id).cost_usd == 0.05
    narration_ledger = directory / "narration/ledger.json"
    settled = narration_ledger.read_text()
    narration_ledger.write_text(
        json.dumps(
            {
                "request": {
                    **({"reserved": reservation} if reservation else {}),
                    "cost": None,
                    "state": "unknown",
                }
            }
        )
    )
    jobs.record_accounting(job.id)
    assert jobs.get(job.id).billing_status == BillingStatus.UNKNOWN
    assert jobs.get(job.id).cost_usd is None and jobs.claim() is None
    narration_ledger.write_text(settled)
    jobs.record_accounting(job.id)
    library.close()
    with TestClient(
        create_app(library.root),
        client=("127.0.0.1", 1),
        base_url="http://127.0.0.1:8000",
    ) as client:
        url = f"/api/v1/jobs/{job.id}"
        saved = client.get(url).json()
        assert (
            saved["narration"][0]["text"]
            == "Estimating bass movement for chord choices."
        )
        stream = client.get(url + "/events")
        assert "Estimating bass movement" in stream.text
        assert "private" not in stream.text and saved["cost_usd"] == 0.05
