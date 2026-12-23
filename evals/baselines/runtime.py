import io
import json
import os
import select
import subprocess
import tempfile
import time
import wave
from pathlib import Path
from uuid import uuid4

from evals.baselines import fitted, signal_model, sparse
from evals.baselines.enums import (
    NOTE_KINDS,
    RILEY_KINDS,
    BaselineKind,
    NoteSerialization,
)
from evals.baselines.parsers import (
    parse_archive,
    parse_lab,
    parse_note_events,
    parse_worker_response,
)
from evals.baselines.planning import NOTE_WORKER, riley_checkpoint
from evals.baselines.schemas import (
    BaselineConfig,
    BaselinePrediction,
    BaselineReceipt,
    BaselineSet,
    WorkerResponse,
)
from evals.enums import ExecutionKind
from evals.experiment_plan import sha256
from evals.schemas import TrialRequest, TrialResponse
from evals.scorers.chord_labels import prediction_label
from runner.enums import ErrorCode, ResultStatus, TranscriptionMode, TranscriptionTask
from runner.parsers import parse_prediction
from runner.schemas import (
    ChordEvent,
    ChordPrediction,
    CompletedResult,
    FailedResult,
    ModelResponseMetadata,
    ModelUsage,
    NotesPrediction,
    TranscriptionError,
)
from runner.tracing import write_private_file

WORKER = Path(__file__).with_name("specialist_worker.py")


def validate_assets(config: BaselineConfig) -> None:
    for asset in config.assets:
        if sha256(Path(asset.path).read_bytes()) != asset.sha256:
            raise ValueError(f"baseline asset changed: {asset.path}")
    if config.checkout and config.revision:
        actual = subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=config.checkout, text=True
        ).strip()
        if actual != config.revision:
            raise ValueError("baseline checkout revision changed")
    if config.python and config.requirements:
        installed = subprocess.check_output(
            ["uv", "pip", "freeze", "--python", config.python], text=True
        )
        if installed != Path(config.requirements).read_text():
            raise ValueError("baseline environment differs from pinned dependencies")


class Specialist:
    def __init__(self, config: BaselineConfig, root: Path):
        if not config.python or not config.checkout:
            raise ValueError("specialist requires its own Python and checkout")
        validate_assets(config)
        checkpoint = riley_checkpoint(config) if config.kind in RILEY_KINDS else None
        self.config = config
        self.last_response: bytes | None = None
        root = root.resolve()
        root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.log = (root / f"{config.name}-{uuid4().hex}.log").open("wb")
        environment = os.environ.copy()
        environment.update(
            {
                "OMP_NUM_THREADS": "1",
                "MKL_NUM_THREADS": "1",
                "NUMBA_CACHE_DIR": str(root / "numba"),
                "MPLCONFIGDIR": str(root / "matplotlib"),
                "PYTHONDONTWRITEBYTECODE": "1",
            }
        )
        command = [config.python, "-u", str(WORKER), config.kind.value]
        if checkpoint is not None:
            command = [
                config.python,
                "-u",
                str(NOTE_WORKER),
                "--riley",
                "--checkpoint",
                str(checkpoint),
                "--output-root",
                str(root / "outputs"),
            ]
        elif config.kind == BaselineKind.BASIC_PITCH:
            settings = config.basic_pitch
            if settings is None:
                self.log.close()
                raise ValueError(
                    "Basic Pitch requires explicit checkpoint and settings"
                )
            command = [
                config.python,
                "-u",
                str(NOTE_WORKER),
                "--checkpoint",
                settings.checkpoint,
                "--output-root",
                str(root / "outputs"),
                "--onset-threshold",
                str(settings.onset_threshold),
                "--frame-threshold",
                str(settings.frame_threshold),
                "--minimum-note-length-ms",
                str(settings.minimum_note_length_ms),
                "--melodia-trick",
                str(settings.melodia_trick).lower(),
            ]
        self.process = subprocess.Popen(
            command,
            cwd=config.checkout,
            env=environment,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=self.log,
        )
        self.pending = b""

    def predict(self, path: Path) -> WorkerResponse:
        self.last_response = None
        assert self.process.stdin is not None and self.process.stdout is not None
        self.process.stdin.write(json.dumps({"audio": str(path)}).encode() + b"\n")
        self.process.stdin.flush()
        deadline = time.monotonic() + self.config.timeout_s
        while b"\n" not in self.pending:
            remaining = deadline - time.monotonic()
            if (
                remaining <= 0
                or not select.select([self.process.stdout], [], [], remaining)[0]
            ):
                self.close()
                raise TimeoutError("specialist worker timed out")
            chunk = os.read(self.process.stdout.fileno(), 65536)
            if not chunk:
                raise ValueError(
                    "specialist worker exited without predictions; inspect its local log"
                )
            self.pending += chunk
            if len(self.pending) > 16 * 1024 * 1024:
                self.close()
                raise ValueError("specialist output exceeds limit")
        line, self.pending = self.pending.split(b"\n", 1)
        self.last_response = line
        return parse_worker_response(line)

    def close(self) -> None:
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
        for stream in (self.process.stdin, self.process.stdout):
            if stream:
                stream.close()
        self.log.close()


def normalize_local(raw: dict, duration_s: float) -> ChordPrediction:
    starts = [
        (float(event["start"]), str(event["chord"]))
        for event in raw["events"]
        if float(event["start"]) < duration_s
    ]
    ends = [item[0] for item in starts[1:]] + [duration_s]
    return ChordPrediction(
        v=1,
        task=TranscriptionTask.CHORDS,
        events=tuple(
            ChordEvent(start=start, end=end, chord=label)
            for (start, label), end in zip(starts, ends, strict=True)
        ),
    )


class BaselineExecutor:
    execution = ExecutionKind.LOCAL_BASELINE

    def __init__(self, baselines: BaselineSet, root: Path):
        self.systems = {system.name: system for system in baselines.systems}
        self.root = root
        self.workers: dict[str, Specialist] = {}
        self.archives: dict[str, dict[str, BaselinePrediction]] = {}
        for system in baselines.systems:
            validate_assets(system)
            if system.kind == BaselineKind.ARCHIVE:
                if not system.archive:
                    raise ValueError("archive baseline requires a prediction file")
                archive = parse_archive(Path(system.archive).read_bytes())
                self.archives[system.name] = {
                    item.audio_sha256: item.prediction for item in archive.predictions
                }

    def close(self) -> None:
        for worker in self.workers.values():
            worker.close()
        self.workers.clear()

    def __call__(self, request: TrialRequest) -> TrialResponse:
        if (
            request.route.provider != "local"
            or request.mode != TranscriptionMode.DIRECT
            or request.job.task
            not in (TranscriptionTask.CHORDS, TranscriptionTask.NOTES)
            or request.audio is None
            or request.sandbox_audio is not None
        ):
            raise ValueError(
                "local baseline requires a direct local chord or note request with audio only"
            )
        config = self.systems[request.route.model]
        started = time.monotonic()
        prediction = None
        details = WorkerResponse()
        error = None
        worker = None
        try:
            with wave.open(io.BytesIO(request.audio)) as stream:
                duration = stream.getnframes() / stream.getframerate()
            if duration != request.job.duration_s:
                raise ValueError("audio duration differs from frozen job")
            if config.kind == BaselineKind.ARCHIVE:
                prediction = self.archives[config.name][sha256(request.audio)]
            elif config.kind in (
                BaselineKind.BTC,
                BaselineKind.CHORDFORMER,
                *NOTE_KINDS,
            ):
                expected_task = (
                    TranscriptionTask.NOTES
                    if config.kind in NOTE_KINDS
                    else TranscriptionTask.CHORDS
                )
                if request.job.task != expected_task:
                    raise ValueError("baseline task differs from request")
                worker = self.workers.get(config.name)
                if worker is not None and worker.process.poll() is not None:
                    worker.close()
                    worker = None
                if worker is None:
                    worker = Specialist(config, self.root / "workers")
                    self.workers[config.name] = worker
                with tempfile.TemporaryDirectory(
                    prefix="raga-specialist-"
                ) as temporary:
                    path = Path(temporary) / "audio.wav"
                    path.write_bytes(request.audio)
                    details = worker.predict(path)
                if details.error is not None:
                    raise ValueError(details.error)
                if config.kind in NOTE_KINDS:
                    expected = (
                        NoteSerialization.PYTORCH
                        if config.kind in RILEY_KINDS
                        else NoteSerialization.ONNX
                    )
                    if (
                        details.native_output is None
                        or details.runtime is None
                        or details.runtime.serialization != expected
                    ):
                        raise ValueError(
                            "note worker returned unexpected runtime or missing activations"
                        )
                    output = Path(details.native_output.path).resolve()
                    if (
                        not output.is_relative_to((self.root / "workers").resolve())
                        or sha256(output.read_bytes()) != details.native_output.sha256
                    ):
                        raise ValueError("native baseline output identity differs")
                    prediction = parse_note_events(request.job, details)
                else:
                    assert details.lab is not None
                    frame = 10 / 108 if config.kind == BaselineKind.BTC else 512 / 22050
                    prediction = parse_lab(details.lab, duration, frame)
            else:
                validate_assets(config)
                if config.kind == BaselineKind.SIGNAL:
                    prediction = normalize_local(
                        signal_model.predict(request.audio), duration
                    )
                elif config.kind == BaselineKind.FITTED:
                    if config.weights_dir is None:
                        raise ValueError("Fitted requires frozen weights")
                    prediction = parse_prediction(
                        request.job,
                        json.dumps(
                            fitted.predict(
                                request.audio,
                                Path(config.weights_dir) / "logit-w0-r1.npy",
                            )
                        ),
                    )
                elif config.kind == BaselineKind.SPARSE:
                    if config.weights_dir is None:
                        raise ValueError("Sparse requires frozen weights")
                    prediction = parse_prediction(
                        request.job,
                        json.dumps(
                            sparse.predict(request.audio, Path(config.weights_dir))
                        ),
                    )
                else:
                    raise ValueError("unsupported baseline")
            if prediction is None:
                raise ValueError("baseline did not return predictions")
            prediction = parse_prediction(request.job, prediction.model_dump_json())
            if not isinstance(prediction, (ChordPrediction, NotesPrediction)):
                raise ValueError("baseline did not return chord or note predictions")
            if isinstance(prediction, ChordPrediction) and any(
                prediction_label(event.chord) == "X" for event in prediction.events
            ):
                raise ValueError("baseline returned an invalid chord label")
        except (ValueError, OSError, KeyError, subprocess.SubprocessError) as exc:
            error = str(exc) or type(exc).__name__
            prediction = None
        receipt = BaselineReceipt(
            model=config.name,
            kind=config.kind,
            audio_sha256=sha256(request.audio),
            latency_s=time.monotonic() - started,
            initialization_s=details.initialization_s,
            preprocessing_s=details.preprocessing_s,
            inference_s=details.inference_s,
            decoding_s=details.decoding_s,
            inference_includes_preprocessing=details.inference_includes_preprocessing,
            prediction=prediction,
            raw_lab=details.lab,
            raw_worker_json=details.raw_response
            or (
                worker.last_response.decode(errors="backslashreplace")
                if worker is not None and isinstance(worker.last_response, bytes)
                else None
            ),
            native_notes=details.notes,
            native_output=details.native_output,
            runtime=details.runtime,
            basic_pitch=config.basic_pitch,
            error=error,
        )
        directory = self.root / "receipts" / request.trial_id
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        write_private_file(
            directory / f"{uuid4().hex}.json", receipt.model_dump_json(indent=2)
        )
        return TrialResponse(
            result=CompletedResult(
                v=1,
                id=request.job.id,
                status=ResultStatus.COMPLETE,
                prediction=prediction,
            )
            if prediction is not None
            else FailedResult(
                v=1,
                id=request.job.id,
                status=ResultStatus.FAILED,
                error=TranscriptionError(
                    code=ErrorCode.MODEL_ERROR, message=error or "baseline failed"
                ),
            ),
            usage=ModelUsage(input_tokens=0, output_tokens=0, cost_usd=0.0),
            model_response=ModelResponseMetadata(model=config.name, provider="local"),
        )
