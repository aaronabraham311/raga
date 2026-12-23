import json
import os
import socket
import sys
import time
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from evals import experiment
from evals.enums import ExperimentMode
from evals.parsers import parse_experiment_plan
from evals.requests import RequestArchive
from evals.transcription import TranscriptionExecutor
from runner.parsers import parse_transcription_turn


def die(*args, **kwargs):
    os._exit(81)


def main():
    plan_path, root, calls, point = sys.argv[1:]
    socket.socket = MagicMock(side_effect=AssertionError("network disabled"))
    plan = parse_experiment_plan(Path(plan_path).read_bytes())
    if point == "before-dispatch":
        TranscriptionExecutor.run = die
    elif point == "after-intent":
        original = RequestArchive.create

        def create(*args, **kwargs):
            original(*args, **kwargs)
            die()

        patch.object(RequestArchive, "create", side_effect=create).start()
    elif point in ("after-response", "after-turn", "torn-journal"):
        method = "save_response" if point == "after-response" else "save_turn"
        original = getattr(RequestArchive, method)

        def save(*args, **kwargs):
            original(*args, **kwargs)
            if point == "torn-journal":
                with (args[0].path.parents[1] / "events.jsonl").open("ab") as file:
                    file.write(b'{"seq":')
                    file.flush()
                    os.fsync(file.fileno())
            die()

        setattr(RequestArchive, method, save)
    elif point == "during-grade":
        patch.object(experiment, "_grade", side_effect=die).start()

    def transport(body, timeout):
        with Path(calls).open("a") as file:
            file.write(json.dumps({"model": body["model"]}) + "\n")
            file.flush()
            os.fsync(file.fileno())
        if point == "after-send":
            die()
        if point == "hold-lock":
            time.sleep(30)
            die()
        raw = json.dumps(
            {
                "id": "synthetic-generation",
                "status": "completed",
                "model": body["model"],
                "usage": {"input_tokens": 1, "output_tokens": 16, "cost": 0.001},
                "output": [
                    {
                        "type": "message",
                        "content": [
                            {
                                "type": "output_text",
                                "text": json.dumps(
                                    {
                                        "v": 1,
                                        "task": "chords",
                                        "events": [
                                            {"start": 0, "end": 1, "chord": "N"}
                                        ],
                                    }
                                ),
                            }
                        ],
                    }
                ],
            }
        ).encode()
        if point == "after-response":
            intent = next(Path(root).glob("attempts/*/*/requests/*/intent.json"))
            archive = RequestArchive(intent.parent)
            archive.save_response(raw)
        return parse_transcription_turn(raw, direct=True)

    experiment.run_experiment(
        Path(root),
        plan,
        mode=ExperimentMode.RUN,
        executor=TranscriptionExecutor(transport=transport),
        budget_usd=1,
        estimated_attempt_cost_usd=0.01,
    )


if __name__ == "__main__":
    main()
