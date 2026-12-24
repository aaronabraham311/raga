import base64
import io
import json
import urllib.error
from email.message import Message

import pytest
from pydantic import ValidationError

from runner import arranger
from runner.arrangement.errors import IncompleteModelResponse
from runner.arrangement.model import Budget, OpenRouterPythonModel
from runner.arrangement.schemas import (
    ArrangementConfig,
    MaxPrice,
    ModelConfig,
    ProviderRule,
    RequestReceipt,
    RequestUsage,
)
from runner.enums import ProviderDataCollection, RequestState
from scripts.sandbox_smoke import synthetic_wav

INFO = {
    "pricing": {"prompt": "0.000001", "completion": "0.000002", "audio": "0.000003"}
}


def response(*, status="completed", cost=0.02, generation="fake-generation"):
    return dict(
        id=generation,
        model="test/selected",
        status=status,
        usage=dict(cost=cost),
        output=[
            dict(
                type="message",
                content=[dict(type="output_text", text="```python\npass\n```")],
            )
        ],
    )


class Transport:
    def __init__(self, response_value, *, generation_header="header-generation"):
        self.response_value = response_value
        self.generation_header = generation_header
        self.calls = []
        self.before_dispatch = lambda: None

    def __call__(self, path, body=None, **kwargs):
        self.calls.append((path, body))
        if path in ("credits", "auth/key"):
            return dict(
                data=dict(total_credits=100, total_usage=0, limit_remaining=100)
            )
        if path.startswith("generation?"):
            return dict(data=dict(total_cost=0.02))
        assert path == "responses"
        self.before_dispatch()
        if isinstance(self.response_value, urllib.error.HTTPError):
            raise self.response_value
        kwargs["progress"](self.generation_header)
        kwargs["response_path"].write_text("synthetic-envelope")
        if isinstance(self.response_value, BaseException):
            raise self.response_value
        return self.response_value


def model(tmp_path, transport, *, cap=1, **kwargs):
    budget = Budget(tmp_path, cap, transport=transport)
    adapter = OpenRouterPythonModel(
        config=ModelConfig(model_id="test/selected", **kwargs),
        request_prefix="job-test",
        folder=tmp_path / "attempt",
        budget=budget,
        catalog_entry=INFO,
        transport=transport,
    )
    return budget, adapter


def test_single_model_request_and_recording(tmp_path):
    payload = response()
    payload["usage"].update(
        prompt_tokens=8, completion_tokens_details={"reasoning_tokens": 3}
    )
    transport = Transport(payload)
    budget, adapter = model(tmp_path, transport, provider="test-provider")
    assert transport.calls == []

    def reserved_first():
        rows = json.loads((tmp_path / "ledger.json").read_text())
        assert rows["job-test-00"]["state"] == "pending"
        pending = json.loads(
            (tmp_path / "attempt/requests/job-test-00.json").read_text()
        )
        assert set(pending) == {
            "id",
            "model",
            "config",
            "prompt",
            "audio_sha256",
            "provider_rule",
            "max_output_tokens",
            "state",
            "cost",
        }
        assert pending["config"] == {
            "model_id": "test/selected",
            "provider": "test-provider",
            "reasoning_effort": "low",
        }
        assert pending["state"] == "pending" and pending["cost"] is None

    transport.before_dispatch = reserved_first
    audio = synthetic_wav()
    reply, receipt = adapter("Synthetic prompt", audio, 16384)
    assert reply == "```python\npass\n```" and receipt == "job-test-00"
    body = next(body for path, body in transport.calls if path == "responses")
    assert body == dict(
        model="test/selected",
        input=[
            dict(
                role="user",
                content=[
                    dict(
                        type="input_audio",
                        audio_url="data:audio/wav;base64,"
                        + base64.b64encode(audio).decode(),
                    ),
                    dict(type="input_text", text="Synthetic prompt"),
                ],
            )
        ],
        max_output_tokens=16384,
        reasoning={"effort": "low"},
        store=False,
        provider=dict(
            require_parameters=True,
            allow_fallbacks=False,
            data_collection="deny",
            only=["test-provider"],
            max_price=dict(prompt=3.0 * 1.12, completion=2.0 * 1.12, request=0),
        ),
    )
    record = json.loads((tmp_path / "attempt/requests/job-test-00.json").read_text())
    assert record["reply"] == reply and record["cost"] == 0.02
    assert record["audio_sha256"] == arranger.digest(audio)
    assert record["usage"] == payload["usage"]
    assert record["provider_rule"] == body["provider"]
    assert record["config"]["reasoning_effort"] == "low"
    assert set(record) == {
        "id",
        "model",
        "config",
        "prompt",
        "audio_sha256",
        "provider_rule",
        "max_output_tokens",
        "state",
        "cost",
        "generation",
        "response_status",
        "usage",
        "actual_model",
        "reply",
        "seconds",
    }
    typed_receipt = RequestReceipt.model_validate_json(json.dumps(record))
    assert typed_receipt.state is RequestState.COMPLETED
    assert typed_receipt.cost == 0.02
    assert typed_receipt.provider_rule.data_collection is ProviderDataCollection.DENY
    assert typed_receipt.provider_rule.max_price.request == 0
    assert typed_receipt.provider_rule.only == ["test-provider"]
    assert typed_receipt.usage is not None
    assert typed_receipt.usage.prompt_tokens == 8
    assert typed_receipt.usage.completion_tokens_details is not None
    assert typed_receipt.usage.completion_tokens_details.reasoning_tokens == 3
    with pytest.raises(ValidationError):
        typed_receipt.cost = -1.0
    assert typed_receipt.cost == 0.02
    with pytest.raises(ValidationError):
        RequestReceipt.model_validate_json(json.dumps({**record, "state": "typo"}))
    assert budget.rows[receipt]["state"] == "settled" and budget.total() == 0.02
    assert (
        tmp_path / "attempt/requests/job-test-00.response"
    ).read_text() == "synthetic-envelope"


def test_model_default_omits_reasoning_from_provider_request(tmp_path):
    transport = Transport(response())
    _, adapter = model(tmp_path, transport, reasoning_effort=None)
    adapter("Synthetic prompt", synthetic_wav(), 16384)
    body = next(body for path, body in transport.calls if path == "responses")
    assert "reasoning" not in body
    receipt = json.loads((tmp_path / "attempt/requests/job-test-00.json").read_text())
    assert receipt["config"]["reasoning_effort"] is None


def test_configured_effort_tokens_and_text_only_input(tmp_path):
    transport = Transport(response())
    _, adapter = model(tmp_path, transport, reasoning_effort="medium")
    adapter("Synthetic", None, 123)
    body = transport.calls[-1][1]
    assert body["max_output_tokens"] == 123 and body["reasoning"] == {
        "effort": "medium"
    }
    assert body["input"][0]["content"] == [dict(type="input_text", text="Synthetic")]
    assert "only" not in body["provider"]
    record = json.loads((tmp_path / "attempt/requests/job-test-00.json").read_text())
    assert "only" not in record["provider_rule"]
    assert record["provider_rule"] == body["provider"]


def test_verified_routes_are_applied_to_actual_provider_request(tmp_path):
    transport = Transport(response())
    adapter = OpenRouterPythonModel(
        config=ModelConfig(model_id="test/selected"),
        request_prefix="route-check",
        folder=tmp_path / "attempt",
        budget=Budget(tmp_path, 1, transport=transport),
        catalog_entry=INFO,
        transport=transport,
        allowed_providers=["provider/region"],
        ignored_providers=["provider/region/short"],
    )
    adapter("Synthetic", synthetic_wav(), 123)
    body = transport.calls[-1][1]
    assert body["provider"]["only"] == ["provider/region"]
    assert body["provider"]["ignore"] == ["provider/region/short"]


@pytest.mark.parametrize("reason", ["max_output_tokens", "content_filter", None])
def test_incomplete_is_charged_but_not_executable(tmp_path, reason):
    payload = response(status="incomplete")
    if reason is not None:
        payload["incomplete_details"] = dict(reason=reason, provider_detail="retained")
    transport = Transport(payload)
    budget, adapter = model(tmp_path, transport)
    with pytest.raises(IncompleteModelResponse) as error:
        adapter("Synthetic", None, 16384)
    assert error.value.receipt_id == "job-test-00"
    assert "No Python code from this response was executed" in str(error.value)
    if reason == "max_output_tokens":
        assert "output-token limit" in str(error.value)
    else:
        assert "output-token limit" not in str(error.value)
    assert budget.total() == 0.02
    record = json.loads((tmp_path / "attempt/requests/job-test-00.json").read_text())
    assert record["state"] == "completed"
    assert record["response_status"] == "incomplete" and record["reply"].startswith(
        "```python"
    )
    if reason is not None:
        assert record["incomplete_details"] == payload["incomplete_details"]


def test_missing_cost_uses_generation_receipt(tmp_path):
    transport = Transport(response(cost=None))
    budget, adapter = model(tmp_path, transport)
    adapter("Synthetic", None, 100)
    assert transport.calls[-1][0] == "generation?id=fake-generation"
    assert sum(path.startswith("generation?") for path, _ in transport.calls) == 1
    assert budget.total() == 0.02


def test_missing_billing_stops_next_dispatch(tmp_path):
    transport = Transport(response(cost=None, generation=None), generation_header=None)
    budget, adapter = model(tmp_path, transport)
    with pytest.raises(RuntimeError, match="omitted billing"):
        adapter("Synthetic", None, 100)
    assert budget.rows["job-test-00"]["state"] == "unknown"
    with pytest.raises(RuntimeError, match="Unknown billing"):
        adapter("Synthetic", None, 100)
    assert sum(path == "responses" for path, _ in transport.calls) == 1


def test_transport_failure_preserves_early_generation_receipt(tmp_path):
    transport = Transport(TimeoutError("synthetic timeout"))
    budget, adapter = model(tmp_path, transport)
    with pytest.raises(TimeoutError):
        adapter("Synthetic", None, 100)
    assert transport.calls[-1][0] == "generation?id=header-generation"
    assert sum(path.startswith("generation?") for path, _ in transport.calls) == 1
    assert budget.total() == 0.02
    record = json.loads((tmp_path / "attempt/requests/job-test-00.json").read_text())
    assert record["state"] == "failed" and record["generation"] == "header-generation"


def test_provider_rejection_retains_record(tmp_path):
    error = urllib.error.HTTPError(
        "https://example.invalid", 400, "Synthetic", Message(), io.BytesIO(b"rejected")
    )
    transport = Transport(error)
    budget, adapter = model(tmp_path, transport)
    with pytest.raises(RuntimeError, match="HTTP 400"):
        adapter("Synthetic", None, 100)
    assert budget.total() == 0
    record = json.loads((tmp_path / "attempt/requests/job-test-00.json").read_text())
    assert record["http"] == 400 and record["state"] == "rejected"


@pytest.mark.parametrize("cap", [1, None])
def test_application_job_composes_adapter_and_engine(tmp_path, monkeypatch, cap):
    transport = Transport(response())
    budget, adapter = model(tmp_path, transport, cap=cap)
    score = dict(
        measures=[dict(start=0, end=1, numerator=4, denominator=4)],
        capo=0,
        guide="Synthetic",
        events=[[i * 0.09, 1, 0, 0.05, 0.5] for i in range(10)],
    )

    class Sandbox:
        sandbox_id = "synthetic"
        image_revision = "synthetic-image"
        terminated = False

        def upload(self, *args):
            pass

        def terminate(self):
            self.terminated = True

    sandbox = Sandbox()

    class Studio:
        def __init__(self, remote):
            assert remote is sandbox

        def prepare(self):
            pass

        def execute(self, code):
            assert code == "pass"
            return 0, "", dict(submit="part.json")

        def artifact(self, path):
            return json.dumps(score).encode()

    monkeypatch.setattr(arranger, "ModalStudio", Studio)
    status = arranger.run_arrangement(
        synthetic_wav(),
        "test/selected",
        tmp_path / "attempt",
        adapter,
        config=ArrangementConfig(),
        create_sandbox=lambda: sandbox,
    )
    assert status["status"] == "complete" and status["actions"] == 1
    assert sandbox.terminated and budget.total() == 0.02
    assert (tmp_path / "attempt/result/guitar.wav").read_bytes().startswith(b"RIFF")


def test_application_recovers_truncation_with_same_audio_without_executing_partial_code(
    tmp_path, monkeypatch
):
    payloads = []
    for code, status in [
        ("listen('song.wav', 0, 1)", "completed"),
        ("raise RuntimeError('unfinished')", "incomplete"),
        ("submit('unfinished.json')", "incomplete"),
        ("submit('part.json')", "completed"),
    ]:
        payload = response(status=status)
        payload["output"][0]["content"][0]["text"] = f"```python\n{code}\n```"
        if status == "incomplete":
            payload["incomplete_details"] = dict(reason="max_output_tokens")
        payloads.append(payload)

    class SequenceTransport(Transport):
        def __call__(self, path, body=None, **kwargs):
            if path == "responses":
                self.response_value = payloads.pop(0)
            return super().__call__(path, body, **kwargs)

    class Sandbox:
        sandbox_id = "synthetic"
        image_revision = "synthetic-image"
        terminated = False

        def upload(self, *args):
            pass

        def terminate(self):
            self.terminated = True

    sandbox = Sandbox()
    executed = []
    packet = synthetic_wav()

    class Studio:
        def __init__(self, remote):
            assert remote is sandbox

        def prepare(self):
            pass

        def execute(self, code):
            executed.append(code)
            if code.startswith("listen("):
                return 0, "source inspected", {"listen": ["song.wav", 0, 1]}
            assert code == "submit('part.json')"
            return 0, "", {"submit": "part.json"}

        def artifact(self, path, *, playback=None):
            if playback is not None:
                return packet
            return json.dumps(
                dict(
                    capo=0,
                    guide="Synthetic",
                    measures=[dict(start=0, end=1, numerator=4, denominator=4)],
                    events=[[0, 1, 0, 0.2, 0.5]],
                )
            ).encode()

    transport = SequenceTransport(None)
    budget, adapter = model(tmp_path, transport)
    monkeypatch.setattr(arranger, "ModalStudio", Studio)
    result = arranger.run_arrangement(
        synthetic_wav(),
        "test/selected",
        tmp_path / "attempt",
        adapter,
        config=ArrangementConfig(max_actions=4),
        create_sandbox=lambda: sandbox,
    )
    bodies = [body for path, body in transport.calls if path == "responses"]
    assert len(bodies) == result["actions"] == 4
    assert executed == ["listen('song.wav', 0, 1)", "submit('part.json')"]
    assert budget.total() == pytest.approx(0.08) and sandbox.terminated
    assert all(body["max_output_tokens"] == 16384 for body in bodies)
    assert all(
        bodies[1]["input"][0]["content"][0] == body["input"][0]["content"][0]
        for body in bodies[2:]
    )
    for body in bodies[2:]:
        text = body["input"][0]["content"][-1]["text"]
        assert "output-token limit" in text and "Empty response" not in text
        assert "Existing Python variables and files are unchanged" in text
    history = json.loads((tmp_path / "attempt/history.json").read_text())
    assert all(row["response_incomplete"] and row["code"] == "" for row in history[1:3])
    assert history[-1]["submitted"] == "part.json"


def test_request_prefix_cannot_escape_trusted_attempt(tmp_path):
    with pytest.raises(ValueError, match="safe request prefix"):
        OpenRouterPythonModel(
            config=ModelConfig(model_id="test/selected"),
            request_prefix="../escape",
            folder=tmp_path,
            budget=None,
            catalog_entry=INFO,
        )


def test_abandoned_pending_reservation_blocks_new_session(tmp_path):
    transport = Transport(response())
    budget = Budget(tmp_path, 1, transport=transport)
    budget.reserve("interrupted-request", 0.2)
    before = (tmp_path / "ledger.json").read_bytes()
    transport.calls.clear()

    restarted_budget, adapter = model(tmp_path, transport)
    with pytest.raises(RuntimeError, match="Unknown billing"):
        adapter("Synthetic", None, 100)
    assert not transport.calls
    assert restarted_budget.total() == 0.2
    assert (tmp_path / "ledger.json").read_bytes() == before


def test_actual_charge_exhausts_budget_before_next_dispatch(tmp_path):
    transport = Transport(response(cost=1.0))
    budget, adapter = model(tmp_path, transport)
    adapter("Synthetic", None, 100)
    assert budget.total() == 1.0
    before = len(transport.calls)
    with pytest.raises(RuntimeError, match="insufficient"):
        adapter("Synthetic", None, 100)
    assert len(transport.calls) == before


def test_uncapped_requests_record_actual_cost_without_reservations_or_credit_checks(
    tmp_path,
):
    transport = Transport(response(cost=2.0))
    budget, adapter = model(tmp_path, transport, cap=None)

    def pending_first():
        pending = json.loads((tmp_path / "ledger.json").read_text())
        assert pending[f"job-test-{adapter.turn - 1:02d}"] == {
            "cost": None,
            "state": "pending",
        }

    transport.before_dispatch = pending_first
    for _ in range(2):
        adapter("Long diagnostic output " * 10000, synthetic_wav(), 16384)
    assert budget.total() == 4.0
    assert [path for path, _ in transport.calls] == ["responses", "responses"]
    assert all("reserved" not in row for row in budget.rows.values())
    with pytest.raises(ValueError, match="already dispatched"):
        budget.begin("job-test-00")


def test_uncapped_unknown_billing_blocks_dispatch_after_restart(tmp_path):
    transport = Transport(response())
    budget = Budget(tmp_path, None, transport=transport)
    budget.begin("interrupted-request")
    with pytest.raises(RuntimeError, match="Unknown billing"):
        budget.total()
    _, adapter = model(tmp_path, transport, cap=None)
    with pytest.raises(RuntimeError, match="Unknown billing"):
        adapter("Synthetic", None, 16384)
    assert not transport.calls


@pytest.mark.parametrize("cost", [float("nan"), float("inf"), -0.1, "0", True])
def test_invalid_cost_never_releases_reply(tmp_path, cost):
    transport = Transport(response(cost=cost, generation=None), generation_header=None)
    budget, adapter = model(tmp_path, transport)
    with pytest.raises(RuntimeError, match="omitted billing"):
        adapter("Synthetic", None, 100)
    record = json.loads((tmp_path / "attempt/requests/job-test-00.json").read_text())
    assert "pass" in record["reply"]
    assert record["cost"] is None and budget.rows["job-test-00"]["state"] == "unknown"
    with pytest.raises(RuntimeError, match="Unknown billing"):
        adapter("Synthetic", None, 100)
    assert sum(path == "responses" for path, _ in transport.calls) == 1


def test_receipt_http_failure_is_not_unbilled_model_rejection(tmp_path):
    class ReceiptFailure(Transport):
        def __call__(self, path, body=None, **kwargs):
            if path.startswith("generation?"):
                self.calls.append((path, body))
                raise urllib.error.HTTPError(
                    "https://example.invalid", 404, "Missing", Message(), io.BytesIO()
                )
            return super().__call__(path, body, **kwargs)

    transport = ReceiptFailure(response(cost=None, generation=None))
    budget, adapter = model(tmp_path, transport)
    with pytest.raises(RuntimeError, match="omitted billing"):
        adapter("Synthetic", None, 100)
    record = json.loads((tmp_path / "attempt/requests/job-test-00.json").read_text())
    assert record["generation"] == "header-generation"
    assert record["state"] == "failed" and record["cost"] is None
    assert "404" in record["receipt_error"]
    assert budget.rows["job-test-00"]["state"] == "unknown"
    assert sum(path.startswith("generation?") for path, _ in transport.calls) == 1
    with pytest.raises(RuntimeError, match="Unknown billing"):
        adapter("Synthetic", None, 100)
    assert sum(path == "responses" for path, _ in transport.calls) == 1


def test_cancelled_provider_request_stays_accounted_without_retry(
    tmp_path, monkeypatch
):
    transport = Transport(KeyboardInterrupt())
    budget, adapter = model(tmp_path, transport)

    class Sandbox:
        sandbox_id = "synthetic"
        image_revision = "synthetic-image"
        terminated = False

        def upload(self, *args):
            pass

        def terminate(self):
            self.terminated = True

    sandbox = Sandbox()

    class Studio:
        def __init__(self, remote):
            assert remote is sandbox

        def prepare(self):
            pass

        def execute(self, code):
            pytest.fail("Cancelled request must not execute a cell")

    monkeypatch.setattr(arranger, "ModalStudio", Studio)
    with pytest.raises(KeyboardInterrupt):
        arranger.run_arrangement(
            synthetic_wav(),
            "test/selected",
            tmp_path / "attempt",
            adapter,
            create_sandbox=lambda: sandbox,
        )
    session = json.loads((tmp_path / "attempt/session.json").read_text())
    assert session["status"] == "cancelled" and session["sandbox_cleanup_confirmed"]
    assert sandbox.terminated and session["actions"] == 0
    record = json.loads((tmp_path / "attempt/requests/job-test-00.json").read_text())
    assert record["state"] == "cancelled" and record["cost"] is None
    assert record["generation"] == "header-generation"
    assert budget.rows["job-test-00"]["state"] == "unknown"
    assert budget.total() > 0
    assert transport.calls[-1][0] == "responses"
    assert (tmp_path / "attempt/requests/job-test-00.response").exists()
    with pytest.raises(RuntimeError, match="Unknown billing"):
        adapter("Synthetic", None, 100)
    assert sum(path == "responses" for path, _ in transport.calls) == 1


@pytest.mark.parametrize("provider_fails", [False, True])
def test_receipt_lookup_interruption_is_not_retried(tmp_path, provider_fails):
    class InterruptedReceipt(Transport):
        def __call__(self, path, body=None, **kwargs):
            if path.startswith("generation?"):
                self.calls.append((path, body))
                raise KeyboardInterrupt()
            return super().__call__(path, body, **kwargs)

    transport = InterruptedReceipt(
        TimeoutError("synthetic timeout") if provider_fails else response(cost=None)
    )
    budget, adapter = model(tmp_path, transport)
    with pytest.raises(KeyboardInterrupt):
        adapter("Synthetic", None, 100)
    record = json.loads((tmp_path / "attempt/requests/job-test-00.json").read_text())
    assert record["state"] == "cancelled" and record["cost"] is None
    assert budget.rows["job-test-00"]["state"] == "unknown"
    assert sum(path.startswith("generation?") for path, _ in transport.calls) == 1
    with pytest.raises(RuntimeError, match="Unknown billing"):
        adapter("Synthetic", None, 100)
    assert sum(path == "responses" for path, _ in transport.calls) == 1


def test_malformed_provider_metadata_preserves_known_charge(tmp_path):
    transport = Transport(dict(response(), status=123))
    budget, adapter = model(tmp_path, transport)
    with pytest.raises(ValidationError, match="response_status"):
        adapter("Synthetic", None, 100)
    receipt = RequestReceipt.model_validate_json(
        (tmp_path / "attempt/requests/job-test-00.json").read_text()
    )
    assert receipt.state is RequestState.FAILED
    assert receipt.cost == 0.02 and receipt.reply is None
    assert budget.rows["job-test-00"]["state"] == "settled"
    assert budget.total() == 0.02
    assert sum(path == "responses" for path, _ in transport.calls) == 1
    assert not any(path.startswith("generation?") for path, _ in transport.calls)


@pytest.mark.parametrize("price", [-1, float("nan"), float("inf"), "0", True])
def test_provider_price_validation(price):
    with pytest.raises(ValidationError, match="prompt"):
        MaxPrice.model_validate(dict(prompt=price, completion=0, request=0))


def test_provider_rule_rejects_unknown_fields():
    with pytest.raises(ValidationError, match="unknown"):
        ProviderRule.model_validate_json(
            json.dumps(
                dict(
                    require_parameters=True,
                    allow_fallbacks=False,
                    data_collection="deny",
                    max_price=dict(prompt=1, completion=2, request=0),
                    unknown=True,
                )
            )
        )


def test_usage_preserves_known_and_additional_provider_fields(tmp_path):
    usage = dict(
        cost=0.02,
        input_tokens=100,
        output_tokens=30,
        total_tokens=130,
        input_tokens_details=dict(
            cached_tokens=10,
            cache_write_tokens=20,
            cache_write_tokens_details=dict(
                ttl_12h_tokens=0, ttl_30m_tokens=20, new_ttl_tokens=3
            ),
            provider_cache_metadata={"new_field": 1},
        ),
        output_tokens_details=dict(reasoning_tokens=15, new_output_counter=2),
        cost_details=dict(
            upstream_inference_cost=0.015,
            upstream_inference_input_cost=0.01,
            upstream_inference_output_cost=0.005,
            provider_fee=0.005,
        ),
        is_byok=False,
        provider_extra={"example": [1, None, False]},
    )
    transport = Transport(dict(response(), usage=usage))
    budget, adapter = model(tmp_path, transport)
    adapter("Synthetic", None, 100)
    record = json.loads((tmp_path / "attempt/requests/job-test-00.json").read_text())
    assert record["usage"] == usage
    receipt = RequestReceipt.model_validate_json(json.dumps(record))
    assert isinstance(receipt.usage, RequestUsage)
    assert receipt.usage.input_tokens == 100 and receipt.usage.total_tokens == 130
    assert receipt.usage.input_tokens_details is not None
    assert receipt.usage.input_tokens_details.cached_tokens == 10
    assert receipt.usage.output_tokens_details is not None
    assert receipt.usage.output_tokens_details.reasoning_tokens == 15
    assert receipt.usage.cost_details is not None
    assert receipt.usage.cost_details.upstream_inference_cost == 0.015
    assert receipt.usage.model_dump(mode="json", exclude_unset=True) == usage
    assert budget.total() == 0.02


def test_malformed_usage_count_preserves_known_charge(tmp_path):
    transport = Transport(dict(response(), usage=dict(cost=0.02, input_tokens="bad")))
    budget, adapter = model(tmp_path, transport)
    with pytest.raises(ValidationError, match="input_tokens"):
        adapter("Synthetic", None, 100)
    receipt = RequestReceipt.model_validate_json(
        (tmp_path / "attempt/requests/job-test-00.json").read_text()
    )
    assert receipt.state is RequestState.FAILED
    assert receipt.cost == 0.02 and receipt.reply is None
    assert budget.rows["job-test-00"]["state"] == "settled"
    assert budget.total() == 0.02
    assert sum(path == "responses" for path, _ in transport.calls) == 1
    assert not any(path.startswith("generation?") for path, _ in transport.calls)
