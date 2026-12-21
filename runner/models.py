import json
import os
from http.client import HTTPSConnection
from typing import Protocol

from runner.enums import AgentTool
from runner.parsers import parse_openai_turn
from runner.schemas import ModelTurn

DEFAULT_MODEL = "gpt-6.1-terra"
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

    def respond(
        self, instructions: str, history: str, *, max_output_tokens: int
    ) -> ModelTurn: ...


class OpenAIModel:
    def __init__(self, name: str = DEFAULT_MODEL) -> None:
        self.name = name

    def respond(
        self, instructions: str, history: str, *, max_output_tokens: int
    ) -> ModelTurn:
        # The API key is read only in the trusted controller process.
        api_key = os.environ["OPENAI_API_KEY"]
        body = json.dumps(
            {
                "model": self.name,
                "instructions": instructions,
                "input": history,
                "tools": TOOLS,
                "tool_choice": "required",
                "parallel_tool_calls": False,
                "reasoning": {"effort": "low"},
                "max_output_tokens": max_output_tokens,
                "store": False,
            }
        )
        connection = HTTPSConnection("api.openai.com", timeout=60)
        try:
            connection.request(
                "POST",
                "/v1/responses",
                body=body,
                headers={
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json",
                },
            )
            response = connection.getresponse()
            if response.status != 200:
                raise RuntimeError(f"model API returned HTTP {response.status}")
            raw = response.read(1024 * 1024 + 1)
            if len(raw) > 1024 * 1024:
                raise ValueError("model response exceeds read limit")
            return parse_openai_turn(raw)
        finally:
            connection.close()
