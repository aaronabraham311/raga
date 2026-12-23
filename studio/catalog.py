from runner.arrangement.model import api
from runner.arrangement.schemas import ModelConfig

from .parsers import parse_model_catalog

GATEWAY_EFFORTS = ("none", "minimal", "low", "medium", "high", "xhigh", "max")


def available_models() -> list[ModelConfig]:
    catalog = parse_model_catalog(api("models"))
    models = []
    for model in catalog.data:
        if (
            "audio" not in model.architecture.input_modalities
            or "text" not in model.architecture.output_modalities
            or "/api/v1/responses" not in model.endpoints
        ):
            continue
        efforts: list[str | None] = [None]
        reasoning = model.reasoning
        if reasoning is not None and "supported_efforts" in reasoning.model_fields_set:
            efforts = list(
                GATEWAY_EFFORTS
                if reasoning.supported_efforts is None
                else reasoning.supported_efforts
            )
            if reasoning.mandatory:
                efforts = [effort for effort in efforts if effort != "none"]
            if not efforts:
                efforts = [None]
        for effort in efforts:
            config = ModelConfig(model_id=model.id, reasoning_effort=effort)
            if config not in models:
                models.append(config)
    if not models:
        raise ValueError("OpenRouter returned no compatible audio models")
    return models
