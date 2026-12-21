"""Refresh the offline library after rendering a new song."""

import json
import re
from pathlib import Path


def catalog(root):
    songs = []
    for path in sorted((root / "artifacts").glob("*-chart.json")):
        slug = path.name.removesuffix("-chart.json")
        if not re.fullmatch("[a-z0-9-]+", slug):
            raise ValueError(f"Invalid song ID: {slug}")
        info = json.loads(path.read_text())
        pdf = re.sub(r"[^\w-]+", "-", info["title"]).strip("-")
        baseline = path.with_name(slug + "-baseline.json")
        seconds = (
            round(json.loads(baseline.read_text())["excerpt"]["end"])
            if baseline.exists()
            else None
        )
        links = {
            "player": f"artifacts/{slug}-review.html",
            "pdf": f"output/pdf/{pdf}.pdf",
            "lead": f"artifacts/{slug}-lead.gp",
            "gp": f"artifacts/{slug}.gp",
            "tab": f"artifacts/{slug}.atex",
        }
        songs.append(
            dict(
                id=slug,
                title=info["title"],
                credit=info.get("artist") or info.get("film"),
                capo=info["capo"],
                key=info.get("key", ""),
                bpm=info["quarter_bpm"],
                meter=info.get("meter", "7 8").replace(" ", "/"),
                seconds=seconds,
                **{k: v for k, v in links.items() if (root / v).is_file()},
            )
        )
    clips = {
        "0:00–0:30": "summer-review",
        "0:30–1:00": "summer-day-two-review",
        "Bass experiment": "summer-bass-review",
    }
    return dict(
        songs=songs,
        clips={
            k: f"artifacts/{v}.html"
            for k, v in clips.items()
            if (root / f"artifacts/{v}.html").is_file()
        },
    )


if __name__ == "__main__":
    root = Path(__file__).resolve().parents[1]
    data = catalog(root)
    (root / "repertoire/library.js").write_text(
        "const library = " + json.dumps(data, indent=2) + ";\n"
    )
    print(len(data["songs"]), "charts and", len(data["clips"]), "practice clips")
