import csv
import json
import os
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
ASSETS = ROOT / "experiments/audio-guitar/artifacts"
RUN = ROOT / "runs/arrange"
MODELS = {"carbon": "Carbon", "helium": "Helium", "deep": "DeepSeek"}
SONGS = ("sakhi", "kizhakku", "pavazha", "radhimaa", "flower")


def build(assets=ASSETS, run=RUN):
    out = assets / "arranged"
    out.mkdir(exist_ok=True)
    with (ROOT / "runs/selective-songs/tracks.csv").open() as file:
        titles = {row["id"]: row["title"] for row in csv.DictReader(file)}

    def asset(src, name):
        dst = out / name
        tmp = dst.with_suffix(dst.suffix + ".tmp")
        tmp.unlink(missing_ok=True)
        try:
            os.link(src, tmp)
        except OSError:
            shutil.copyfile(src, tmp)
        tmp.replace(dst)
        return name

    songs = {}
    for slug in SONGS:
        lead = run / "melody" / slug
        song = dict(
            title=titles[slug],
            source=asset(assets / "audio" / f"{slug}.wav", f"{slug}-source.wav"),
            lead=asset(lead.with_suffix(".wav"), f"{slug}-lead.wav"),
            leadChart=asset(lead.with_suffix(".json"), f"{slug}-lead.json"),
            models={},
        )
        song["notes"] = json.loads(lead.with_suffix(".json").read_text())["notes"]
        for key, title in MODELS.items():
            base = run / "final" / key / slug
            chart = json.loads(base.with_suffix(".json").read_text())
            song["models"][key] = dict(
                title=title,
                capo=chart["capo"],
                timeline=chart["timeline"],
                chart=asset(base.with_suffix(".json"), f"{slug}-{key}.json"),
                audio=asset(base.with_suffix(".wav"), f"{slug}-{key}.wav"),
            )
        songs[slug] = song
    (out / "library.js").write_text(
        "window.practiceLibrary=" + json.dumps(songs) + ";\n"
    )


if __name__ == "__main__":
    build()
