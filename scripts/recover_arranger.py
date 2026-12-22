import argparse
import json
import shutil
from pathlib import Path

from runner.arranger import digest, python_program, save


def prepare(source, destination):
    source, destination = Path(source), Path(destination)
    ledger = json.loads((source / "ledger.json").read_text())
    if any(row.get("cost") is None for row in ledger.values()):
        raise ValueError("Wait for all requests and reconcile billing before recovery")
    if not (source / "report.json").exists():
        raise ValueError("Wait for the batch to finish")
    shutil.copytree(
        source, destination, ignore=shutil.ignore_patterns("*.response", "frozen")
    )
    repairs = []
    for metadata_file in (destination / "attempts").glob("*/*/session.json"):
        metadata = json.loads(metadata_file.read_text())
        if metadata["status"] != "failed" or "worker disconnected" not in metadata.get(
            "error", ""
        ):
            continue
        folder = metadata_file.parent
        history_file = folder / "history.json"
        history = json.loads(history_file.read_text())
        candidates = []
        for file in (folder / "requests").glob("*.json"):
            request = json.loads(file.read_text())
            if (
                request.get("reply")
                and request.get("cost") is not None
                and request.get("id", "").endswith(f"-{len(history):02d}")
            ):
                candidates.append(request)
        if len(candidates) != 1:
            raise ValueError("Cannot identify the disconnected cell uniquely")
        request = candidates[0]
        program = python_program(request["reply"])
        original_hash = digest(history_file.read_bytes())
        history.append(
            dict(
                turn=len(history),
                action="run_python",
                note=program.split("\n")[0][:140],
                code="",
                attempted_code=program,
                receipt=request["id"],
                output="",
                worker_lost=True,
                error="Python worker disconnected while executing your last program (possible resource limit). Earlier successful Python state has been restored. Changes from the interrupted cell were discarded. The cell counts toward the 21-action limit.",
            )
        )
        save(history_file, history)
        repairs.append(
            dict(
                attempt=str(folder.relative_to(destination)),
                original_history_sha256=original_hash,
                appended_action=history[-1]["turn"],
                request=request["id"],
                reason="Preserve the paid interrupted cell and return a genuine execution-error notice on recovery",
            )
        )
    save(
        destination / "recovery-preparation.json",
        dict(source=str(source.resolve()), repairs=repairs),
    )
    return repairs


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    print(json.dumps(prepare(args.source, args.destination), indent=2))


if __name__ == "__main__":
    main()
