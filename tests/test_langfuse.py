import json

import pytest

from runner.enums import ResultStatus
from runner.langfuse import build_payload
from runner.tracing import read_attempt
from scripts.trace_smoke import create_fixture_attempts


def _spans(payload):
    return payload["resourceSpans"][0]["scopeSpans"][0]["spans"]


def _attributes(span):
    return {
        attribute["key"]: attribute["value"]["stringValue"]
        for attribute in span["attributes"]
    }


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


def test_redaction_is_checked_before_hosted_export(tmp_path):
    path = create_fixture_attempts(tmp_path)[2]
    metadata, events, result = read_attempt(path)
    unsafe = events[0].model_copy(update={"text": 'password="secret-value"'})
    with pytest.raises(ValueError, match="sensitive data"):
        build_payload(metadata, (unsafe, *events[1:]), result)
