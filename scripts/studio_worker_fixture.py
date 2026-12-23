import json
import math
import time
from unittest.mock import patch

from runner import arranger
from runner.arrangement.audio import prepared_metadata
from runner.arrangement.schemas import ModelConfig
from runner.arrangement.studio_tools import listen_bytes
from studio.worker import execute_job

MODELS = ("fixture/acoustic", "fixture/slow")
MODEL_CONFIGS = (
    [ModelConfig(model_id=model) for model in MODELS]
    + [
        ModelConfig(model_id="openai/gpt-6.3-astra", reasoning_effort=effort)
        for effort in ("low", "medium", "high")
    ]
    + [ModelConfig(model_id=MODELS[0], reasoning_effort="high")]
    + [ModelConfig(model_id="fixture/default", reasoning_effort=None)]
    + [ModelConfig(model_id="fixture/limited")]
)


def fixture_catalog(path, **kwargs):
    model_ids = list(dict.fromkeys(config.model_id for config in MODEL_CONFIGS))
    if path == "models":
        return {
            "data": [
                {
                    "id": model,
                    "architecture": {
                        "input_modalities": ["text", "audio"],
                        "output_modalities": ["text"],
                    },
                    "endpoints": ["/api/v1/responses"],
                    "reasoning": {
                        "supported_efforts": list(
                            dict.fromkeys(
                                config.reasoning_effort
                                for config in MODEL_CONFIGS
                                if config.model_id == model
                                and config.reasoning_effort is not None
                            )
                        )
                    },
                    "pricing": {"prompt": "0.000001", "completion": "0.000001"},
                }
                for model in model_ids
            ]
            + [
                {
                    "id": "openai/gpt-6-luna",
                    "architecture": {
                        "input_modalities": ["text"],
                        "output_modalities": ["text"],
                    },
                    "endpoints": ["/api/v1/responses"],
                    "pricing": {"prompt": "0.0000001", "completion": "0.0000005"},
                }
            ]
        }
    if path.startswith("models/") and path.endswith("/endpoints"):
        return {
            "data": {
                "id": path[7:-10],
                "architecture": {
                    "input_modalities": ["text", "audio"],
                    "output_modalities": ["text"],
                },
                "endpoints": [
                    {
                        "tag": "fixture",
                        "status": 0,
                        "context_length": 1000000,
                        "max_completion_tokens": 1024
                        if path[7:-10] == "fixture/limited"
                        else 100000,
                        "supported_parameters": ["max_tokens", "reasoning"],
                        "pricing": {"prompt": "0.000001", "completion": "0.000001"},
                    }
                ],
            }
        }
    raise AssertionError(path)


class FixtureSandbox:
    sandbox_id = "offline-fixture"
    image_revision = "offline-fixture"

    def upload(self, path, data):
        pass

    def terminate(self):
        pass


class FixtureStudio:
    def __init__(self, sandbox):
        pass

    def prepare(self):
        pass

    def execute(self, code):
        return 0, "Offline fixture submission", {"submit": "part.json"}

    def artifact(self, path, *, playback=None):
        raise NotImplementedError


def fixture_job(
    library, job, cancelled, progress=None, notify=None, *, walkthrough=False
):
    if job.configuration.model.model_id == MODELS[1]:
        for _ in range(400):
            if cancelled():
                raise KeyboardInterrupt
            time.sleep(0.05)
        raise RuntimeError("Slow fixture ended without a result")
    audio = library.source_audio(job.song_id).read_bytes()
    duration = prepared_metadata(audio).duration_seconds
    submission = dict(
        capo=0,
        guide="Offline worker fixture. Synthetic picking verifies the application flow; this is not a transcription of the recording.",
        chords=[
            dict(
                start=0,
                end=duration,
                chord="Am",
                frets=[-1, 0, 2, 2, 1, 0],
                fingers=[0, 0, 2, 3, 1, 0],
            )
        ],
        measures=[
            dict(
                start=float(t),
                end=min(float(t + 2), duration),
                numerator=4,
                denominator=4,
            )
            for t in range(0, math.ceil(duration), 2)
        ],
        events=[
            [round(i * 0.5, 6), string, fret, min(0.35, duration - i * 0.5), 0.65]
            for i in range(max(1, int(duration * 2) - 1))
            for string, fret in [(5, 0), (2, 1)]
        ],
    )

    def pause(seconds):
        if walkthrough:
            time.sleep(seconds)

    class Studio(FixtureStudio):
        requested_clip = False

        def prepare(self):
            pause(1.0)

        def execute(self, code):
            pause(0.8)
            if walkthrough and not self.requested_clip:
                self.requested_clip = True
                return 0, "", {"listen": ["song.wav", 0, 6]}
            return super().execute(code)

        def artifact(self, path, *, playback=None):
            pause(1.0)
            if playback:
                return listen_bytes(audio, *playback)
            return json.dumps(submission).encode()

    def transport(path, body=None, **kwargs):
        if path == "models" or path.endswith("/endpoints"):
            return fixture_catalog(path)
        if path in ("credits", "auth/key"):
            return {
                "data": {"total_credits": 100, "total_usage": 0, "limit_remaining": 100}
            }
        if path != "responses":
            raise AssertionError(path)
        assert body is not None
        narration = body["model"] == "openai/gpt-6-luna"
        pause(0.4 if narration else 2.0)
        response = {
            "id": "offline-fixture",
            "model": job.configuration.model.model_id,
            "status": "completed",
            "usage": {"cost": 0.0},
            "output": [
                {
                    "type": "message",
                    "content": [
                        {
                            "type": "output_text",
                            "text": "Preparing an opening excerpt for the arranger to review."
                            if narration
                            else "```python\npass\n```",
                        }
                    ],
                }
            ],
        }
        kwargs["response_path"].write_text(json.dumps(response))
        kwargs["progress"]("offline-fixture")
        return response

    with (
        patch("studio.worker.api", transport),
        patch("runner.arrangement.model.api", transport),
        patch.object(arranger, "ModalStudio", Studio),
        patch("runner.arranger.ModalSandbox.create", return_value=FixtureSandbox()),
    ):
        execute_job(library, job, cancelled, progress, notify)
