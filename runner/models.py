import base64
import json
import os
from http.client import HTTPSConnection
from typing import Protocol

from runner.enums import AgentTool
from runner.parsers import parse_openrouter_turn
from runner.routing import validate_route
from runner.schemas import AgentLimits, ModelTurn, ProviderRouting, RouteCapabilities

DEFAULT_MODEL = "openai/gpt-6.1-terra"
AUDIO_MODEL = "openai/gpt-6.3-astra"
GEMINI_AUDIO_MODEL = "google/gemini-helium"
MAX_INLINE_AUDIO_BYTES = 50 * 1024 * 1024
TOOLS = (
    {
        "type": "function",
        "name": AgentTool.RUN_PYTHON.value,
        "description": "Execute Python in the isolated clip sandbox.",
        "strict": True,
        "parameters": {
            "type": "object",
            "properties": {"code": {"type": "string"}},
            "required": ["code"],
            "additionalProperties": False,
        },
    },
    {
        "type": "function",
        "name": AgentTool.SUBMIT.value,
        "description": "Validate and submit the prediction JSON file.",
        "strict": True,
        "parameters": {
            "type": "object",
            "properties": {},
            "required": [],
            "additionalProperties": False,
        },
    },
)


class ModelAdapter(Protocol):
    @property
    def name(self) -> str: ...

    @property
    def supports_audio(self) -> bool: ...

    def respond(
        self,
        instructions: str,
        history: str,
        *,
        max_output_tokens: int,
        audio: bytes | None = None,
    ) -> ModelTurn: ...


class OpenRouterModel:
    def __init__(
        self,
        name: str = DEFAULT_MODEL,
        *,
        provider: str | None = None,
        supports_audio: bool | None = None,
        reasoning_effort: str | None = "low",
        capabilities: RouteCapabilities | None = None,
    ) -> None:
        self.name = name
        default_provider = {
            DEFAULT_MODEL: "openai",
            AUDIO_MODEL: "openai",
            GEMINI_AUDIO_MODEL: "google-ai-studio",
        }.get(name)
        self.provider = provider or default_provider
        self.supports_audio = (
            name in (AUDIO_MODEL, GEMINI_AUDIO_MODEL)
            if supports_audio is None
            else supports_audio
        )
        self.reasoning_effort = reasoning_effort
        self.capabilities = capabilities
        if self.capabilities is None and (
            (default_provider is not None and self.provider == default_provider)
            or supports_audio is not None
        ):
            self.capabilities = RouteCapabilities(
                model=name,
                provider=self.provider or "",
                native_audio=self.supports_audio,
                tools=True,
                reasoning_efforts=("low",),
                max_output_tokens=AgentLimits().max_output_tokens,
                source="legacy controller contract; supply an explicit snapshot for other capabilities",
            )
        if capabilities is not None:
            self.supports_audio = capabilities.native_audio

    def validate_route(
        self, *, native_audio: bool, max_output_tokens: int
    ) -> ProviderRouting:
        return validate_route(
            self.name,
            self.provider,
            self.capabilities,
            native_audio=native_audio,
            tools=True,
            reasoning_effort=self.reasoning_effort,
            max_output_tokens=max_output_tokens,
            permit_audio_transfer=True,
            permit_sandbox_transfer=True,
        )

    def respond(
        self,
        instructions: str,
        history: str,
        *,
        max_output_tokens: int,
        audio: bytes | None = None,
    ) -> ModelTurn:
        provider_routing = self.validate_route(
            native_audio=audio is not None, max_output_tokens=max_output_tokens
        )
        model_input: str | list[dict] = history
        if audio is not None:
            if not self.supports_audio:
                raise ValueError("model does not support native audio input")
            prefix = "data:audio/wav;base64,"
            if (
                not audio
                or len(prefix) + 4 * ((len(audio) + 2) // 3) > MAX_INLINE_AUDIO_BYTES
            ):
                raise ValueError(
                    "audio exceeds the inline audio size limit or is empty"
                )
            model_input = [
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "input_audio",
                            "audio_url": prefix
                            + base64.b64encode(audio).decode("ascii"),
                        },
                        {"type": "input_text", "text": history},
                    ],
                }
            ]
        # The API key is read only in the trusted controller process.
        api_key = os.environ["OPENROUTER_API_KEY"]
        routing = provider_routing.model_dump(mode="json")
        request: dict = {
            "model": self.name,
            "instructions": instructions,
            "input": model_input,
            "tools": TOOLS,
            "tool_choice": "required",
            "max_output_tokens": max_output_tokens,
            "store": False,
            "provider": routing,
        }
        # OpenRouter's OpenAI endpoints reject parallel_tool_calls with strict
        # parameter routing. The response parser still requires one tool call.
        if self.provider is None or self.provider.split("/", 1)[0] != "openai":
            request["parallel_tool_calls"] = False
        if self.reasoning_effort is not None:
            request["reasoning"] = {"effort": self.reasoning_effort}
        connection = HTTPSConnection("openrouter.ai", timeout=60)
        try:
            connection.request(
                "POST",
                "/api/v1/responses",
                body=json.dumps(request),
                headers={
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json",
                    "X-OpenRouter-Metadata": "enabled",
                },
            )
            response = connection.getresponse()
            if response.status != 200:
                raise RuntimeError(f"model API returned HTTP {response.status}")
            raw = response.read(1024 * 1024 + 1)
            if len(raw) > 1024 * 1024:
                raise ValueError("model response exceeds read limit")
            return parse_openrouter_turn(raw)
        finally:
            connection.close()
