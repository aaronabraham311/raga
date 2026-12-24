from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Protocol

from evals.experiment_plan import sha256
from evals.refinement.parsers import Clip
from evals.refinement.schemas import Call, Measurement, Plan
from evals.requests import RequestArchive
from evals.schemas import ModelRoute, TrialRequest
from evals.spending.guard import ACTIVE_SPENDING, sandbox_allowance
from evals.transcription_model import provider_request, send_request
from evals.transcription_program import run_cell
from runner.enums import TranscriptionMode
from runner.modal_sandbox import ModalSandbox
from runner.sandbox import open_clip
from runner.schemas import ModelUsage, TranscriptionTurn


class Runtime(Protocol):
    def respond(self, call: Call, number: int) -> TranscriptionTurn: ...
    def measure(self, wav: bytes, code: str) -> Measurement: ...


class Offline:
    def respond(self, call: Call, number: int) -> TranscriptionTurn:
        window = call.packet.required_window
        text = (
            Plan(
                start=window.start if window else 0,
                end=window.end if window else min(1.0, call.packet.duration_s),
                alternatives="original or revised",
                test="offline placeholder",
                code="print(0)",
            ).model_dump_json()
            if number == 1
            else "KEEP"
        )
        return TranscriptionTurn(text=text, usage=ModelUsage(cost_usd=0.0))

    def measure(self, wav: bytes, code: str) -> Measurement:
        return Measurement(output="offline substitute")


@dataclass
class Live:
    attempt: Path
    clip: Clip
    route: ModelRoute
    oracle: bool = False

    def request(
        self, prompt: str, audio: bytes | None, sandbox_audio: bytes | None = None
    ) -> TrialRequest:
        if ACTIVE_SPENDING.get() is None or not self.route.permit_sandbox_transfer:
            raise ValueError(
                "refinement requires spending guard and sandbox permission"
            )
        identity = self.clip.pair.model_dump_json()
        if self.oracle:
            identity = "oracle:" + identity
        return TrialRequest(
            trial_id=sha256(identity.encode()),
            job=self.clip.job,
            audio=audio,
            sandbox_audio=sandbox_audio,
            prompt=prompt,
            route=self.route,
            mode=TranscriptionMode.DIRECT,
        )

    def respond(self, call: Call, number: int) -> TranscriptionTurn:
        request = self.request(call.model_dump_json(), self.clip.audio)
        body = provider_request(
            request,
            call.instructions,
            call.packet.model_dump_json(),
            audio=request.audio,
            max_output_tokens=call.max_output_tokens,
        )
        archive = RequestArchive.create(self.attempt, request, f"model-{number}", body)
        archive.authorize_send(request)
        turn = send_request(body, self.route.wall_time_s, archive=archive)
        archive.save_turn(turn)
        return turn

    def measure(self, wav: bytes, code: str) -> Measurement:
        request = self.request(code, None, wav)
        with (
            sandbox_allowance(request, self.attempt) as allowance,
            open_clip(
                partial(
                    ModalSandbox.create,
                    persistent_python=True,
                    include_soundfile=True,
                    lifetime_seconds=int(self.route.wall_time_s),
                    tags=allowance.tags,
                ),
                wav,
                on_created=lambda sandbox: allowance.created(sandbox.sandbox_id),
            ) as sandbox,
        ):
            try:
                output, status = run_cell(sandbox, code)
            except TimeoutError:
                return Measurement(error="measurement timed out")
            if status or not output.strip():
                return Measurement(error="measurement failed or empty")
            return Measurement(output=output[:2000])
