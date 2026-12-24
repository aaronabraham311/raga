import io
import json
import wave
from dataclasses import replace
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from spending_helpers import SyntheticAuthority, policy_for
from test_transcription import FixtureSandbox, RecordingTransport, _reply, _route

from evals.experiment_plan import sha256
from evals.refinement import runtime
from evals.refinement.enums import Arm, Decision, TargetKind
from evals.refinement.oracle import locate, window_at
from evals.refinement.parsers import load_clips, parse_plan, parse_review
from evals.refinement.runner import run_live, run_offline
from evals.refinement.schemas import ChordChanges, NoteChanges, Plan, Window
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
@pytest.mark.parametrize("oracle", [False, True])
def test_guarded_pair(inputs, pilot, monkeypatch, failed, oracle):
    plan = CHECK.model_copy(update={"start": 0.0, "end": 1.0}) if oracle else CHECK
    sandbox = MeasurementSandbox()
    if failed:
        monkeypatch.setattr(sandbox, "run_cell", MagicMock(side_effect=TimeoutError))
    factory = MagicMock(return_value=sandbox)
    monkeypatch.setattr(runtime.ModalSandbox, "create", factory)
    transport = RecordingTransport(
        [
            _reply(text=s)
            for s in [plan.model_dump_json(), json.dumps(prediction("A")), "bad"]
        ]
    )
    monkeypatch.setattr(
        runtime, "send_request", lambda body, timeout, archive: transport(body, timeout)
    )
    monkeypatch.chdir(inputs[2].parent)
    (report,) = run_live(
        inputs[0], inputs[1], Path("out"), oracle=oracle, **live_options(pilot)
    )
    assert sandbox.terminated and factory.call_count == 1
    with wave.open(io.BytesIO(sandbox.files[CLIP_PATH])) as f:
        assert f.getnframes() == (16 if oracle else 8)
    assert len(transport.bodies) == 3
    assert [b["max_output_tokens"] for b in transport.bodies] == [2000, 4000, 4000]
    planner, c, b = transport.bodies
    packet = json.loads(planner["input"][0]["content"][1]["text"])
    (clip,) = load_clips(*inputs[:2])
    if oracle:
        assert packet.pop("required_window") == {"start": 0, "end": 1}
        assert report.oracle_diagnostic is not None
        assert report.oracle_diagnostic.kind == TargetKind.TRIAD_DISAGREEMENT
        assert (inputs[2] / report.id / "oracle-scores.json").exists()
        assert not (inputs[2] / report.id / "scores.json").exists()
        assert "triad_disagreement" not in str(transport.bodies)
    else:
        assert report.oracle_diagnostic is None
        assert "required_window" not in packet
    assert packet == clip.packet.model_dump(mode="json")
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
    (reservation,) = [e for e in entries if e["kind"] == "sandbox"]
    assert factory.call_args.kwargs["tags"] == {
        "experiment_id": reservation["experiment_id"],
        "trial_id": reservation["trial_id"],
        "reservation_id": reservation["id"],
    }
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


@pytest.mark.parametrize("oracle", [False, True])
def test_holdout(inputs, oracle):
    path = inputs[1][0] / "manifest.json"
    doc = json.loads(path.read_bytes())
    doc["cases"][0]["split"] = "held_out"
    path.write_text(json.dumps(doc))
    with pytest.raises(ValueError, match="development"):
        run_offline(*inputs, oracle=oracle)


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


@pytest.fixture
def note_inputs(inputs):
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
    return inputs, draft, first, second


def test_note_oracle_ignores_censored_and_explained_events(note_inputs):
    (path, datasets, _), _, _, _ = note_inputs
    (clip,) = load_clips(path, datasets)
    first, second = clip.reference.events
    censored = tuple(
        e.model_copy(
            update={
                "start": 0.0,
                "source_start": 0.5,
                "source_end": 1 + e.end,
                "onset_censored": True,
            }
        )
        for e in (first, second)
    )
    explained = clip.reference.model_copy(
        update={"crop_start_s": 1.0, "events": censored}
    )
    assert locate(replace(clip, reference=explained)) is None
    extra = explained.model_copy(update={"events": censored[1:]})
    target = locate(replace(clip, reference=extra))
    assert target is not None and target.kind == TargetKind.EXTRA_ONSET


def test_note_oracle_packet(note_inputs):
    (path, datasets, out), draft, _, _ = note_inputs
    (clip,) = load_clips(path, datasets)
    target = locate(clip)
    assert target is not None and target.kind == TargetKind.MISSED_ONSET
    (diagnostic,) = run_offline(path, datasets, out.parent / "oracle", oracle=True)
    assert diagnostic.oracle_diagnostic == target
    request = json.loads(
        (out.parent / "oracle" / clip.job.id / "input-1.json").read_bytes()
    )
    assert request["packet"]["draft"] == draft
    assert request["packet"].pop("required_window") == {"start": 0, "end": 1}
    assert request["packet"] == clip.packet.model_dump(mode="json")


def test_note_repair_and_outside_guard(note_inputs, monkeypatch):
    (path, datasets, out), draft, first, second = note_inputs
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


@pytest.mark.parametrize(
    "time,duration,start,end",
    [(0.02, 10, 0, 2), (3.455, 10, 2, 4), (9.9, 10, 8, 10), (0.1, 0.5, 0, 0.5)],
)
def test_coarse_oracle_window(time, duration, start, end):
    assert window_at(time, duration) == Window(start=start, end=end)


def test_oracle_refuses_changed_passage(inputs, pilot, monkeypatch):
    factory = MagicMock()
    monkeypatch.setattr(runtime.ModalSandbox, "create", factory)
    transport = RecordingTransport([_reply(text=CHECK.model_dump_json())])
    monkeypatch.setattr(
        runtime, "send_request", lambda body, timeout, archive: transport(body, timeout)
    )
    with pytest.raises(ValueError, match="required oracle window"):
        run_live(*inputs, oracle=True, **live_options(pilot))
    factory.assert_not_called()
    assert len(transport.bodies) == 1
    assert not list(inputs[2].glob("*/input-2.json"))


def test_oracle_skips_clean_draft_without_dispatch(inputs, pilot, monkeypatch):
    path, datasets, out = inputs
    manifest = datasets[0] / "manifest.json"
    data = json.loads(manifest.read_bytes())
    ref = data["cases"][0]["references"][0]
    file = datasets[0] / ref["path"]
    file.write_bytes(file.read_bytes().replace(b"A:maj", b"B:maj"))
    ref["sha256"] = sha256(file.read_bytes())
    manifest.write_text(json.dumps(data))
    transport = MagicMock()
    factory = MagicMock()
    monkeypatch.setattr(runtime, "send_request", transport)
    monkeypatch.setattr(runtime.ModalSandbox, "create", factory)
    assert run_live(path, datasets, out, oracle=True, **live_options(pilot)) == []
    transport.assert_not_called()
    factory.assert_not_called()
    assert len(list(out.glob("*/oracle-skip.json"))) == 1
    assert not list(out.glob("*/input-1.json"))
