import hashlib
import io
import json
import time
import wave
from collections.abc import Callable
from functools import partial
from pathlib import Path

from evals.enums import ExecutionKind
from evals.parsers import parse_direct_revision
from evals.persistence import save_private
from evals.requests import RequestArchive
from evals.resources import save_resources
from evals.schemas import (
    DirectObservation,
    DirectRevision,
    TranscriptionProgram,
    TrialRequest,
)
from evals.spending.guard import SpendingBlocked, sandbox_allowance
from evals.transcription_audio import listening_excerpt
from evals.transcription_model import provider_request, send_request
from evals.transcription_program import run_cell, save_cell, save_program, start_program
from runner.controller import PREDICTION_PATH, _failure, _run_python
from runner.enums import (
    ErrorCode,
    ListeningSource,
    ResultStatus,
    TraceEventKind,
    TranscriptionMode,
    TranscriptionTask,
)
from runner.modal_sandbox import ModalSandbox
from runner.parsers import parse_direct_prediction, parse_prediction
from runner.sandbox import CLIP_PATH, MAX_READ_BYTES, Sandbox, open_clip
from runner.schemas import (
    ChordEvent,
    ChordPrediction,
    CompletedResult,
    Listen,
    MelodyPrediction,
    ModelUsage,
    NoteEvent,
    NotesPrediction,
    RunPython,
    Submit,
    TranscriptionObservation,
    TranscriptionResult,
    TranscriptionTurn,
)
from runner.tracing import AttemptTrace, read_attempt, redact, write_private_file

CANDIDATE_PATH = "/tmp/raga/listen.wav"
EXCERPT_PATH = "/tmp/raga/listen-excerpt.wav"


def _prediction_example(request: TrialRequest) -> str:
    job = request.job
    if job.task == TranscriptionTask.NOTES:
        prediction = NotesPrediction(
            v=1,
            task=job.task,
            events=(NoteEvent(start=0, end=job.duration_s, midi=60),),
        )
    elif job.task == TranscriptionTask.CHORDS:
        prediction = ChordPrediction(
            v=1,
            task=job.task,
            events=(ChordEvent(start=0, end=job.duration_s, chord="C"),),
        )
    else:
        return ""
    if request.mode == TranscriptionMode.DIRECT_MULTITURN:
        example = DirectRevision(final=True, prediction=prediction)
    else:
        example = prediction
    return f"Format only. JSON example: {example.model_dump_json()}\n"


def instructions(request: TrialRequest) -> str:
    schema = {
        TranscriptionTask.CHORDS: ChordPrediction,
        TranscriptionTask.MELODY: MelodyPrediction,
        TranscriptionTask.NOTES: NotesPrediction,
    }[request.job.task]
    example = _prediction_example(request)
    task_format = (
        "Cover the full clip; use N for silence. "
        if request.job.task == TranscriptionTask.CHORDS
        else "Return individual note intervals; an empty event list means silence. "
    )
    if request.mode == TranscriptionMode.DIRECT_MULTITURN:
        return (
            f"Transcribe {request.job.task.value} from the {request.job.duration_s}-second recording. "
            "Use clip-relative seconds and concert pitch. "
            f"{task_format}"
            "Original native audio is available on every turn. You have no tools or code execution. "
            "Return one JSON object with prediction and final fields. "
            "Set final=false to save a draft and continue revising, or final=true when finished. "
            "A valid final prediction ends the trial immediately. No revision is required. "
            f"Schema: {json.dumps(DirectRevision.model_json_schema())}. "
            f"{example}"
            f"Limits: {request.route.max_turns} model turns, "
            f"{request.route.max_output_tokens} total output tokens, "
            f"{request.route.wall_time_s} seconds."
        )
    if request.mode == TranscriptionMode.AUTONOMOUS:
        return (
            f"Transcribe {request.job.task.value} from the {request.job.duration_s}-second recording at {CLIP_PATH}. "
            "Use clip-relative seconds and concert pitch. "
            f"{task_format}"
            "The network-blocked sandbox has Python, NumPy, SciPy and SoundFile. "
            "Python variables and files persist within this trial. "
            f"Write JSON to {PREDICTION_PATH} and call submit when finished. "
            "Each turn allows one tool call. Reserve the last call for submit. "
            "Writing the file alone does not submit it. The first valid submission ends the trial. "
            f"Schema: {json.dumps(schema.model_json_schema())}. "
            f"{example}"
            f"Limits: {request.route.max_turns} model turns, "
            f"{request.route.max_tool_calls} tool calls, "
            f"{request.route.max_output_tokens} total output tokens, "
            f"{request.route.wall_time_s} seconds, 2 CPU cores, 2048 MiB memory."
        )
    base = (
        f"Transcribe the {request.job.duration_s}-second clip. "
        "Use clip-relative seconds and concert pitch. Chords must cover the entire clip; use N for silence. "
        "Return a transcription prediction, not a playable guitar arrangement. "
    )
    if request.mode == TranscriptionMode.DIRECT:
        return (
            base
            + f"Use the JSON format specified in the prompt. If unspecified, use this schema: {json.dumps(schema.model_json_schema())}. "
            + example
            + "Return JSON without Markdown, commentary or tools."
        )
    base += f"Submission schema: {json.dumps(schema.model_json_schema())}. {example}"
    base += (
        f"Use run_python in the isolated Python/NumPy/SciPy sandbox. Source: {CLIP_PATH}. "
        f"Write prediction JSON to {PREDICTION_PATH}, then submit. Return one tool call per turn. "
        "After the first accepted prediction, make one revision pass and submit again. "
        "Format repairs do not count as musical revisions. Never print raw samples or encoded audio. "
    )
    if request.mode == TranscriptionMode.PYTHON_LISTEN:
        base += (
            f"Use Python to render the first predicted chords to {CANDIDATE_PATH} as a mono or stereo PCM16 WAV aligned with the full clip. "
            "After the first accepted prediction, use listen on the candidate before the revised submission. "
            "listen accepts source original or candidate and start/end in clip-relative seconds, at most 25 seconds. "
        )
    return base


def _turn_instructions(
    request: TrialRequest, turn: int, output_tokens: int, seconds: float
) -> str:
    text = instructions(request)
    if request.mode not in (
        TranscriptionMode.AUTONOMOUS,
        TranscriptionMode.DIRECT_MULTITURN,
    ):
        return text
    turns = request.route.max_turns - turn + 1
    if request.mode == TranscriptionMode.AUTONOMOUS:
        turns = min(turns, request.route.max_tool_calls - turn + 1)
    text += (
        "\nRemaining when preparing this request, including the current turn: "
        f"turns={turns}, output tokens={output_tokens}, seconds={seconds:.2f}."
    )
    if request.mode == TranscriptionMode.AUTONOMOUS:
        if turns == 2:
            text += " Write prediction.json now if needed so you can submit next turn."
        elif turns == 1:
            text += " Last call. Use submit now."
    elif turns == 1:
        text += " Last turn. Return the prediction with final=true."
    return text


def _prediction(request: TrialRequest, raw: str | bytes) -> CompletedResult:
    prediction = (
        parse_direct_prediction
        if request.mode == TranscriptionMode.DIRECT
        else parse_prediction
    )(request.job, raw)
    result = CompletedResult(
        v=1, id=request.job.id, status=ResultStatus.COMPLETE, prediction=prediction
    )
    if redact(result.model_dump_json(), truncate=False) != result.model_dump_json():
        raise ValueError("prediction contains sensitive data")
    return result


def route_changed(request: TrialRequest, response: TranscriptionTurn) -> bool:
    metadata = response.model_response
    return metadata is not None and (
        (metadata.model is not None and metadata.model != request.route.model)
        or (
            metadata.provider is not None
            and metadata.provider.casefold() != request.route.provider.casefold()
        )
    )


def _direct_result(
    request: TrialRequest, response: TranscriptionTurn, trace: AttemptTrace
) -> TranscriptionResult:
    if route_changed(request, response):
        return _failure(
            request.job,
            ErrorCode.MODEL_ERROR,
            "provider returned a different model or provider",
        )
    used = response.usage.output_tokens
    if (
        response.error
        or used is None
        or not 0 < used <= request.route.max_output_tokens
    ):
        return _failure(
            request.job,
            ErrorCode.MODEL_ERROR,
            response.error or "invalid model token usage",
        )
    try:
        result = _prediction(request, response.text or "")
    except ValueError:
        trace.record(
            TraceEventKind.VALIDATION_ERROR, text="invalid direct prediction JSON"
        )
        return _failure(
            request.job, ErrorCode.INVALID_PREDICTION, "invalid direct prediction JSON"
        )
    trace.record(TraceEventKind.SUBMISSION, text=result.prediction.model_dump_json())
    return result


def recover_response(request: TrialRequest, path: Path) -> bool:
    _, events, result = read_attempt(path)
    if result is not None or request.mode != TranscriptionMode.DIRECT:
        return False
    directory = path / "requests"
    archives = sorted(directory.iterdir()) if directory.exists() else []
    if len(archives) != 1:
        return False
    archive = RequestArchive(archives[0])
    archive.validate(request, path)
    body = provider_request(
        request,
        instructions(request),
        request.prompt + "\n[]",
        audio=request.audio,
        max_output_tokens=request.route.max_output_tokens,
    )
    if (
        hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()
        != archive.intent.body_sha256
    ):
        raise ValueError("saved dispatch payload differs from frozen direct trial")
    response = archive.load_turn()
    if response is None:
        return False
    call_id = archive.intent.call_id
    requested = any(
        e.kind == TraceEventKind.MODEL_REQUEST and e.call_id == call_id for e in events
    )
    responded = any(
        e.kind == TraceEventKind.MODEL_RESPONSE and e.call_id == call_id for e in events
    )
    with AttemptTrace.resume(path) as trace:
        if not requested:
            trace.record(
                TraceEventKind.MODEL_REQUEST,
                call_id=call_id,
                text="recovered durable dispatch intent",
            )
        if not responded:
            trace.record(
                TraceEventKind.MODEL_RESPONSE,
                call_id=call_id,
                usage=response.usage,
                model_response=response.model_response,
                text=response.error,
            )
        result = _direct_result(request, response, trace)
        marker = path / "recovered.json"
        if not marker.exists():
            save_private(marker, archive.intent.model_dump_json(indent=2))
        trace.finish(result)
    return True


def _listen(request: TrialRequest, sandbox: Sandbox, action: Listen) -> bytes:
    if not 0 < action.end - action.start <= 25 or action.end > request.job.duration_s:
        raise ValueError(
            "listen interval must lie within the clip and be at most 25 seconds"
        )
    if action.source == ListeningSource.ORIGINAL:
        if request.sandbox_audio is None:
            raise ValueError("no original audio")
        return listening_excerpt(
            request.sandbox_audio, request.job.duration_s, action.start, action.end
        )
    program = Path(__file__).with_name("transcription_audio.py")
    status = sandbox.run(
        "python",
        "-c",
        program.read_text(),
        CANDIDATE_PATH,
        EXCERPT_PATH,
        str(request.job.duration_s),
        str(action.start),
        str(action.end),
    )
    if status != 0:
        raise ValueError("candidate listening export failed")
    raw = sandbox.read(EXCERPT_PATH, max_bytes=MAX_READ_BYTES)
    with wave.open(io.BytesIO(raw), "rb") as excerpt:
        rate = excerpt.getframerate()
        if (
            excerpt.getnchannels() != 1
            or excerpt.getsampwidth() != 2
            or rate > 16000
            or abs(excerpt.getnframes() - (action.end - action.start) * rate) > 1
        ):
            raise ValueError("invalid candidate listening excerpt")
        if len(excerpt.readframes(excerpt.getnframes())) != excerpt.getnframes() * 2:
            raise ValueError("truncated candidate listening excerpt")
    return raw


class TranscriptionExecutor:
    execution = ExecutionKind.PROVIDER

    def __init__(
        self,
        *,
        transport: Callable[[dict, float], TranscriptionTurn] | None = None,
        create_sandbox: Callable[[], Sandbox] | None = None,
    ) -> None:
        self.transport = transport
        self.create_sandbox = create_sandbox

    def run(self, request: TrialRequest, trace: AttemptTrace) -> TranscriptionResult:
        if request.mode not in (
            TranscriptionMode.AUTONOMOUS,
            TranscriptionMode.DIRECT_MULTITURN,
        ):
            return self._run(request, trace)
        started = time.monotonic()
        result = None
        try:
            result = self._run(
                request, trace, deadline=started + request.route.wall_time_s
            )
            return result
        finally:
            save_resources(
                trace.path,
                request,
                time.monotonic() - started,
                interrupted=result is None,
            )

    def _run(
        self,
        request: TrialRequest,
        trace: AttemptTrace,
        *,
        deadline: float | None = None,
    ) -> TranscriptionResult:
        autonomous = request.mode == TranscriptionMode.AUTONOMOUS
        if autonomous and request.job.task not in (
            TranscriptionTask.CHORDS,
            TranscriptionTask.NOTES,
        ):
            raise ValueError("autonomous mode supports chords and notes")
        provider_request(
            request,
            instructions(request),
            "" if autonomous else request.prompt,
            audio=request.audio,
            max_output_tokens=request.route.max_output_tokens,
        )
        if request.mode in (
            TranscriptionMode.DIRECT,
            TranscriptionMode.DIRECT_MULTITURN,
        ):
            if (
                request.mode == TranscriptionMode.DIRECT_MULTITURN
                and request.audio is None
            ):
                raise ValueError("multi-turn direct control requires native audio")
            return self._loop(request, trace, None, deadline=deadline)
        if (
            autonomous
            and request.audio is not None
            and request.audio != request.sandbox_audio
        ):
            raise ValueError("native and sandbox audio must match")
        if request.sandbox_audio is None:
            raise ValueError("agent condition requires audio")
        program_path = trace.path / "program"
        program = start_program(program_path, request) if autonomous else None
        started = time.monotonic() if autonomous else None
        result = None
        try:
            with (
                sandbox_allowance(request, trace.path) as allowance,
                open_clip(
                    self.create_sandbox
                    or self._sandbox_factory(request, allowance.tags),
                    request.sandbox_audio,
                    trace=trace,
                ) as sandbox,
            ):
                allowance.created(sandbox.sandbox_id)
                result = self._loop(
                    request, trace, sandbox, program=program, deadline=deadline
                )
        except SpendingBlocked:
            raise
        except TimeoutError:
            result = _failure(request.job, ErrorCode.TIMEOUT, "sandbox timed out")
        except Exception:
            result = _failure(
                request.job, ErrorCode.EXECUTION_ERROR, "sandbox execution failed"
            )
        finally:
            if program is not None and started is not None:
                program.elapsed_s = time.monotonic() - started
                program.result = result
                save_program(program_path, program)
        assert result is not None
        return result

    @staticmethod
    def _sandbox_factory(
        request: TrialRequest, tags: dict[str, str]
    ) -> Callable[[], Sandbox]:
        options = (
            {"persistent_python": True, "include_soundfile": True}
            if request.mode == TranscriptionMode.AUTONOMOUS
            else {}
        )
        return partial(
            ModalSandbox.create,
            tags=tags,
            lifetime_seconds=max(1, int(request.route.wall_time_s)),
            command_timeout_seconds=min(60, max(1, int(request.route.wall_time_s))),
            **options,
        )

    def _loop(
        self,
        request: TrialRequest,
        trace: AttemptTrace,
        sandbox: Sandbox | None,
        *,
        program: TranscriptionProgram | None = None,
        deadline: float | None = None,
    ) -> TranscriptionResult:
        remaining = request.route.max_output_tokens
        deadline = (
            deadline
            if deadline is not None
            else time.monotonic() + request.route.wall_time_s
        )
        history: list[TranscriptionObservation] = []
        drafts: list[DirectObservation] = []
        no_code = request.mode == TranscriptionMode.DIRECT_MULTITURN
        audio = request.audio
        first: CompletedResult | None = None
        listened_after_first = False
        tool_calls = 0
        direct = request.mode == TranscriptionMode.DIRECT
        for turn in range(1, (1 if direct else request.route.max_turns) + 1):
            seconds = deadline - time.monotonic()
            if (
                remaining < 16
                or seconds <= 0
                or (not direct and tool_calls >= request.route.max_tool_calls)
            ):
                break
            body = provider_request(
                request,
                _turn_instructions(request, turn, remaining, seconds),
                ("" if program is not None or no_code else request.prompt)
                + "\n"
                + json.dumps(
                    [
                        item.model_dump(mode="json")
                        for item in (drafts if no_code else history)
                    ]
                ),
                audio=audio,
                max_output_tokens=remaining,
            )
            if (program is not None or no_code) and time.monotonic() >= deadline:
                break
            call_id = f"model-{turn}"
            archive = RequestArchive.create(trace.path, request, call_id, body)
            trace.record(
                TraceEventKind.MODEL_REQUEST,
                call_id=call_id,
                text=f"mode={request.mode.value}; max_output_tokens={remaining}; audio_attached={audio is not None}",
            )
            timeout_s = deadline - time.monotonic()
            if (program is not None or no_code) and timeout_s <= 0:
                response = TranscriptionTurn(
                    usage=ModelUsage(
                        input_tokens=0, output_tokens=0, reasoning_tokens=0, cost_usd=0
                    ),
                    error="deadline elapsed before transport",
                )
                archive.save_turn(response)
                trace.record(
                    TraceEventKind.MODEL_RESPONSE,
                    call_id=call_id,
                    usage=response.usage,
                    text=response.error,
                    exit_code=1,
                )
                return _failure(
                    request.job, ErrorCode.TIMEOUT, "deadline elapsed before transport"
                )
            try:
                archive.authorize_send(request)
            except SpendingBlocked:
                archive.save_turn(
                    TranscriptionTurn(
                        usage=ModelUsage(
                            input_tokens=0,
                            output_tokens=0,
                            reasoning_tokens=0,
                            cost_usd=0,
                        ),
                        error="spending check blocked transport",
                    )
                )
                raise
            try:
                response = (
                    self.transport(body, timeout_s)
                    if self.transport is not None
                    else send_request(body, timeout_s, archive=archive)
                )
                archive.save_turn(response)
            except Exception as exc:
                trace.record(
                    TraceEventKind.MODEL_RESPONSE,
                    call_id=call_id,
                    text=f"model call failed ({type(exc).__name__})",
                    exit_code=1,
                )
                return _failure(request.job, ErrorCode.MODEL_ERROR, "model call failed")
            if program is not None:
                program.model_usage += (response.usage,)
                save_program(trace.path / "program", program)
            trace.record(
                TraceEventKind.MODEL_RESPONSE,
                call_id=call_id,
                usage=response.usage,
                model_response=response.model_response,
                text=response.error,
            )
            if direct:
                if time.monotonic() >= deadline:
                    break
                return _direct_result(request, response, trace)
            if route_changed(request, response):
                return _failure(
                    request.job,
                    ErrorCode.MODEL_ERROR,
                    "provider returned a different model or provider",
                )
            used = response.usage.output_tokens
            if used is None or not 0 < used <= remaining or response.error:
                trace.record(
                    TraceEventKind.VALIDATION_ERROR,
                    text=response.error or "invalid model token usage",
                )
                return _failure(
                    request.job,
                    ErrorCode.MODEL_ERROR,
                    response.error or "invalid model token usage",
                )
            remaining -= used
            if not direct and response.usage.cost_usd is None:
                return _failure(
                    request.job,
                    ErrorCode.MODEL_ERROR,
                    "missing billing; reconcile before another request",
                )
            if time.monotonic() >= deadline:
                break
            audio = request.audio if program is not None or no_code else None
            if no_code:
                try:
                    revision = parse_direct_revision(response.text or "")
                    result = _prediction(request, revision.prediction.model_dump_json())
                except ValueError:
                    feedback = "invalid prediction JSON; repair format"
                    trace.record(TraceEventKind.VALIDATION_ERROR, text=feedback)
                else:
                    trace.record(
                        TraceEventKind.SUBMISSION,
                        text=result.prediction.model_dump_json(),
                    )
                    write_private_file(
                        trace.path / f"direct-turn-{turn:04}.json",
                        result.prediction.model_dump_json(),
                    )
                    if revision.final:
                        return result
                    feedback = (
                        "draft accepted; revise or finish within the remaining budget"
                    )
                drafts.append(
                    DirectObservation(
                        response=redact(response.text or ""), feedback=feedback
                    )
                )
                continue
            action = response.action
            if action is None or (
                isinstance(action, Listen)
                and request.mode != TranscriptionMode.PYTHON_LISTEN
            ):
                return _failure(
                    request.job,
                    ErrorCode.MODEL_ERROR,
                    "tool unavailable in this condition",
                )
            if tool_calls >= request.route.max_tool_calls:
                break
            assert sandbox is not None
            tool_calls += 1
            tool_id = f"tool-{turn}"
            trace_action = (
                action.model_copy(update={"code": redact(action.code)})
                if isinstance(action, RunPython)
                else action
            )
            trace.record(
                TraceEventKind.TOOL_CALL,
                call_id=tool_id,
                text=trace_action.model_dump_json(),
            )
            result = None
            output = ""
            exit_code = 0
            timed_out = False
            try:
                if isinstance(action, RunPython):
                    if program is not None:
                        save_cell(trace.path / "program", program, action.code)
                        output, exit_code = run_cell(sandbox, action.code)
                    else:
                        output, exit_code = _run_python(sandbox, action.code)
                elif isinstance(action, Listen):
                    audio = _listen(request, sandbox, action)
                    listened_after_first |= (
                        first is not None and action.source == ListeningSource.CANDIDATE
                    )
                    output = f"listening source={action.source.value} start={action.start} end={action.end}"
                elif isinstance(action, Submit):
                    try:
                        result = _prediction(
                            request,
                            sandbox.read(PREDICTION_PATH, max_bytes=MAX_READ_BYTES),
                        )
                    except (ValueError, OSError) as exc:
                        if program is not None and isinstance(exc, TimeoutError):
                            raise
                        trace.record(
                            TraceEventKind.VALIDATION_ERROR,
                            text="invalid submission JSON; repair format",
                        )
                        output, exit_code = "invalid submission JSON; repair format", 1
                    else:
                        if (
                            first is not None
                            and request.mode == TranscriptionMode.PYTHON_LISTEN
                            and not listened_after_first
                        ):
                            result = None
                            output, exit_code = (
                                "listen to the first candidate before revising",
                                1,
                            )
                        else:
                            trace.record(
                                TraceEventKind.SUBMISSION,
                                text=result.prediction.model_dump_json(),
                            )
                            name = (
                                "first-prediction.json"
                                if first is None
                                else "revised-prediction.json"
                            )
                            write_private_file(
                                trace.path / name, result.prediction.model_dump_json()
                            )
                            output = (
                                "prediction accepted"
                                if program is not None
                                else "prediction accepted; revise once and submit again"
                                if first is None
                                else "revised prediction accepted"
                            )
            except TimeoutError:
                result = None
                output, exit_code = "tool failed (TimeoutError)", 1
                timed_out = program is not None
            except Exception as exc:
                result = None
                output, exit_code = f"tool failed ({type(exc).__name__})", 1
            trace.record(
                TraceEventKind.TOOL_RESULT,
                call_id=tool_id,
                text=output,
                exit_code=exit_code,
            )
            history.append(
                TranscriptionObservation(
                    action=action, output=output, exit_code=exit_code
                )
            )
            if program is not None:
                program.observations = tuple(history)
                save_program(trace.path / "program", program)
                if timed_out or time.monotonic() >= deadline:
                    break
            if result is not None:
                if program is not None or first is not None:
                    return result
                first = result
        return _failure(
            request.job,
            ErrorCode.TIMEOUT,
            "trial time, turn, tool or token budget exhausted",
        )
