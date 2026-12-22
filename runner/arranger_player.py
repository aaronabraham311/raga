import argparse
import base64
import json
import secrets
import shutil
from pathlib import Path

from runner.arranger import digest, save
from runner.arranger_batch import MODELS, REPO

EXP = REPO / "experiments/audio-guitar"
LABELS = {"astra": "Astra", "neon": "Neon", "argon": "Argon"}


def companion(path):
    payload = (
        path.read_text()
        if path.suffix == ".json"
        else json.dumps(base64.b64encode(path.read_bytes()).decode("ascii"))
    )
    path.with_suffix(path.suffix + ".js").write_text(
        "document.currentScript.payload=" + payload + ";", encoding="utf-8"
    )


def build(root, manifest):
    root = Path(root)
    songs = json.loads(Path(manifest).read_text())
    assets = EXP / "artifacts/new-songs"
    assets.mkdir(parents=True, exist_ok=True)
    library = []
    for song in songs:
        source = Path(song["path"])
        backing = assets / (song["id"] + "-source.wav")
        if not backing.exists() or digest(backing.read_bytes()) != digest(
            source.read_bytes()
        ):
            shutil.copyfile(source, backing)
            companion(backing)
        row = dict(
            id=song["id"],
            title=song["title"],
            url=song["url"],
            source=backing.name,
            models={},
        )
        for alias in MODELS:
            attempt = root / "attempts" / song["id"] / alias
            session = attempt / "session.json"
            status = (
                json.loads(session.read_text())
                if session.exists()
                else {"status": "pending"}
            )
            entry = dict(
                title=LABELS[alias],
                status=status["status"],
                message=status.get("error", ""),
            )
            part = attempt / "part.json"
            if status["status"] == "complete" and part.exists():
                document = json.loads(part.read_text())
                name = song["id"] + "-" + alias
                audio = assets / (name + ".wav")
                shutil.copyfile(attempt / "guitar.wav", audio)
                companion(audio)
                chart = assets / (name + ".json")
                save(chart, document)
                entry.update(
                    audio=audio.name,
                    chart=chart.name,
                    capo=document["score"]["capo"],
                    guide=document["score"]["guide"],
                    events=document["events"],
                    diagnostics=document["diagnostics"],
                )
            row["models"][alias] = entry
        library.append(row)
    save(assets / "library.json", library)
    companion(assets / "library.json")
    if all(
        entry["status"] == "complete"
        for song in library
        for entry in song["models"].values()
    ):
        build_blind(library, assets)
    return library


def build_blind(library, assets):
    import numpy as np
    from arrangement.blind import mono
    from scipy.io import wavfile

    room = EXP / "artifacts/new-songs-blind"
    # Preserve the randomized set and saved ballots when rebuilding the practice page.
    fingerprint = digest(json.dumps(library, sort_keys=True).encode())
    if (room / "fingerprint").exists() and (
        room / "fingerprint"
    ).read_text() == fingerprint:
        return
    room.mkdir(parents=True, exist_ok=True)
    rows, key = [], {}
    for index, song in enumerate(library):
        original = mono(assets / song["source"])
        guides = {
            alias: mono(assets / model["audio"])
            for alias, model in song["models"].items()
        }
        normalized = {}
        for alias, signal in guides.items():
            if abs(len(signal) - len(original)) > 2:
                raise ValueError("Guide and source durations differ")
            signal = np.pad(
                signal[: len(original)], (0, max(0, len(original) - len(signal)))
            )
            rms = float(np.sqrt(np.mean(signal**2)))
            if rms <= 0:
                raise ValueError("Silent guitar")
            normalized[alias] = signal / rms
        source_rms = float(np.sqrt(np.mean(original**2)))
        source = original / (source_rms * 10 ** (-2 / 20))
        scale = min(
            0.08,
            0.90
            / max(np.max(np.abs(signal)) for signal in [source, *normalized.values()]),
        )

        def write(signal, scale=scale):
            name = secrets.token_hex(12) + ".wav"
            path = room / name
            wavfile.write(path, 22050, np.rint(signal * scale * 32767).astype(np.int16))
            companion(path)
            return name

        backing = write(source)
        rounds = []
        for round_index, alias in enumerate(("neon", "argon")):
            pair = []
            for actor in ("astra", alias):
                name = write(normalized[actor])
                key[name] = LABELS[actor]
                pair.append(name)
            if (index + round_index) % 2:
                pair.reverse()
            rounds.append(pair)
        rows.append(dict(title=song["title"], backing=backing, rounds=rounds))
    save(room / "set.json", dict(id=fingerprint[:24], songs=rows))
    save(room / "reveal.json", key)
    companion(room / "set.json")
    companion(room / "reveal.json")
    (room / "fingerprint").write_text(fingerprint)
    template = (EXP / "autonomous-blind.html").read_text()
    template = template.replace(
        'data-listening-set="autonomous-blind"', 'data-listening-set="new-songs-blind"'
    )
    template = template.replace("all four songs", "both songs").replace(
        "all eight comparisons", "all four comparisons"
    )
    template = template.replace(
        "<h1>Guitar arrangement comparison</h1>",
        "<h1>Two new songs · blind comparison</h1>",
    )
    template = template.replace(
        '<p><a href="blind.html">',
        '<p><a href="new-songs.html">Practice these arrangements</a> · <a href="blind.html">',
    )
    template = template.replace(
        'data-book="autonomous-book"', 'data-score-href="new-songs.html"'
    )
    (EXP / "new-songs-blind.html").write_text(template)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    parser.add_argument("--manifest", type=Path, required=True)
    args = parser.parse_args()
    library = build(args.root, args.manifest)
    print(
        "Prototype updated:",
        sum(
            model["status"] == "complete"
            for song in library
            for model in song["models"].values()
        ),
        "complete arrangements",
    )


if __name__ == "__main__":
    main()
