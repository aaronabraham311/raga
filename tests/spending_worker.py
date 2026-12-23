import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from spending_helpers import SyntheticAuthority
from test_transcription import _json_prediction, _reply

from evals.enums import ExperimentMode
from evals.experiment_queue import run_queue
from evals.requests import RequestArchive
from evals.spending.guard import QueueSpendingGuard
from evals.spending.parsers import parse_spending_policy
from evals.transcription import TranscriptionExecutor
from runner.parsers import parse_transcription_turn


def crash_after(method):
    def wrapped(*args, **kwargs):
        result = method(*args, **kwargs)
        os._exit(81)
        return result

    return wrapped


def transport(body, timeout):
    with calls.open("a") as output:
        output.write("synthetic-call\n")
        output.flush()
        os.fsync(output.fileno())
    if point == "after-send":
        os._exit(81)
    return parse_transcription_turn(
        _reply(text=_json_prediction(), cost=0.006), direct=True
    )


config, root, policy_path, calls = map(Path, sys.argv[1:5])
point = sys.argv[5]
if point == "before-intent":
    QueueSpendingGuard.reserve_model = crash_after(QueueSpendingGuard.reserve_model)
elif point == "after-authorize":
    RequestArchive.authorize_send = crash_after(RequestArchive.authorize_send)
elif point == "before-settlement":
    QueueSpendingGuard.settle_model = lambda *args, **kwargs: os._exit(81)
elif point == "after-turn":
    RequestArchive.save_turn = crash_after(RequestArchive.save_turn)
run_queue(
    config,
    root,
    mode=ExperimentMode.RUN,
    executor=TranscriptionExecutor(transport=transport),
    spending_policy=parse_spending_policy(policy_path.read_bytes()),
    spending_authority=SyntheticAuthority(),
)
