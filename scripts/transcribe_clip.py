import argparse
import io
import os
import wave
from pathlib import Path
from uuid import uuid4

from runner.controller import DEFAULT_LIMITS, run_attempt
from runner.enums import ResultStatus, TranscriptionTask
from runner.modal_sandbox import ModalSandbox
from runner.models import DEFAULT_MODEL, OpenAIModel
from runner.schemas import AgentLimits, TranscriptionJob


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Transcribe an anonymized WAV using the model and Modal sandbox."
    )
    parser.add_argument("clip", type=Path)
    parser.add_argument("--job-id", required=True, help="Opaque, non-sensitive clip ID")
    parser.add_argument(
        "--task", type=TranscriptionTask, choices=list(TranscriptionTask), required=True
    )
    parser.add_argument("--trial-id", default=f"trial-{uuid4().hex}")
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--trace-root", type=Path, default=Path("runs"))
    parser.add_argument("--max-turns", type=int, default=DEFAULT_LIMITS.max_turns)
    parser.add_argument(
        "--max-output-tokens", type=int, default=DEFAULT_LIMITS.max_output_tokens
    )
    args = parser.parse_args()
    if not os.environ.get("OPENAI_API_KEY"):
        parser.error("set OPENAI_API_KEY in the controller environment")
    clip = args.clip.read_bytes()
    with wave.open(io.BytesIO(clip), "rb") as audio:
        duration_s = audio.getnframes() / audio.getframerate()
    job = TranscriptionJob(v=1, id=args.job_id, task=args.task, duration_s=duration_s)
    limits = AgentLimits(
        max_turns=args.max_turns, max_output_tokens=args.max_output_tokens
    )
    result, path = run_attempt(
        job,
        clip,
        OpenAIModel(args.model),
        ModalSandbox.create,
        trace_root=args.trace_root,
        trial_id=args.trial_id,
        limits=limits,
    )
    print(path)
    return 0 if result.status == ResultStatus.COMPLETE else 1


if __name__ == "__main__":
    raise SystemExit(main())
