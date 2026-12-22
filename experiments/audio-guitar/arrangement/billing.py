# Offline transport for replaying the paid trial. Missing receipts never trigger spend.
import hashlib
import json
import os
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
RECORDED = ROOT / "runs/arrange"
HERE = Path(os.environ.get("RAGA_ARRANGEMENT_OUT", RECORDED))


def read(path):
    return json.loads(path.read_text())


def save(path, payload):
    path.parent.mkdir(exist_ok=True, parents=True)
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(payload, indent=1, allow_nan=False))
    temp.replace(path)


def now():
    return datetime.now(UTC).isoformat()


def init():
    print("Offline replay. The transport only reads matched saved responses.")


def report():
    print("Replay cost $0")


def call(model, tag, prompt, wav=None, validator=None):
    fingerprint = hashlib.sha256(prompt.encode() + (wav or b"")).hexdigest()[:14]
    cfg = model + ("-revise" if model == "deep" else "-listen")
    for i in range(3):
        file = RECORDED / "replies" / cfg / f"{tag}-{fingerprint}-{i}.json"
        if not file.exists():
            raise FileNotFoundError(
                f"Missing matching recorded reply for {tag}. No network calls are made."
            )
        row = read(file)
        if (
            row["wav_sha256"] != (hashlib.sha256(wav).hexdigest() if wav else None)
            or row["config"] != cfg
            or not row["prompt"].startswith(prompt)
        ):
            raise ValueError(f"Mismatched recording for {tag}")
        if row["status"] == "complete":
            txt = row["events"]
            try:
                obj = json.loads(txt[txt.index("{") : txt.rindex("}") + 1])
                if isinstance(obj, dict):
                    return validator(obj) if validator else obj
            except TypeError, IndexError, ValueError, KeyError:
                continue
    raise ValueError(f"No validated response for {tag}")
