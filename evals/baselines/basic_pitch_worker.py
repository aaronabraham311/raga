import argparse
import contextlib
import hashlib
import importlib.metadata
import json
import os
import platform
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from uuid import uuid4


@dataclass(frozen=True)
class NativeNote:
    start: float
    end: float
    midi: float
    amplitude: float
    pitch_bends: list[int] | None


@dataclass(frozen=True)
class OutputFile:
    path: str
    sha256: str


@dataclass(frozen=True)
class Runtime:
    serialization: str
    device: str
    engine_version: str
    package_version: str
    platform: str
    machine: str


@dataclass(frozen=True)
class Output:
    notes: list[NativeNote]
    native_output: OutputFile
    runtime: Runtime
    initialization_s: float
    preprocessing_s: float | None
    inference_s: float
    decoding_s: float
    inference_includes_preprocessing: bool


def save_activations(root: Path, activations) -> OutputFile:
    import numpy as np

    path = root / f"{uuid4().hex}.npz"
    with path.open("xb") as stream:
        os.chmod(path, 0o600)
        np.savez_compressed(stream, **activations)
    return OutputFile(str(path), hashlib.sha256(path.read_bytes()).hexdigest())


class Riley:
    def __init__(self, checkpoint: str):
        from subprocess import check_output

        import numpy as np
        import torch
        from piano_transcription_inference import PianoTranscription

        if not Path(checkpoint).is_file():
            raise FileNotFoundError(checkpoint)
        torch.set_num_threads(3)
        with torch.serialization.safe_globals(
            [
                np.core.multiarray._reconstruct,
                np.ndarray,
                np.dtype,
                np.dtypes.Float32DType,
                np.dtypes.Float64DType,
                np.dtypes.Int64DType,
                np.dtypes.UInt32DType,
            ]
        ):
            self.model = PianoTranscription(
                "Regress_onset_offset_frame_velocity_CRNN",
                checkpoint_path=checkpoint,
                device="cpu",
            )
        self.runtime = Runtime(
            serialization="pytorch",
            device="cpu",
            engine_version=torch.__version__,
            package_version=check_output(
                ["git", "rev-parse", "HEAD"], text=True
            ).strip(),
            platform=platform.platform(),
            machine=platform.machine(),
        )

    def predict(
        self, audio: str, args: argparse.Namespace, initialization_s: float
    ) -> Output:
        import librosa
        import torch
        from piano_transcription_inference.config import sample_rate, velocity_scale

        started = time.monotonic()
        samples, _ = librosa.load(audio, sr=sample_rate, mono=True)
        prepared = time.monotonic()
        with torch.inference_mode():
            result = self.model.transcribe(samples, None)
        inferred = time.monotonic()
        notes = [
            NativeNote(
                start=float(event["onset_time"]),
                end=float(event["offset_time"]),
                midi=float(event["midi_note"]),
                amplitude=event["velocity"] / velocity_scale,
                pitch_bends=None,
            )
            for event in result["est_note_events"]
        ]
        decoded = time.monotonic()
        return Output(
            notes=notes,
            native_output=save_activations(args.output_root, result["output_dict"]),
            runtime=self.runtime,
            initialization_s=initialization_s,
            preprocessing_s=prepared - started,
            inference_s=inferred - prepared,
            decoding_s=decoded - inferred,
            inference_includes_preprocessing=False,
        )


class BasicPitch:
    def __init__(self, checkpoint: str):
        from basic_pitch.inference import Model

        self.model = Model(checkpoint)
        if (
            self.model.model_type != Model.MODEL_TYPES.ONNX
            or self.model.model.get_providers() != ["CPUExecutionProvider"]
        ):
            raise ValueError("Basic Pitch requires the pinned ONNX CPU runtime")
        self.runtime = Runtime(
            serialization="onnx",
            device="cpu",
            engine_version=importlib.metadata.version("onnxruntime"),
            package_version=importlib.metadata.version("basic-pitch"),
            platform=platform.platform(),
            machine=platform.machine(),
        )

    def predict(
        self, audio: str, args: argparse.Namespace, initialization_s: float
    ) -> Output:
        import numpy as np
        from basic_pitch.constants import AUDIO_SAMPLE_RATE, FFT_HOP
        from basic_pitch.inference import run_inference
        from basic_pitch.note_creation import model_output_to_notes

        started = time.monotonic()
        activations = run_inference(audio, self.model)
        inferred = time.monotonic()
        _, events = model_output_to_notes(
            activations,
            onset_thresh=args.onset_threshold,
            frame_thresh=args.frame_threshold,
            min_note_len=int(
                np.round(
                    args.minimum_note_length_ms / 1000 * AUDIO_SAMPLE_RATE / FFT_HOP
                )
            ),
            min_freq=None,
            max_freq=None,
            include_pitch_bends=True,
            multiple_pitch_bends=False,
            melodia_trick=args.melodia_trick,
            midi_tempo=120,
        )
        decoded = time.monotonic()
        return Output(
            notes=[
                NativeNote(
                    start=float(start),
                    end=float(end),
                    midi=float(midi),
                    amplitude=float(amplitude),
                    pitch_bends=[int(bend) for bend in bends]
                    if bends is not None
                    else None,
                )
                for start, end, midi, amplitude, bends in events
            ],
            native_output=save_activations(args.output_root, activations),
            runtime=self.runtime,
            initialization_s=initialization_s,
            preprocessing_s=None,
            inference_s=inferred - started,
            decoding_s=decoded - inferred,
            inference_includes_preprocessing=True,
        )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--checkpoint", required=True)
    parser.add_argument("--output-root", type=Path, required=True)
    parser.add_argument("--riley", action="store_true")
    parser.add_argument("--onset-threshold", type=float)
    parser.add_argument("--frame-threshold", type=float)
    parser.add_argument("--minimum-note-length-ms", type=float)
    parser.add_argument("--melodia-trick", choices=("true", "false"))
    args = parser.parse_args()
    if not args.riley and None in (
        args.onset_threshold,
        args.frame_threshold,
        args.minimum_note_length_ms,
        args.melodia_trick,
    ):
        parser.error("Basic Pitch requires decoder settings")
    args.melodia_trick = args.melodia_trick == "true"
    args.output_root = args.output_root.resolve()
    args.output_root.mkdir(parents=True, exist_ok=True, mode=0o700)
    sys.path.insert(0, str(Path.cwd()))
    model = None
    for line in sys.stdin:
        try:
            request = json.loads(line)
            if not isinstance(request, dict) or set(request) != {"audio"}:
                raise ValueError("worker expects only an audio path")
            with contextlib.redirect_stdout(sys.stderr):
                initialized = time.monotonic()
                initialization_s = 0.0
                if model is None:
                    model = (
                        Riley(args.checkpoint)
                        if args.riley
                        else BasicPitch(args.checkpoint)
                    )
                    initialization_s = time.monotonic() - initialized
                output = model.predict(request["audio"], args, initialization_s)
            result = asdict(output)
        except Exception as exc:
            result = {"error": str(exc) or type(exc).__name__}
        print(json.dumps(result, allow_nan=False), flush=True)


if __name__ == "__main__":
    main()
