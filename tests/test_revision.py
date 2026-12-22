import io
import wave
from copy import deepcopy

import numpy as np
import pytest

from runner import revision


def _wav(samples: np.ndarray, rate: int = 8000, width: int = 2) -> bytes:
    output = io.BytesIO()
    with wave.open(output, "wb") as audio:
        channels = 1 if samples.ndim == 1 else samples.shape[1]
        audio.setparams((channels, width, rate, len(samples), "NONE", "not compressed"))
        audio.writeframes(samples.astype("<i2" if width == 2 else "u1").tobytes())
    return output.getvalue()


def _pcm(wav: bytes) -> tuple[int, int, int, np.ndarray]:
    with wave.open(io.BytesIO(wav)) as audio:
        count = audio.getnframes()
        return (
            audio.getframerate(),
            audio.getnchannels(),
            count,
            np.frombuffer(audio.readframes(count), dtype="<i2"),
        )


def _chart(chord: str, change: str) -> list[dict]:
    return [
        {"start": 0.0, "end": 0.5, "chord": chord},
        {"start": 0.5, "end": 1.25, "chord": change},
    ]


def test_review_turn_uses_original_timeline_and_prior_charts(monkeypatch):
    source = _wav(np.zeros(10000))
    draft, sparse = _chart("C", "Dm"), _chart("F", "G")
    original_charts = deepcopy((draft, sparse))
    calls = []

    def capture(wav, events):
        calls.append((wav, events))
        return "captured original evidence"

    monkeypatch.setattr(revision, "evidence", capture)
    turn = revision.review_turn(source, draft, sparse)

    assert turn.audio == source
    assert "1.25000 second recording" in turn.prompt
    assert 'First chart [[0.0,"C"],[0.5,"Dm"]]' in turn.prompt
    assert 'Independent local chord detector [[0.0,"F"],[0.5,"G"]]' in turn.prompt
    assert "This is your previous draft" in turn.prompt
    assert "captured original evidence" in turn.prompt
    assert "Start at 0" in turn.prompt and "no end marker" in turn.prompt
    assert calls == [(source, draft)]
    assert (draft, sparse) == original_charts

    critic = revision.review_turn(source, draft, sparse, critic=True)
    assert "another musician's draft" in critic.prompt
    assert critic.audio == source


def test_sound_check_uses_playback_but_original_measurements(monkeypatch):
    source = _wav(np.ones(10000))
    playback = _wav(np.full(10000, 2))
    draft, sparse, revised, peer = (
        _chart("C", "Dm"),
        _chart("F", "G"),
        _chart("Am", "Bb"),
        _chart("A", "Bm"),
    )
    original_charts = deepcopy((draft, sparse, revised, peer))
    calls = []

    def capture(wav, events):
        calls.append((wav, events))
        return "captured original evidence"

    monkeypatch.setattr(revision, "evidence", capture)
    turn = revision.review_turn(
        source, draft, sparse, revised=revised, playback=playback, peer=peer
    )

    assert turn.audio == playback
    assert calls == [(source, revised)]
    assert 'Revision now playing [[0.0,"Am"],[0.5,"Bb"]]' in turn.prompt
    assert (
        'Another listener\'s independent revision [[0.0,"A"],[0.5,"Bm"]]' in turn.prompt
    )
    assert "guide itself is NOT evidence" in turn.prompt
    assert "Measurements on the original only" in turn.prompt
    assert (draft, sparse, revised, peer) == original_charts


@pytest.mark.parametrize("missing", ["playback", "revised", "peer_revision"])
def test_review_rejects_inconsistent_prior_turns(missing):
    source = _wav(np.zeros(10000))
    draft = _chart("C", "Dm")
    with pytest.raises(ValueError, match="must travel together"):
        revision.review_turn(
            source,
            draft,
            draft,
            revised=draft if missing == "playback" else None,
            playback=source if missing == "revised" else None,
            peer=draft if missing == "peer_revision" else None,
        )


def test_mix_preserves_sample_clock_and_mixes_stereo_to_mono():
    song = np.array([[1000, 3000], [-3000, -1000], [3000, 1000], [-1000, -3000]])
    source = _wav(song, rate=16000)
    guide = np.array([1.0, -1.0, 1.0, -1.0])
    before = guide.copy()
    rate, channels, count, mixed = _pcm(revision.mix_guide(source, guide))

    assert (rate, channels, count) == (16000, 1, len(song))
    np.testing.assert_array_equal(mixed, [2900, -2900, 2900, -2900])
    np.testing.assert_array_equal(guide, before)


def test_silent_guide_and_silent_song():
    source = _wav(np.array([100, -200, 300, -400]))
    silence = np.zeros(4)
    np.testing.assert_array_equal(
        _pcm(revision.mix_guide(source, silence))[3], [100, -200, 300, -400]
    )
    silent_source = _wav(silence)
    guide = np.ones(4)
    np.testing.assert_array_equal(
        _pcm(revision.mix_guide(silent_source, guide))[3], silence
    )


@pytest.mark.parametrize(
    "guide", [np.zeros(3), np.zeros((4, 1)), np.array([0, 0, 0, np.nan])]
)
def test_rejects_malformed_guide(guide):
    with pytest.raises(ValueError, match="sample-aligned mono guide"):
        revision.mix_guide(_wav(np.zeros(4)), guide)


def test_rejects_wrong_pcm_format():
    with pytest.raises(ValueError, match="PCM16"):
        revision.mix_guide(_wav(np.zeros(4), width=1), np.zeros(4))


def test_iterate_replays_each_new_chart_over_clean_source_and_stops_on_cycle():
    from runner.enums import TranscriptionTask
    from runner.schemas import TranscriptionJob

    wav = _wav(np.ones(10000))
    playback = _wav(np.full(10000, 3))
    job = TranscriptionJob(
        v=1, id="clip", duration_s=1.25, task=TranscriptionTask.CHORDS
    )
    first, sparse = _chart("C", "Dm"), _chart("G", "D")
    second, third = _chart("Am", "F"), _chart("Em", "G")
    results = iter([second, third, second])
    calls, renders, criticisms = [], [], []

    def listen(turn):
        calls.append(turn)
        return next(results)

    def critic(turn):
        criticisms.append(turn)
        return _chart("Bb", "F")

    def overlay(source, chart):
        assert source == wav
        renders.append(chart)
        return playback

    history = revision.iterate(
        job,
        wav,
        first,
        sparse,
        listen=listen,
        overlay=overlay,
        critic=critic,
        sound_checks=5,
    )
    assert history == [first, second, third, second]
    assert renders == [second, third]
    assert [c.audio for c in calls] == [wav, playback, playback]
    assert all("another musician" in t.prompt for t in criticisms)
    assert 'First chart [[0.0,"Am"]' in criticisms[1].prompt
    assert all('independent revision [[0.0,"Bb"]' in t.prompt for t in calls[1:])
    with pytest.raises(ValueError, match="duration"):
        revision.review_turn(
            wav, first, sparse, revised=second, playback=_wav(np.ones(500))
        )
    with pytest.raises(ValueError):
        revision.iterate(job, wav, first, sparse, listen=lambda _: [], overlay=overlay)


def test_final_audit_exposes_disagreements_on_clean_recording():
    wav = _wav(np.zeros(10000))
    turn = revision.clean_audit(
        wav, _chart("C", "F"), _chart("C", "Fm"), _chart("A", "Dm")
    )
    assert turn.audio == wav
    assert "0.50-1.25 F to Fm" in turn.prompt
    assert "0.00-0.50" not in turn.prompt
    assert '[[0.0,"C"],[0.5,"Fm"]]' in turn.prompt
