import json
import socket
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from queue import Queue
from threading import Barrier, Event
from time import sleep
from unittest.mock import MagicMock

import pytest
from spending_helpers import SyntheticAuthority, policy_for
from test_transcription import (
    FixtureSandbox,
    RecordingTransport,
    _json_prediction,
    _reply,
    _single,
)
from test_transcription import transcription_plan as transcription_plan

from evals.enums import ExperimentMode, ExperimentStop
from evals.experiment_queue import run_queue
from evals.spending.enums import ExpenseKind, ReservationStatus
from evals.spending.parsers import parse_spending_state
from evals.transcription import TranscriptionExecutor
from runner.enums import TranscriptionMode


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.setattr(
        socket, "socket", MagicMock(side_effect=AssertionError("offline"))
    )


def sandbox():
    box = FixtureSandbox()
    box.files["/tmp/raga/prediction.json"] = _json_prediction().encode()
    return box


def setup_queue(tmp_path, transcription_plan, count, authority, limit="1"):
    template = _single(transcription_plan, mode=TranscriptionMode.AUTONOMOUS)
    plans = [
        template.model_copy(update={"experiment_id": f"billing-{i}"})
        for i in range(count)
    ]
    names = []
    for plan in plans:
        p = tmp_path / f"{plan.experiment_id}.json"
        p.write_text(plan.model_dump_json())
        names.append(p.name)
    config = tmp_path / "plans.json"
    config.write_text(json.dumps({"v": 1, "plans": names}))
    transport = RecordingTransport([_reply(action={"name": "submit"}) for _ in plans])
    return dict(
        config=config,
        root=tmp_path / "run",
        mode=ExperimentMode.RUN,
        executor=TranscriptionExecutor(transport=transport, create_sandbox=sandbox),
        spending_policy=policy_for(plans, total="1", sandbox=limit),
        spending_authority=authority,
        overlap_sandbox_billing=True,
    ), transport


class DelayedAuthority(SyntheticAuthority):
    def __init__(self):
        super().__init__()
        self.calls: Queue[tuple[str, Event]] = Queue()
        self.release = Event()

    def sandbox_receipt(self, reservation_id):
        gate = Event()
        self.calls.put((reservation_id, gate))
        while not self.release.is_set() and not gate.wait(0.02):
            pass
        return super().sandbox_receipt(reservation_id)


def outstanding(root):
    state = parse_spending_state((root / "spending-state.json").read_bytes())
    return {
        r.id
        for r in state.reservations
        if r.kind == ExpenseKind.SANDBOX and r.status == ReservationStatus.DISPATCHED
    }


def test_four_charges_overlap_and_drain_out_of_order(tmp_path, transcription_plan):
    authority = DelayedAuthority()
    args, transport = setup_queue(tmp_path, transcription_plan, 5, authority)
    root = args["root"]
    with ThreadPoolExecutor(max_workers=1) as worker:
        run = worker.submit(run_queue, **args)
        try:
            first = dict(authority.calls.get(timeout=15) for _ in range(4))
            assert outstanding(root) == first.keys()
            assert len(transport.bodies) == 4
            report = json.loads((root / "spending-report.json").read_bytes())
            assert Decimal(report["sandbox"]["reserved_usd"]) == Decimal("0.012")
            key, release = first.popitem()
            release.set()
            last, _ = authority.calls.get(timeout=15)
            assert outstanding(root) == {*first, last}
            assert key != last and not run.done()
        finally:
            authority.release.set()
        assert run.result(timeout=15).stop_reason == ExperimentStop.FINISHED
    assert not outstanding(root)
    assert len(list(root.rglob("sandbox-charge.json"))) == 5
    assert run_queue(**args).stop_reason == ExperimentStop.FINISHED
    assert len(transport.bodies) == 5


def test_missing_charge_survives_restart_without_resending(
    tmp_path, transcription_plan
):
    authority = SyntheticAuthority(sandbox_cost=None)
    args, transport = setup_queue(tmp_path, transcription_plan, 1, authority)
    assert run_queue(**args).stop_reason == ExperimentStop.RECONCILIATION_REQUIRED
    assert len(outstanding(args["root"])) == 1
    authority.sandbox_cost = Decimal("0.002")
    assert run_queue(**args).stop_reason == ExperimentStop.FINISHED
    assert not outstanding(args["root"])
    assert len(transport.bodies) == 1


def test_outstanding_ceiling_blocks_next_sandbox(tmp_path, transcription_plan):
    authority = DelayedAuthority()
    args, transport = setup_queue(tmp_path, transcription_plan, 2, authority, "0.005")
    with ThreadPoolExecutor(max_workers=1) as worker:
        run = worker.submit(run_queue, **args)
        try:
            authority.calls.get(timeout=15)

            for _ in range(500):
                report = json.loads(
                    (args["root"] / "spending-report.json").read_bytes()
                )
                if report["stop"]:
                    break
                sleep(0.01)
            assert report["stop"] == "limit"
        finally:
            authority.release.set()
        assert run.result(timeout=15).stop_reason == ExperimentStop.BUDGET_LIMIT
    assert len(transport.bodies) == 1


def test_unconfirmed_teardown_cannot_be_deferred(tmp_path, transcription_plan):
    args, transport = setup_queue(tmp_path, transcription_plan, 2, SyntheticAuthority())
    box = sandbox()
    box.terminate = MagicMock(side_effect=RuntimeError("not confirmed"))
    args["executor"] = TranscriptionExecutor(
        transport=transport, create_sandbox=lambda: box
    )
    assert run_queue(**args).stop_reason == ExperimentStop.RECONCILIATION_REQUIRED
    assert run_queue(**args).stop_reason == ExperimentStop.RECONCILIATION_REQUIRED
    assert len(outstanding(args["root"])) == len(transport.bodies) == 1


class InterruptedPolling(BaseException):
    pass


class InterruptedAuthority(SyntheticAuthority):
    def __init__(self):
        super().__init__()
        self.barrier = Barrier(4, timeout=15)

    def sandbox_receipt(self, reservation_id):
        self.barrier.wait()
        raise InterruptedPolling


def test_recover_four_dispatched_receipts_before_fifth_trial(
    tmp_path, transcription_plan
):
    args, transport = setup_queue(
        tmp_path, transcription_plan, 5, InterruptedAuthority()
    )
    with pytest.raises(InterruptedPolling):
        run_queue(**args)
    assert len(transport.bodies) == len(outstanding(args["root"])) == 4
    first = {p: p.read_bytes() for p in args["root"].rglob("result.json")}
    assert len(first) == 4
    args["spending_authority"] = SyntheticAuthority(sandbox_cost=None)
    assert run_queue(**args).stop_reason == ExperimentStop.RECONCILIATION_REQUIRED
    assert len(transport.bodies) == 4
    args["spending_authority"] = SyntheticAuthority()
    assert run_queue(**args).stop_reason == ExperimentStop.FINISHED
    assert len(transport.bodies) == 5 and not outstanding(args["root"])
    assert all(path.read_bytes() == raw for path, raw in first.items())


def test_overcharge_on_final_drain_stops_queue(tmp_path, transcription_plan):
    args, transport = setup_queue(
        tmp_path,
        transcription_plan,
        1,
        SyntheticAuthority(sandbox_cost=Decimal("0.004")),
    )
    assert run_queue(**args).stop_reason == ExperimentStop.BUDGET_LIMIT
    assert run_queue(**args).stop_reason == ExperimentStop.BUDGET_LIMIT
    assert len(transport.bodies) == 1
