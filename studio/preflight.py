from collections.abc import Callable
from decimal import Decimal, InvalidOperation
from pathlib import Path
from urllib.parse import quote

from runner.arrangement.audio import MAX_UPLOAD_BYTES, prepared_metadata
from runner.arrangement.schemas import ArrangementConfig, ModelConfig

from .catalog import GATEWAY_EFFORTS
from .files import read_regular
from .parsers import parse_endpoint_catalog, parse_model_catalog
from .schemas import CatalogPricing, PreflightEvidence, ProviderEndpoint


class IncompatibleGeneration(ValueError):
    pass


class PreflightUnavailable(RuntimeError):
    pass


def _rate(value: str) -> Decimal:
    rate = Decimal(value)
    if not rate.is_finite() or rate < 0:
        raise ValueError("Unknown provider price")
    return rate


def _within_price(endpoint: CatalogPricing, model: CatalogPricing) -> bool:
    return (
        max(_rate(endpoint.prompt), _rate(endpoint.audio))
        <= max(_rate(model.prompt), _rate(model.audio)) * Decimal("1.12")
        and _rate(endpoint.completion) <= _rate(model.completion) * Decimal("1.12")
        and _rate(endpoint.request) == 0
    )


def _endpoint_problem(
    endpoint: ProviderEndpoint,
    model: ModelConfig,
    config: ArrangementConfig,
    pricing: CatalogPricing,
) -> str | None:
    if endpoint.status is not None and endpoint.status != 0:
        return "The provider endpoint is unavailable."
    if endpoint.service_tier is not None and model.provider != endpoint.tag:
        return "The provider requires an explicitly selected service tier."
    if model.provider is not None and not (
        endpoint.tag == model.provider or endpoint.tag.startswith(model.provider + "/")
    ):
        return "The selected provider does not serve this model."
    parameters = endpoint.supported_parameters
    if not {"max_tokens", "max_completion_tokens"}.intersection(parameters):
        return "The provider does not support the required output-token limit."
    if model.reasoning_effort is not None and not {
        "reasoning",
        "reasoning_effort",
    }.intersection(parameters):
        return "The provider does not support the selected reasoning setting."
    if (
        endpoint.max_completion_tokens is not None
        and config.max_output_tokens > endpoint.max_completion_tokens
    ):
        return f"The provider allows only {endpoint.max_completion_tokens:,} output tokens; this arrangement requires {config.max_output_tokens:,}."
    if (
        config.max_output_tokens >= endpoint.context_length
        or endpoint.max_prompt_tokens == 0
    ):
        return "The provider context window cannot fit this arrangement request."
    if not _within_price(endpoint.pricing, pricing):
        return "The provider does not meet this arrangement’s price restrictions."
    return None


def check_generation(
    model: ModelConfig,
    config: ArrangementConfig,
    source: Path,
    transport: Callable[[str], object],
) -> PreflightEvidence:
    try:
        audio = read_regular(source, MAX_UPLOAD_BYTES)
        prepared_metadata(audio)
    except (OSError, ValueError) as exc:
        raise IncompatibleGeneration(
            "This saved recording is invalid or exceeds the 15-minute/256 MiB recording limits. Import it again."
        ) from exc
    if not any(memoryview(audio)[44:]):
        raise IncompatibleGeneration(
            "This recording is silent. Choose a recording with audible music."
        )
    try:
        catalog = parse_model_catalog(transport("models"))
        selected = next(
            (item for item in catalog.data if item.id == model.model_id), None
        )
        if selected is None:
            raise IncompatibleGeneration(
                "This model is no longer available. Choose another model."
            )
        if (
            "audio" not in selected.architecture.input_modalities
            or "text" not in selected.architecture.output_modalities
            or "/api/v1/responses" not in selected.endpoints
        ):
            raise IncompatibleGeneration(
                "This model does not support Studio’s audio-input and text-output request."
            )
        reasoning = selected.reasoning
        if model.reasoning_effort is not None:
            efforts = (
                GATEWAY_EFFORTS
                if reasoning is not None
                and reasoning.supported_efforts is None
                and "supported_efforts" in reasoning.model_fields_set
                else reasoning.supported_efforts
                if reasoning is not None
                else []
            )
            if (
                not efforts
                or model.reasoning_effort not in efforts
                or (
                    reasoning is not None
                    and reasoning.mandatory
                    and model.reasoning_effort == "none"
                )
            ):
                raise IncompatibleGeneration(
                    "This model no longer supports the selected reasoning level. Choose another level or model."
                )
        if selected.pricing is None:
            raise ValueError("Missing model pricing")
        endpoints = parse_endpoint_catalog(
            transport("models/" + quote(model.model_id, safe="/") + "/endpoints")
        ).data
        if endpoints.id != model.model_id:
            raise ValueError("Provider metadata identifies a different model")
        if (
            "audio" not in endpoints.architecture.input_modalities
            or "text" not in endpoints.architecture.output_modalities
        ):
            raise IncompatibleGeneration(
                "No provider route supports Studio’s audio-input and text-output request."
            )
        routes: list[str] = []
        problems: list[str] = []
        rejected: list[str] = []
        for endpoint in endpoints.endpoints:
            problem = _endpoint_problem(endpoint, model, config, selected.pricing)
            if problem:
                problems.append(problem)
                rejected.append(endpoint.tag)
            elif endpoint.tag not in routes:
                routes.append(endpoint.tag)
        routes = [tag for tag in routes if tag not in rejected]
        if not routes:
            reason = (
                problems[0]
                if problems and len(set(problems)) == 1
                else "No provider route meets the selected reasoning, output-token, context and price requirements. Choose another model or reasoning level."
            )
            raise IncompatibleGeneration(reason)
        ignored = [
            tag
            for tag in rejected
            if any(tag.startswith(allowed + "/") for allowed in routes)
        ]
        return PreflightEvidence(
            allowed=routes, ignored=list(dict.fromkeys(ignored)), catalog=catalog
        )
    except IncompatibleGeneration:
        raise
    except (OSError, ValueError, InvalidOperation, RuntimeError) as exc:
        raise PreflightUnavailable(
            "Could not verify current provider compatibility. Try checking again before starting generation."
        ) from exc
