import base64
import json
import os
from http.client import HTTPSConnection

from evals.parsers import parse_saved_response
from evals.requests import MAX_RESPONSE_BYTES, RequestArchive
from evals.schemas import TrialRequest
from runner.enums import TranscriptionMode
from runner.models import MAX_INLINE_AUDIO_BYTES, TOOLS
from runner.routing import validate_route
from runner.schemas import Listen, TranscriptionTurn


def provider_request(
    request: TrialRequest,
    instructions: str,
    history: str,
    *,
    audio: bytes | None,
    max_output_tokens: int,
) -> dict:
    route = request.route
    direct = request.mode in (
        TranscriptionMode.DIRECT,
        TranscriptionMode.DIRECT_MULTITURN,
    )
    routing = validate_route(
        route.model,
        route.provider,
        route.capabilities,
        native_audio=audio is not None
        or request.audio is not None
        or request.mode == TranscriptionMode.PYTHON_LISTEN,
        tools=not direct,
        reasoning_effort=route.reasoning_effort,
        max_output_tokens=route.max_output_tokens,
        permit_audio_transfer=route.permit_audio_transfer,
        permit_sandbox_transfer=route.permit_sandbox_transfer,
    )
    content = [{"type": "input_text", "text": history}]
    if audio is not None:
        prefix = "data:audio/wav;base64,"
        if (
            not audio
            or len(prefix) + 4 * ((len(audio) + 2) // 3) > MAX_INLINE_AUDIO_BYTES
        ):
            raise ValueError("audio exceeds inline limit or is empty")
        content.insert(
            0,
            {
                "type": "input_audio",
                "audio_url": prefix + base64.b64encode(audio).decode("ascii"),
            },
        )
    body = {
        "model": route.model,
        "instructions": instructions,
        "input": [{"role": "user", "content": content}],
        "max_output_tokens": max_output_tokens,
        "store": False,
        "provider": routing.model_dump(mode="json"),
    }
    if route.reasoning_effort is not None:
        body["reasoning"] = {"effort": route.reasoning_effort}
    if not direct:
        tools = list(TOOLS)
        if request.mode == TranscriptionMode.PYTHON_LISTEN:
            schema = Listen.model_json_schema()
            schema["properties"].pop("name")
            schema["required"] = ["source", "start", "end"]
            tools.append(
                {
                    "type": "function",
                    "name": "listen",
                    "description": "Listen to original audio or a Python-rendered candidate WAV over clip-relative seconds.",
                    "strict": True,
                    "parameters": schema,
                }
            )
        body["tools"] = tools
        body["tool_choice"] = "required"
        if route.provider.split("/", 1)[0] != "openai":
            body["parallel_tool_calls"] = False
    return body


def send_request(
    body: dict, timeout_s: float, *, archive: RequestArchive
) -> TranscriptionTurn:
    connection = HTTPSConnection("openrouter.ai", timeout=min(timeout_s, 60))
    try:
        connection.request(
            "POST",
            "/api/v1/responses",
            body=json.dumps(body),
            headers={
                "Authorization": "Bearer " + os.environ["OPENROUTER_API_KEY"],
                "Content-Type": "application/json",
                "X-OpenRouter-Metadata": "enabled",
            },
        )
        response = connection.getresponse()
        generation = response.getheader("X-Generation-Id")
        archive.save_receipt(response.status, generation)
        raw = response.read(MAX_RESPONSE_BYTES + 1)
        archive.save_response(raw)
        if response.status != 200:
            raise RuntimeError(f"model API returned HTTP {response.status}")
        if len(raw) > MAX_RESPONSE_BYTES:
            raise ValueError("model response exceeds read limit")
        return parse_saved_response(
            raw, direct="tools" not in body, generation_id=generation
        )
    finally:
        connection.close()
