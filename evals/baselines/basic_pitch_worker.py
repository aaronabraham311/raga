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
        output_path = args.output_root / f"{uuid4().hex}.npz"
        with output_path.open("xb") as stream:
            os.chmod(output_path, 0o600)
            np.savez_compressed(stream, **activations)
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
            native_output=OutputFile(
                path=str(output_path),
                sha256=hashlib.sha256(output_path.read_bytes()).hexdigest(),
            ),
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
    parser.add_argument("--onset-threshold", type=float, required=True)
    parser.add_argument("--frame-threshold", type=float, required=True)
    parser.add_argument("--minimum-note-length-ms", type=float, required=True)
    parser.add_argument("--melodia-trick", choices=("true", "false"), required=True)
    args = parser.parse_args()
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
                    model = BasicPitch(args.checkpoint)
                    initialization_s = time.monotonic() - initialized
                output = model.predict(request["audio"], args, initialization_s)
            result = asdict(output)
        except Exception as exc:
            result = {"error": str(exc) or type(exc).__name__}
        print(json.dumps(result, allow_nan=False), flush=True)


if __name__ == "__main__":
    main()
