import argparse
import hashlib
import json
import platform
import tempfile
from pathlib import Path

import numpy
import scipy

from runner.arrangement.studio_tools import submit_bytes


def fingerprint(root):
    files = {}
    for path in sorted(root.rglob("*")):
        if path.is_file():
            with path.open("rb") as stream:
                files[str(path.relative_to(root))] = hashlib.file_digest(
                    stream, "sha256"
                ).hexdigest()
    return files


def verify(root, manifest):
    """Regenerate saved data with the maintained renderer, without executing programs."""
    root = Path(root).resolve()
    manifest = json.loads(Path(manifest).read_text())
    original = fingerprint(root)
    results = []
    with tempfile.TemporaryDirectory() as temporary:
        for row in manifest["saved_performances"]:
            attempt = root / "attempts" / row["song"] / row["model"]
            part_path = attempt / "part.json"
            if hashlib.sha256(part_path.read_bytes()).hexdigest() != row["part_sha256"]:
                raise ValueError("Saved submission differs from captured baseline")
            part = json.loads(part_path.read_text())
            score = part["score"]
            if "sections" not in score:
                score = {**score, "events": part["events"]}
            output = Path(temporary) / "guitar.wav"
            accepted = submit_bytes(json.dumps(score).encode(), row["duration"], output)
            rendered = output.read_bytes()
            expected = (attempt / "guitar.wav").read_bytes()
            digest = hashlib.sha256(rendered).hexdigest()
            if rendered != expected or digest != row["guitar_sha256"]:
                raise ValueError(f"Render changed: {row['song']}/{row['model']}")
            results.append(
                dict(
                    song=row["song"],
                    model=row["model"],
                    guitar_sha256=digest,
                    byte_identical=True,
                    plucks=len(accepted["events"]),
                )
            )
    if fingerprint(root) != original:
        raise ValueError("Saved run records changed during verification")
    return dict(
        python=platform.python_version(),
        system=platform.system(),
        machine=platform.machine(),
        numpy=numpy.__version__,
        scipy=scipy.__version__,
        original_files_checked=len(original),
        originals_unchanged=True,
        performances=results,
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    parser.add_argument(
        "--manifest",
        type=Path,
        default=Path(__file__).resolve().parents[1]
        / "tests/fixtures/arrangement_extraction/manifest.json",
    )
    args = parser.parse_args()
    print(json.dumps(verify(args.root, args.manifest), indent=2))


if __name__ == "__main__":
    main()
