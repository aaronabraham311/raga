from runner.schemas import ProviderRouting, RouteCapabilities


def validate_route(
    model: str,
    provider: str | None,
    capabilities: RouteCapabilities | None,
    *,
    native_audio: bool,
    tools: bool,
    reasoning_effort: str | None,
    max_output_tokens: int,
    permit_audio_transfer: bool,
    permit_sandbox_transfer: bool = False,
) -> ProviderRouting:
    if capabilities is None:
        raise ValueError("route requires a model/provider capability snapshot")
    if (model, provider) != (capabilities.model, capabilities.provider):
        raise ValueError("model/provider differs from capability snapshot")
    if not capabilities.responses_api:
        raise ValueError("route does not support the Responses endpoint")
    if native_audio and not capabilities.native_audio:
        raise ValueError("selected model/provider does not support native audio")
    if native_audio and not permit_audio_transfer:
        raise ValueError("native audio transfer is not permitted")
    if tools and not capabilities.tools:
        raise ValueError("selected model/provider does not support tools")
    if tools and not permit_sandbox_transfer:
        raise ValueError("sandbox audio transfer is not permitted")
    if (
        reasoning_effort is not None
        and reasoning_effort not in capabilities.reasoning_efforts
    ):
        raise ValueError("unsupported reasoning effort for model/provider")
    if not 16 <= max_output_tokens <= capabilities.max_output_tokens:
        raise ValueError("output token budget exceeds model/provider capability")
    return ProviderRouting(only=(capabilities.provider,))
