import json

import numpy as np
from scipy.io import wavfile

from runner import arranger_player
from runner.arranger import save
from scripts.sandbox_smoke import synthetic_wav


def test_player_and_blind_assets_are_paired_and_level_matched(tmp_path, monkeypatch):
    experiment = tmp_path / "experiment"
    experiment.mkdir()
    original_template = arranger_player.EXP / "autonomous-blind.html"
    (experiment / "autonomous-blind.html").write_bytes(original_template.read_bytes())
    monkeypatch.setattr(arranger_player, "EXP", experiment)
    batch = tmp_path / "batch"
    songs = []
    for index in range(2):
        identity = "song0" + str(index + 1)
        source = tmp_path / (identity + ".wav")
        source.write_bytes(synthetic_wav())
        songs.append(
            dict(
                id=identity,
                title=identity,
                path=str(source),
                url="https://example.com/" + identity,
            )
        )
        for model in ("astra", "neon", "argon"):
            attempt = batch / "attempts" / identity / model
            save(attempt / "session.json", dict(status="complete"))
            save(
                attempt / "part.json",
                dict(
                    score=dict(capo=0, guide="Synthetic"),
                    events=[[0, 1, 0, 0.5, 0.5]],
                    diagnostics={},
                ),
            )
            (attempt / "guitar.wav").write_bytes(synthetic_wav())
    manifest = tmp_path / "manifest.json"
    save(manifest, songs)
    library = arranger_player.build(batch, manifest)
    assert len(library) == 2 and all(len(song["models"]) == 3 for song in library)
    room = experiment / "artifacts/new-songs-blind"
    data = json.loads((room / "set.json").read_text())
    key = json.loads((room / "reveal.json").read_text())
    for song in data["songs"]:
        assert len(song["rounds"]) == 2
        levels = []
        rate, source = wavfile.read(room / song["backing"])
        for pair in song["rounds"]:
            assert "Astra" in [key[name] for name in pair]
            for filename in pair:
                assert not any(label.lower() in filename for label in key.values())
                guide_rate, guide = wavfile.read(room / filename)
                assert guide_rate == rate == 22050 and len(guide) == len(source)
                levels.append(np.sqrt(np.mean(guide.astype(float) ** 2)))
        assert 20 * np.log10(max(levels) / min(levels)) < 0.01
    assert [key[song["rounds"][0][0]] for song in data["songs"]].count("Astra") == 1
    first_id = data["id"]
    arranger_player.build(batch, manifest)
    assert json.loads((room / "set.json").read_text())["id"] == first_id
    assert (
        'data-score-href="new-songs.html"'
        in (experiment / "new-songs-blind.html").read_text()
    )


def test_pending_arrangements_do_not_create_a_blind_room(tmp_path, monkeypatch):
    monkeypatch.setattr(arranger_player, "EXP", tmp_path / "experiment")
    source = tmp_path / "source.wav"
    source.write_bytes(synthetic_wav())
    manifest = tmp_path / "manifest.json"
    save(
        manifest,
        [
            dict(
                id="song01",
                title="Pending",
                url="https://example.com/",
                path=str(source),
            )
        ],
    )
    library = arranger_player.build(tmp_path / "batch", manifest)
    assert all(model["status"] == "pending" for model in library[0]["models"].values())
    assert not (tmp_path / "experiment/artifacts/new-songs-blind").exists()
