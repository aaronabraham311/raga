import pytest

from studio import catalog


def entry(model_id="test/audio", **fields):
    return {
        "id": model_id,
        "architecture": {
            "input_modalities": ["audio", "text"],
            "output_modalities": ["text"],
        },
        "endpoints": ["/api/v1/responses"],
        **fields,
    }


def test_catalog_expands_actual_efforts_and_filters_incompatible_models(monkeypatch):
    rows = [
        entry(reasoning={"supported_efforts": ["high", "low"], "mandatory": True}),
        entry("test/default"),
        entry("test/no-effort", reasoning={"mandatory": True}),
        entry(
            "test/text",
            architecture={"input_modalities": ["text"], "output_modalities": ["text"]},
        ),
        entry("test/chat-only", endpoints=["/api/v1/chat/completions"]),
        entry(
            "test/audio-out",
            architecture={
                "input_modalities": ["audio"],
                "output_modalities": ["audio"],
            },
        ),
    ]
    monkeypatch.setattr(catalog, "api", lambda path: {"data": rows})
    models = catalog.available_models()
    assert [(m.model_id, m.reasoning_effort) for m in models] == [
        ("test/audio", "high"),
        ("test/audio", "low"),
        ("test/default", None),
        ("test/no-effort", None),
    ]


def test_null_efforts_allow_gateway_levels_but_mandatory_excludes_none(monkeypatch):
    monkeypatch.setattr(
        catalog,
        "api",
        lambda path: {
            "data": [
                entry(reasoning={"supported_efforts": None, "mandatory": True}),
                entry("test/optional", reasoning={"supported_efforts": None}),
                entry(
                    "test/explicit",
                    reasoning={"supported_efforts": ["none", "low"], "mandatory": True},
                ),
            ]
        },
    )
    models = catalog.available_models()
    assert {m.reasoning_effort for m in models if m.model_id == "test/audio"} == set(
        catalog.GATEWAY_EFFORTS
    ) - {"none"}
    assert {m.reasoning_effort for m in models if m.model_id == "test/optional"} == set(
        catalog.GATEWAY_EFFORTS
    )
    assert [m.reasoning_effort for m in models if m.model_id == "test/explicit"] == [
        "low"
    ]


@pytest.mark.parametrize("rows", [[], [entry(endpoints=[])]])
def test_empty_compatible_catalog_is_not_an_invented_fallback(monkeypatch, rows):
    monkeypatch.setattr(catalog, "api", lambda path: {"data": rows})
    with pytest.raises(ValueError, match="no compatible"):
        catalog.available_models()
