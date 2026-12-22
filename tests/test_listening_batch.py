import io
import wave
from copy import deepcopy
from threading import Barrier, Event, get_ident

import numpy as np
import pytest

from runner import listening_batch
from runner.listening_batch import execute_batch

RATE = 8000


def _wav(*, duration=2, frequency=440):
    buffer = io.BytesIO()
    samples = (
        1000 * np.sin(2 * np.pi * frequency * np.arange(RATE * duration) / RATE)
    ).astype("<i2")
    with wave.open(buffer, "wb") as output:
        output.setparams((1, 2, RATE, len(samples), "NONE", ""))
        output.writeframes(samples.tobytes())
    return buffer.getvalue()


def _frames(data):
    with wave.open(io.BytesIO(data)) as source:
        return source.getnframes(), source.readframes(source.getnframes())


def test_local_queries_run_concurrently_and_results_keep_action_order(monkeypatch):
    rendezvous = Barrier(2, timeout=3)
    second_finished = Event()
    worker_threads = set()
    caller = get_ident()

    def inspect(wav, events, action, *, audio):
        worker_threads.add(get_ident())
        rendezvous.wait()
        if action["tool"] == "pitch":
            assert second_finished.wait(3)
        else:
            second_finished.set()
        return action["tool"], None

    monkeypatch.setattr(listening_batch, "inspect_clip", inspect)
    result = execute_batch(
        _wav(),
        [],
        [{"tool": "pitch"}, {"tool": "bass"}],
        native=False,
        overlay=lambda wav, _: wav,
        consult=lambda *_: "unused",
    )
    assert result == [("pitch", None), ("bass", None)]
    assert len(worker_threads) == 2 and caller not in worker_threads


@pytest.mark.parametrize("native", [True, False])
def test_measurements_mix_and_consult_preserve_clock_order_and_inputs(native):
    source = _wav()
    mixed = _wav(frequency=330)
    chart = [{"start": 0, "end": 2, "chord": "Am"}]
    actions = [
        {"tool": tool, "start": 0.5, "end": 1, "chords": ["Am", "C"]}
        for tool in ("listen", "pitch", "bass", "spectrum", "beats", "compare")
    ] + [
        {"tool": "mix", "start": 0.1, "end": 0.4},
        {"tool": "consult", "start": 0.7, "end": 1.2, "question": "Which third?"},
        {"tool": "mix", "start": 1.3, "end": 1.6},
    ]
    original_chart, original_actions = deepcopy(chart), deepcopy(actions)
    overlays, consultations = [], []
    caller = get_ident()

    def overlay(wav, events):
        assert wav == source
        overlays.append(events)
        events[0]["chord"] = "Dm"
        return mixed

    def consult(prompt, wav):
        assert get_ident() == caller
        consultations.append((prompt, wav))
        return f"advisor {len(consultations)}"

    results = execute_batch(
        source, chart, actions, native=native, overlay=overlay, consult=consult
    )
    assert len(results) == len(actions)
    assert chart == original_chart and actions == original_actions
    assert len(overlays) == 1
    for text, _ in results[:6]:
        assert "0.500–1.000s" in text
    assert all(audio is None for _, audio in results[1:6])
    assert results[0][1] is not None if native else results[0][1] is None
    assert "Attack candidates" in results[4][0]
    assert "heuristic" in results[5][0]

    if native:
        assert len(consultations) == 1
        assert "Which third?" in consultations[0][0]
        assert _frames(consultations[0][1])[0] == 4000
        assert results[7] == ("Second ear: advisor 1", None)
        for result, start in ((results[6], 0.1), (results[8], 1.3)):
            text, segment = result
            assert segment is not None and text.startswith("Synthetic mix.")
            _, original_samples = _frames(mixed)
            frames, actual_samples = _frames(segment)
            first = round(start * RATE) * 2
            assert (
                frames == 2400
                and actual_samples == original_samples[first : first + frames * 2]
            )
    else:
        assert all(audio is None for _, audio in results)
        assert len(consultations) == 3
        assert "seconds 0.1 to 0.4" in consultations[0][0]
        assert 'Guide chart [[0,"Am"]]' in consultations[0][0]
        assert "Which third?" in consultations[1][0]
        assert "seconds 1.3 to 1.6" in consultations[2][0]
        assert [result[0] for result in results[6:]] == [
            f"Second ear: advisor {i}" for i in (1, 2, 3)
        ]


def test_independent_failures_do_not_lose_valid_neighbors():
    source = _wav()
    consulted = []

    def consult(prompt, wav):
        consulted.append(prompt)
        if "bad question" in prompt:
            raise ValueError("advisor rejected the question")
        return "Useful evidence"

    actions = [
        {"tool": "exec", "start": 0, "end": 1},
        {"tool": "listen", "start": -1, "end": 1},
        {"tool": "mix", "start": 0, "end": 2},
        {"tool": "consult", "start": 0, "end": 1, "question": "bad question"},
        {"tool": "consult", "start": 0, "end": 3, "question": "outside clip"},
        {"tool": "consult", "start": 0, "end": 1},
        {"tool": "pitch", "start": 0, "end": 1},
    ]
    results = execute_batch(
        source,
        [],
        actions,
        native=False,
        overlay=lambda *_: _wav(duration=1),
        consult=consult,
    )
    assert all(
        text.startswith("Invalid command.") and audio is None
        for text, audio in results[:5]
    )
    assert "Unknown listening tool" in results[0][0]
    assert "inside the clip" in results[1][0]
    assert "preserve the original duration" in results[2][0]
    assert "advisor rejected" in results[3][0]
    assert len(consulted) == 2
    assert results[5] == ("Second ear: Useful evidence", None)
    assert "Strongest measured pitch classes" in results[6][0]


def test_invalid_mix_never_renders_or_forwards():
    def unexpected(*_):
        pytest.fail("Invalid operation should never invoke callback")

    results = execute_batch(
        _wav(),
        [],
        [{"tool": "mix", "start": 0, "end": 3}],
        native=False,
        overlay=unexpected,
        consult=unexpected,
    )
    assert results[0][0].startswith("Invalid command.") and results[0][1] is None
    assert (
        execute_batch(
            _wav(), [], [], native=True, overlay=unexpected, consult=unexpected
        )
        == []
    )


def test_advisor_failure_is_independent_but_external_stop_propagates():
    actions = [
        {"tool": "consult", "start": 0, "end": 0.5},
        {"tool": "consult", "start": 0.5, "end": 1},
    ]
    calls = []

    def failing_advisor(*_):
        calls.append(get_ident())
        if len(calls) == 1:
            raise RuntimeError("unavailable")
        return "Other advisor result"

    assert execute_batch(
        _wav(),
        [],
        actions,
        native=False,
        overlay=lambda wav, _: wav,
        consult=failing_advisor,
    ) == [
        ("Advisor tool failed (RuntimeError).", None),
        ("Second ear: Other advisor result", None),
    ]

    class Stop(Exception):
        pass

    def stop(*_):
        raise Stop("budget")

    with pytest.raises(Stop, match="budget"):
        execute_batch(
            _wav(), [], actions, native=False, overlay=lambda wav, _: wav, consult=stop
        )
