import base64
import json
import os
from http.client import HTTPSConnection
from typing import Protocol

from runner.enums import AgentTool
from runner.parsers import parse_openrouter_turn
from runner.schemas import ModelTurn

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
    ) -> None:
        self.name = name
        self.provider = provider or {
            DEFAULT_MODEL: "openai",
            AUDIO_MODEL: "openai",
            GEMINI_AUDIO_MODEL: "google-ai-studio",
        }.get(name)
        self.supports_audio = (
            name in (AUDIO_MODEL, GEMINI_AUDIO_MODEL)
            if supports_audio is None
            else supports_audio
        )
        self.reasoning_effort = reasoning_effort

    def respond(
        self,
        instructions: str,
        history: str,
        *,
        max_output_tokens: int,
        audio: bytes | None = None,
    ) -> ModelTurn:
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
        routing: dict = {
            "allow_fallbacks": False,
            "require_parameters": True,
            "data_collection": "deny",
        }
        if self.provider is not None:
            routing["only"] = [self.provider]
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
