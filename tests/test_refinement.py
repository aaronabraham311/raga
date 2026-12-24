import io
import json
import wave
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from spending_helpers import SyntheticAuthority, policy_for
from test_transcription import FixtureSandbox, RecordingTransport, _reply, _route

from evals.experiment_plan import sha256
from evals.refinement import runtime
from evals.refinement.enums import Arm, Decision
from evals.refinement.parsers import load_clips, parse_plan, parse_review
from evals.refinement.runner import run_live, run_offline
from evals.refinement.schemas import ChordChanges, NoteChanges, Plan
from evals.spending.guard import SpendingBlocked
from runner.sandbox import CLIP_PATH

CHECK = Plan(
    start=0.25,
    end=0.75,
    alternatives="A or B",
    test="compare energy",
    code="print('test')",
)


def prediction(label):
    return dict(v=1, task="chords", events=[dict(start=0, end=1, chord=label)])


@pytest.fixture
def inputs(pilot, tmp_path):
    plan, _, dataset = pilot
    case = json.loads((dataset / "manifest.json").read_bytes())["cases"][0]
    wav = dataset / case["source_path"]
    draft = tmp_path / "first-prediction.json"
    draft.write_text(json.dumps(prediction("B")))
    pair = dict(
        id=case["id"],
        task="chords",
        draft=str(draft),
        audio=str(wav),
        draft_sha256=sha256(draft.read_bytes()),
        wav_sha256=case["source_sha256"],
        review_order=["C", "B"],
    )
    pairs = tmp_path / "pairs.json"
    pairs.write_text(json.dumps([pair]))
    program = tmp_path / "program"
    program.mkdir()
    data = dict(
        v=1,
        trial_id="a" * 64,
        job=dict(v=1, id=case["id"], task="chords", duration_s=1),
        route=_route().model_dump(mode="json"),
        dependencies=[dict(path="clip.wav", sha256=case["source_sha256"])],
        observations=[
            dict(
                action=dict(name="run_python", code="hidden"),
                output="peak at 220 Hz /tmp/private.wav",
                exit_code=0,
            )
        ],
        result=dict(v=1, id=case["id"], status="complete", prediction=prediction("B")),
    )
    (program / "program.json").write_text(json.dumps(data))
    return pairs, [dataset], tmp_path / "out"


def live_options(pilot):
    route = _route()
    return dict(
        route=route.model_copy(
            update=dict(
                max_output_tokens=4000,
                capabilities=route.capabilities.model_copy(
                    update=dict(max_output_tokens=4000)
                ),
            )
        ),
        policy=policy_for([pilot[0]], total="1", per_experiment="1", sandbox="1"),
        authority=SyntheticAuthority(),
    )


class MeasurementSandbox(FixtureSandbox):
    def run_cell(self, code, output, limit):
        assert code == CHECK.code
        self.files[output] = b"novel acoustic evidence"
        return 0


@pytest.mark.parametrize("failed", [False, True])
def test_guarded_pair(inputs, pilot, monkeypatch, failed):
    sandbox = MeasurementSandbox()
    if failed:
        monkeypatch.setattr(sandbox, "run_cell", MagicMock(side_effect=TimeoutError))
    factory = MagicMock(return_value=sandbox)
    monkeypatch.setattr(runtime.ModalSandbox, "create", factory)
    transport = RecordingTransport(
        [
            _reply(text=s)
            for s in [CHECK.model_dump_json(), json.dumps(prediction("A")), "bad"]
        ]
    )
    monkeypatch.setattr(
        runtime, "send_request", lambda body, timeout, archive: transport(body, timeout)
    )
    monkeypatch.chdir(inputs[2].parent)
    (report,) = run_live(inputs[0], inputs[1], Path("out"), **live_options(pilot))
    assert sandbox.terminated and factory.call_count == 1
    with wave.open(io.BytesIO(sandbox.files[CLIP_PATH])) as f:
        assert f.getnframes() == 8
    assert len(transport.bodies) == 3
    assert [b["max_output_tokens"] for b in transport.bodies] == [2000, 4000, 4000]
    _, c, b = transport.bodies
    assert c["instructions"] == b["instructions"]
    assert c["input"][0]["content"][0] == b["input"][0]["content"][0]
    left, right = [
        json.loads(body["input"][0]["content"][1]["text"]) for body in (b, c)
    ]
    assert left.pop("measurement") is None
    assert right.pop("measurement") == (None if failed else "novel acoustic evidence")
    assert left == right
    assert "220 Hz" in str(left)
    for secret in [report.id, "private.wav", "A:maj", "hidden", "private-label"]:
        assert secret not in str(transport.bodies)
    assert bool(report.measurement_error) == failed
    assert report.reviews[Arm.REVIEW].decision == Decision.INVALID
    assert report.reviews[Arm.REVIEW].metrics == report.draft
    assert report.refocus_minus_review["major_minor_accuracy"] == 1
    assert report.reviews[Arm.REFOCUS].changes == ChordChanges(
        corrected_triad_s=1.0, introduced_triad_s=0.0
    )
    assert report.reviews[Arm.REFOCUS].standalone_usd == pytest.approx(0.004)
    assert report.reviews[Arm.REVIEW].standalone_usd == pytest.approx(0.002)
    assert report.reviews[Arm.REFOCUS].decision == Decision.REPLACE
    entries = json.loads((inputs[2] / "spending-state.json").read_bytes())[
        "reservations"
    ]
    assert len(entries) == 4 and all(x["status"] == "settled" for x in entries)


def test_no_authority_no_dispatch(inputs, pilot, monkeypatch):
    opts = live_options(pilot)
    opts["authority"] = SyntheticAuthority(bounded=False)
    transport = MagicMock()
    monkeypatch.setattr(runtime, "send_request", transport)
    with pytest.raises(SpendingBlocked):
        run_live(*inputs, **opts)
    transport.assert_not_called()


def test_offline_preserves_draft_and_archive(inputs):
    (report,) = run_offline(*inputs)
    assert all(
        r.decision == Decision.KEEP and r.metrics == report.draft
        for r in report.reviews.values()
    )
    with pytest.raises(FileExistsError):
        run_offline(*inputs)


@pytest.mark.parametrize(
    "key,value",
    [
        ("wav_sha256", "0" * 64),
        ("draft_sha256", "0" * 64),
        ("review_order", ["C", "C"]),
    ],
)
def test_bad_pair_before_output(inputs, key, value):
    path, _, output = inputs
    (pair,) = json.loads(path.read_bytes())
    pair[key] = value
    path.write_text(json.dumps([pair]))
    with pytest.raises(ValueError):
        run_offline(*inputs)
    assert not output.exists()


def test_holdout(inputs):
    path = inputs[1][0] / "manifest.json"
    doc = json.loads(path.read_bytes())
    doc["cases"][0]["split"] = "held_out"
    path.write_text(json.dumps(doc))
    with pytest.raises(ValueError, match="development"):
        run_offline(*inputs)


@pytest.mark.parametrize("start,end", [(0, 2.01), (0.5, 0.5), (2, 3.1)])
def test_bad_window(start, end):
    with pytest.raises(ValueError):
        parse_plan(
            CHECK.model_copy(update=dict(start=start, end=end)).model_dump_json(), 3.0
        )


def test_invalid_coverage(inputs):
    (clip,) = load_clips(*inputs[:2])
    data = prediction("C")
    data["events"][0]["end"] = 0.5
    assert parse_review(clip, CHECK, json.dumps(data)).decision == Decision.INVALID


def test_note_repair_and_outside_guard(inputs, monkeypatch):
    path, datasets, out = inputs
    (pair,) = json.loads(path.read_bytes())
    program_file = path.parent / "program/program.json"
    program = json.loads(program_file.read_bytes())
    manifest_file = datasets[0] / "manifest.json"
    manifest = json.loads(manifest_file.read_bytes())
    case = manifest["cases"][0]
    ref = case["references"][0]
    first = dict(start=0.05, end=0.2, midi=60)
    second = dict(start=0.4, end=0.6, midi=63)
    events = [
        dict(
            **e,
            source_start=e["start"],
            source_end=e["end"],
            track=0,
            source_index=i,
            onset_censored=False,
            offset_censored=False,
        )
        for i, e in enumerate([first, second])
    ]
    raw = json.dumps(dict(v=1, task="notes", crop_start_s=0, events=events)).encode()
    (datasets[0] / ref["path"]).write_bytes(raw)
    ref["sha256"] = sha256(raw)
    case["task"] = pair["task"] = program["job"]["task"] = "notes"
    manifest_file.write_text(json.dumps(manifest))
    draft = dict(v=1, task="notes", events=[first])
    program["result"]["prediction"] = draft
    program_file.write_text(json.dumps(program))
    data = json.dumps(draft).encode()
    (path.parent / "first-prediction.json").write_bytes(data)
    pair["draft_sha256"] = sha256(data)
    pair["review_order"] = ["B", "C"]
    path.write_text(json.dumps([pair]))
    replies = RecordingTransport(
        [
            _reply(text=t)
            for t in [
                CHECK.model_dump_json(),
                json.dumps(dict(draft, events=[second])),
                json.dumps(dict(draft, events=[first, second])),
            ]
        ]
    )
    monkeypatch.setattr(
        runtime.Offline, "respond", lambda self, call, number: replies({}, 1)
    )
    (report,) = run_offline(path, datasets, out)
    b, c = report.reviews[Arm.REVIEW], report.reviews[Arm.REFOCUS]
    assert b.decision == Decision.INVALID and b.failure_as_zero["note_f1"] == 0
    assert b.metrics["note_f1"] == pytest.approx(2 / 3)
    assert c.metrics["note_f1"] == 1 and c.changes == NoteChanges(
        recovered=(1,), lost=()
    )
    assert report.refocus_minus_review["note_f1"] == pytest.approx(1 / 3)


def test_missing_sandbox_receipt_stops_before_review(inputs, pilot, monkeypatch):
    opts = live_options(pilot)
    opts["authority"] = SyntheticAuthority(sandbox_cost=None)
    sandbox = MeasurementSandbox()
    monkeypatch.setattr(runtime.ModalSandbox, "create", MagicMock(return_value=sandbox))
    transport = RecordingTransport([_reply(text=CHECK.model_dump_json())])
    monkeypatch.setattr(
        runtime, "send_request", lambda body, timeout, archive: transport(body, timeout)
    )
    with pytest.raises(SpendingBlocked, match="unresolved"):
        run_live(*inputs, **opts)
    assert sandbox.terminated and len(transport.bodies) == 1
    assert not list(inputs[2].glob("*/scores.json"))


def test_route_drift_before_dispatch(inputs, pilot):
    opts = live_options(pilot)
    opts["route"] = opts["route"].model_copy(update={"provider": "changed"})
    with pytest.raises(ValueError, match="route differs"):
        run_live(*inputs, **opts)
    assert not inputs[2].exists()
