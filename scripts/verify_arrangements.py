import argparse
import json
import tempfile
from pathlib import Path

from runner.arranger import audio_duration, digest, save, submit_bytes


def verify(root):
    from arrangement.studio_tools import listen_bytes

    root = Path(root)
    plan = json.loads((root / "plan.json").read_text())
    checks = []
    for song in plan["songs"]:
        source = Path(song["path"]).read_bytes()
        if digest(source) != song["sha256"]:
            raise ValueError("Recording changed")
        duration = audio_duration(source)
        for model in plan["models"]:
            attempt = root / "attempts" / song["id"] / model
            if not (attempt / "session.json").exists():
                checks.append(dict(song=song["id"], model=model, status="not_run"))
                continue
            session = json.loads((attempt / "session.json").read_text())
            if session["status"] != "complete":
                checks.append(
                    dict(song=song["id"], model=model, status=session["status"])
                )
                continue
            if session["source_sha256"] != song["sha256"]:
                raise ValueError("Arrangement source mismatch")
            part = json.loads((attempt / "part.json").read_text())
            score = part["score"]
            if "sections" not in score:
                score = {**score, "events": part["events"]}
            with tempfile.TemporaryDirectory() as temporary:
                output = Path(temporary) / "guitar.wav"
                result = submit_bytes(json.dumps(score).encode(), duration, output)
                expected = (attempt / "guitar.wav").read_bytes()
                if output.read_bytes() != expected:
                    raise ValueError(
                        "Submitted performance does not reproduce its audio"
                    )
            history = json.loads((attempt / "history.json").read_text())
            original_listens = 0
            for row in history:
                if (
                    row.get("packet")
                    and digest((attempt / f"{row['turn']}.wav").read_bytes())
                    != row["packet"]
                ):
                    raise ValueError("Listening packet changed")
                if row.get("play", [None])[0] == "song.wav":
                    expected_packet = listen_bytes(source, *row["play"][1:])
                    if digest(expected_packet) != row["packet"]:
                        raise ValueError(
                            "Original listening packet differs from its requested recording passage"
                        )
                    original_listens += 1
            checks.append(
                dict(
                    song=song["id"],
                    model=model,
                    status="complete",
                    duration=duration,
                    plucks=len(result["events"]),
                    capo=score["capo"],
                    guitar_sha256=digest(expected),
                    listens=sum("packet" in row for row in history),
                    original_passages_verified=original_listens,
                    actions=len(history),
                    mechanical_checks="passed; human musical review pending",
                )
            )
    save(root / "verification.json", checks)
    return checks


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    args = parser.parse_args()
    print(json.dumps(verify(args.root), indent=2))


if __name__ == "__main__":
    main()
