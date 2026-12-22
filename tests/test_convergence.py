import pytest

from runner.convergence import progress


def chart(first="C", boundary=1.0):
    return [
        {"start": 0.0, "end": boundary, "chord": first},
        {"start": boundary, "end": 2.0, "chord": "G"},
    ]


def query(**kw):
    return {"tool": "listen", "start": 0, "end": 1, **kw}


def test_stable_and_enharmonic_small_timing_drift():
    a = chart("C#")
    b = chart("Db", 1.01)
    result = progress([a, b, a, b], [0.5] * 4, [[], [], []])
    assert result["stalled"]
    assert result["changed_seconds"] == pytest.approx(0.01)
    assert "stable" in result["message"]


def test_oscillation_requires_two_cycles_and_flat_scores():
    a, b = chart("C"), chart("D")
    assert not progress([a, b, a, b], [0.5] * 4, [[], [], []])["stalled"]
    r = progress([a, b, a, b, a], [0.5] * 5, [[], [], [], []])
    assert r["stalled"] and "alternating" in r["message"]
    assert not progress([a, b, a, b, a], [0.5, 0.5, 0.5, 0.5, 0.6], [[], [], [], []])[
        "stalled"
    ]


def test_repeated_queries_and_new_targets_or_speed():
    a = chart()
    previous = query()
    repeated = query(start=0.05, end=1.0, heard="new note")
    result = progress([a] * 4, [0.5] * 4, [[previous], [previous], [repeated]])
    assert result["repeat_queries"] == 1 and result["stalled"]
    changed = progress([a, a, a], [0.5] * 3, [[previous], [query(speed=0.75)]])
    assert changed["repeat_queries"] == 0 and not changed["stalled"]
    assert (
        progress(
            [a, a, a],
            [0.5] * 3,
            [
                [query(tool="consult", question="root?")],
                [query(tool="consult", question="third?")],
            ],
        )["repeat_queries"]
        == 0
    )


def test_score_improvement_and_bad_lengths():
    a = chart()
    assert not progress(
        [a] * 4, [0.5] * 4, [[query()], [query()], [query(speed=0.75)]]
    )["stalled"]
    assert not progress([a] * 4, [0.5, 0.5, 0.5, 0.6], [[], [], []])["stalled"]
    with pytest.raises(ValueError):
        progress([a], [], [])


def test_repeated_feedback_no_intervals():
    result = progress([chart()] * 4, [0.5] * 4, [[{"tool": "feedback"}]] * 3)
    assert result["stalled"] and result["repeat_queries"] == 1


def test_continued_exploration_still_reports_a_stable_chart():
    actions = [[query(start=0.2 * i, end=0.2 * i + 0.1)] for i in range(4)]
    outcome = progress([chart()] * 5, [0.6] * 5, actions)
    assert outcome["stalled"] and not outcome["repeat_queries"]
