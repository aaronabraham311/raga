import json
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import patch

import pytest

from runner.enums import ResultStatus
from runner.langfuse import build_payload, publish_attempt, verify_attempt
from runner.tracing import read_attempt
from scripts.trace_smoke import create_fixture_attempts


def _spans(payload):
    return payload["resourceSpans"][0]["scopeSpans"][0]["spans"]


def _attributes(span):
    return {
        attribute["key"]: attribute["value"]["stringValue"]
        for attribute in span["attributes"]
    }


def _project(name="raga-dev"):
    return {"data": [{"id": "test-project", "name": name}]}


def _credentials(monkeypatch):
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "test-public")
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "test-secret")
    monkeypatch.setenv("LANGFUSE_BASE_URL", "https://us.cloud.langfuse.com")


def _observations(ids=()):
    return {"data": [{"id": item} for item in ids], "meta": {"cursor": None}}


def test_otlp_preserves_attempt_steps(tmp_path):
    timeout, repair, success = (
        read_attempt(path) for path in create_fixture_attempts(tmp_path)
    )
    for metadata, events, result in (repair, success):
        spans = _spans(build_payload(metadata, events, result))
        assert spans[0]["traceId"] == metadata.attempt_id
        assert all(span["parentSpanId"] == spans[0]["spanId"] for span in spans[1:])
        assert any(
            _attributes(span).get("langfuse.observation.input")
            == json.dumps("print(440)")
            for span in spans
        )
        assert any(
            _attributes(span).get("langfuse.observation.usage_details")
            == json.dumps({"input": 10, "output": 5})
            for span in spans
        )
        assert all(
            _attributes(span)["langfuse.trace.metadata.terminal_status"]
            == ResultStatus.COMPLETE
            for span in spans
        )
    timeout_spans = _spans(build_payload(*timeout))
    assert timeout_spans[0]["status"]["code"] == 2
    assert (
        next(span for span in timeout_spans if span["name"] == "run_python")["status"][
            "code"
        ]
        == 2
    )
    assert any(
        span["name"] == "validation_error" for span in _spans(build_payload(*repair))
    )


def test_publish_wire_and_repeat_without_duplicate(tmp_path, monkeypatch):
    _credentials(monkeypatch)
    path = create_fixture_attempts(tmp_path)[1]
    expected = _spans(build_payload(*read_attempt(path)))
    ids = [span["spanId"] for span in expected]
    with patch("runner.langfuse.HTTPSConnection") as connect:
        conn = connect.return_value
        response = conn.getresponse.return_value
        response.status = 200
        response.read.side_effect = [
            json.dumps(item).encode()
            for item in (
                _project(),
                _observations(),
                {},
                _project(),
                _project(),
                _observations(ids),
            )
        ]
        assert publish_attempt(path) == path.name
        assert publish_attempt(path) == path.name
        assert verify_attempt(path)
        calls = conn.request.call_args_list
        assert [call.args[0] for call in calls] == [
            "GET",
            "GET",
            "POST",
            "GET",
            "GET",
            "GET",
        ]
        _, target, body, headers = calls[2].args
        assert target == "/api/public/otel/v1/traces"
        assert headers["x-langfuse-ingestion-version"] == "4"
        assert headers["Authorization"] == "Bearer test-secret"
        assert headers["langfuse-project-id"] == "test-public"
        assert _spans(json.loads(body)) == expected
        assert connect.call_args.args[0] == "us.cloud.langfuse.com"
    assert len(list(path.glob("*.published"))) == 1


def test_publish_recovers_uncertain_ack_without_reposting(tmp_path, monkeypatch):
    _credentials(monkeypatch)
    path = create_fixture_attempts(tmp_path)[2]
    ids = [span["spanId"] for span in _spans(build_payload(*read_attempt(path)))]
    with patch(
        "runner.langfuse._request",
        side_effect=[
            _project(),
            _observations(),
            TimeoutError(),
            _project(),
            _observations(),
            _project(),
            _observations(ids),
            _project(),
        ],
    ) as request:
        with pytest.raises(TimeoutError):
            publish_attempt(path)
        with pytest.raises(RuntimeError, match="uncertain"):
            publish_attempt(path)
        assert publish_attempt(path) == path.name
        assert publish_attempt(path) == path.name
        assert [call.args[2] for call in request.call_args_list].count("POST") == 1


def test_publish_retries_failed_lookup_before_submission(tmp_path, monkeypatch):
    _credentials(monkeypatch)
    path = create_fixture_attempts(tmp_path)[0]
    with patch(
        "runner.langfuse._request",
        side_effect=[_project(), TimeoutError(), _project(), _observations(), {}],
    ) as request:
        with pytest.raises(TimeoutError):
            publish_attempt(path)
        assert not list(path.glob("*.pending"))
        assert publish_attempt(path) == path.name
        assert [call.args[2] for call in request.call_args_list].count("POST") == 1


def test_publish_rejects_partial_response(tmp_path, monkeypatch):
    _credentials(monkeypatch)
    path = create_fixture_attempts(tmp_path)[0]
    with patch(
        "runner.langfuse._request",
        side_effect=[
            _project(),
            _observations(),
            {"partialSuccess": {"rejectedSpans": "1"}},
        ],
    ):
        with pytest.raises(RuntimeError, match="rejected"):
            publish_attempt(path)
    assert not list(path.glob("*.published"))
    assert list(path.glob("*.pending"))


def test_hosted_export_requires_credentials(tmp_path, monkeypatch):
    for key in ("LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY"):
        monkeypatch.delenv(key, raising=False)
    path = create_fixture_attempts(tmp_path)[0]
    with (
        patch(
            "runner.langfuse.HTTPSConnection",
            side_effect=AssertionError("unexpected network call"),
        ),
        pytest.raises(ValueError, match="required"),
    ):
        publish_attempt(path)
    assert not list(path.glob("*.pending"))


def test_reimport_from_archive_without_receipt(tmp_path, monkeypatch):
    _credentials(monkeypatch)
    path = create_fixture_attempts(tmp_path)[2]
    ids = [span["spanId"] for span in _spans(build_payload(*read_attempt(path)))]
    with patch(
        "runner.langfuse._request", side_effect=[_project(), _observations(ids)]
    ) as request:
        assert publish_attempt(path) == path.name
        assert all(call.args[2] == "GET" for call in request.call_args_list)
    assert list(path.glob("*.published"))


def test_receipt_follows_project_after_key_rotation(tmp_path, monkeypatch):
    _credentials(monkeypatch)
    path = create_fixture_attempts(tmp_path)[2]
    with patch(
        "runner.langfuse._request",
        side_effect=[_project(), _observations(), {}, _project()],
    ) as request:
        assert publish_attempt(path) == path.name
        monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "new-public")
        monkeypatch.setenv("LANGFUSE_SECRET_KEY", "new-secret")
        assert publish_attempt(path) == path.name
        assert [call.args[2] for call in request.call_args_list].count("POST") == 1
    assert len(list(path.glob("*.published"))) == 1


def test_concurrent_publishers_cannot_reuse_stale_empty_lookup(tmp_path, monkeypatch):
    _credentials(monkeypatch)
    path = create_fixture_attempts(tmp_path)[0]
    checking = Event()
    release = Event()
    posts = []

    def request(host, headers, method, target, payload=None):
        if target == "/api/public/projects":
            return _project()
        if method == "POST":
            posts.append(payload)
            return {}
        if not checking.is_set():
            checking.set()
            assert release.wait(5)
        return _observations()

    with (
        patch("runner.langfuse._request", side_effect=request),
        ThreadPoolExecutor(max_workers=1) as executor,
    ):
        first = executor.submit(publish_attempt, path)
        assert checking.wait(5)
        try:
            with pytest.raises(RuntimeError, match="uncertain"):
                publish_attempt(path)
        finally:
            release.set()
        assert first.result(timeout=5) == path.name
    assert len(posts) == 1


def test_redaction_is_checked_before_hosted_export(tmp_path):
    path = create_fixture_attempts(tmp_path)[2]
    metadata, events, result = read_attempt(path)
    unsafe = events[0].model_copy(update={"text": 'password="secret-value"'})
    with pytest.raises(ValueError, match="sensitive data"):
        build_payload(metadata, (unsafe, *events[1:]), result)
