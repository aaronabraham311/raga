import json

import pytest
from examples.compare_hybrid import matched
from examples.compare_revised import load_js


def test_load_js_rejects_unexpected_assignment(tmp_path):
    path = tmp_path / "data.js"
    path.write_text("window.other={};")
    with pytest.raises(ValueError):
        load_js(path, "window.revisedCharts=")
    path.write_text("window.revisedCharts=" + json.dumps({"song": {}}) + ";\n")
    assert load_js(path, "window.revisedCharts=") == {"song": {}}


def test_three_way_comparison_uses_only_shared_eligible_seconds():
    ref = [dict(start=0, end=2, chord="C")]
    offline = [dict(start=0, end=2, chord="C")]
    hybrid = [dict(start=0, end=2, chord="G")]
    revised = [dict(start=0, end=1, chord="C"), dict(start=1, end=2, chord="N")]
    result = matched(ref, offline=offline, hybrid=hybrid, revised=revised)
    assert result == {"seconds": 1, "offline": 1, "hybrid": 0, "revised": 1}


def test_second_mode_writes_separate_player_files(tmp_path, monkeypatch):
    from examples import compare_revised

    events = [{"start": 0, "end": 1, "chord": "C"}]
    original = dict(
        id="song",
        audio_sha256="audio",
        chart_sha256="chart",
        capo=0,
        astra=events,
        sparse=events,
    )
    prior = dict(
        source_sha256="audio", astra_sha256="chart", chart_id="prior", events=events
    )
    (tmp_path / "data.js").write_text(
        "window.comparisons=" + json.dumps([original]) + ";"
    )
    (tmp_path / "hybrid.js").write_text(
        "window.hybridCharts=" + json.dumps({"song": prior}) + ";"
    )
    fused = dict(
        source_sha256="audio",
        events=events,
        windows=[],
        valid_windows=1,
        window_count=1,
        overrides=0,
        fallback_seconds=0,
    )
    (tmp_path / "song.json").write_text(json.dumps(fused))
    (tmp_path / "song-chart.json").write_text("{}")
    monkeypatch.setattr(
        compare_revised,
        "digest",
        lambda path: "chart" if path.name.endswith("-chart.json") else "audio",
    )
    monkeypatch.setattr(compare_revised, "playable", lambda events, capo: events)
    monkeypatch.setattr(
        compare_revised,
        "render",
        lambda source, target, events, chart: target.write_bytes(b"audio"),
    )
    compare_revised.build(tmp_path, tmp_path, tmp_path, second=True)
    data = load_js(tmp_path / "second.js", "window.secondCharts=")["song"]
    assert data["hybrid_chart_id"] == "prior"
    assert "second listen" in data["comparison"]
    assert (tmp_path / "song-second.wav").read_bytes() == b"audio"
    assert (tmp_path / "second-summary.json").exists()
    assert not (tmp_path / "revised.js").exists()
    compare_revised.build(tmp_path, tmp_path, tmp_path)
    final = load_js(tmp_path / "revised.js", "window.revisedCharts=")["song"]
    assert final["second_chart_id"] == data["chart_id"]
    assert final["vs_second"]["stats"]["agreement"] == 1.0
    assert final["matched"]["second"] == 1.0
    stale = dict(data, source_sha256="wrong audio")
    (tmp_path / "second.js").write_text(
        "window.secondCharts=" + json.dumps({"song": stale}) + ";"
    )
    with pytest.raises(ValueError, match="Stale second"):
        compare_revised.build(tmp_path, tmp_path, tmp_path)
