import argparse
import fcntl
import json
import os
import shutil
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from runner.arrangement.model import Budget, OpenRouterPythonModel, api
from runner.arrangement.schemas import ModelConfig
from runner.arranger import (
    MAX_ACTIONS,
    MAX_OUTPUT_TOKENS,
    audio_duration,
    digest,
    run_arrangement,
    save,
)
from runner.tracing import redact

MODELS = {
    "astra": "openai/gpt-6.3-astra",
    "neon": "google/gemini-4-neon",
    "argon": "google/gemini-4-argon",
}
REPO = Path(__file__).resolve().parents[1]


def load_key():
    allowed = {
        "OPENROUTER_API_KEY",
        "MODAL_TOKEN_ID",
        "MODAL_TOKEN_SECRET",
        "MODAL_ENVIRONMENT",
    }
    if (REPO / ".env").exists():
        for line in (REPO / ".env").read_text().splitlines():
            name, separator, value = line.partition("=")
            if separator and name in allowed and not os.environ.get(name):
                os.environ[name] = value.strip().strip('"').strip("'")
    if not os.environ.get("OPENROUTER_API_KEY"):
        raise ValueError("OPENROUTER_API_KEY is missing")


class PythonModel(OpenRouterPythonModel):
    def __init__(self, alias, song, folder, budget, catalog, *, start_turn=0):
        super().__init__(
            config=ModelConfig(
                model_id=MODELS[alias],
                provider="openai" if alias == "astra" else None,
            ),
            request_prefix=f"{song}-{alias}",
            folder=folder,
            budget=budget,
            catalog_entry=catalog[alias],
            start_turn=start_turn,
            transport=api,
        )


def freeze(root, manifest):
    songs = json.loads(Path(manifest).read_text())
    for row in songs:
        audio = Path(row["path"]).read_bytes()
        row.update(sha256=digest(audio), duration=audio_duration(audio))
    files = [
        REPO / "runner" / name
        for name in (
            "arranger.py",
            "arranger_batch.py",
            "modal_sandbox.py",
            "python_kernel.py",
            "python_cell.py",
        )
    ]
    runtime = REPO / "runner/arrangement"
    files.extend(sorted(runtime.glob("*.py")))
    files.extend(sorted(runtime.glob("*.txt")))
    plan = dict(
        songs=songs,
        models=MODELS,
        actions=MAX_ACTIONS,
        max_output_per_response=MAX_OUTPUT_TOKENS,
        backend="Modal Linux",
        numerical_threads=1,
        persistent_python=True,
        command_seconds=65,
        memory_mib=1536,
        reasoning_effort="low",
        listening_packet_seconds=25,
        sandbox_lifetime_seconds=1800,
        code_sha256={
            str(file.relative_to(REPO)): digest(file.read_bytes()) for file in files
        },
        hypothesis="Independent autonomous full-song arranging may produce useful accompaniment on previously unused recordings. Quality and cost remain unmeasured until the runs and human review.",
        evaluation="Blind harmony, rhythm, perceived playability and overall votes; no reference labels or accuracy claims.",
        compute_reservation="USD 0.50 per sandbox including its full 30-minute lifetime, plus USD 1.00 build headroom. Conservative allowance, not an invoice.",
    )
    target = Path(root) / "plan.json"
    if target.exists() and json.loads(target.read_text()) != plan:
        raise ValueError("Frozen inputs or code changed; create a new batch directory")
    save(target, plan)
    return plan


def execute(root, manifest, cap, *, workers=2, resume_batch=None):
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    with (root / "batch.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        plan = freeze(root, manifest)
        load_key()
        catalog = {row["id"]: row for row in api("models")["data"]}
        selected = {alias: catalog[name] for alias, name in MODELS.items()}
        for info in selected.values():
            if "audio" not in info["architecture"]["input_modalities"]:
                raise ValueError("Selected model no longer supports audio")
        save(root / "models.json", selected)
        budget = Budget(root, cap, transport=api)
        if resume_batch is not None and not budget.rows:
            previous = json.loads((Path(resume_batch) / "ledger.json").read_text())
            if any(row.get("cost") is None for row in previous.values()):
                raise RuntimeError("Reconcile every prior request before recovery")
            budget.rows = {"prior:" + key: row for key, row in previous.items()}
            save(root / "ledger.json", budget.rows)
        if "modal-build" not in budget.rows:
            budget.reserve("modal-build", 1.0, modal=True)
        jobs = [(song, alias) for song in plan["songs"] for alias in MODELS]

        def run(job):
            song, alias = job
            folder = root / "attempts" / song["id"] / alias
            if folder.exists():
                return {
                    "song": song["id"],
                    "model": alias,
                    "status": "preserved",
                    "path": str(folder),
                }
            try:
                previous = (
                    Path(resume_batch) / "attempts" / song["id"] / alias
                    if resume_batch
                    else None
                )
                if previous is not None and (previous / "session.json").exists():
                    metadata = json.loads((previous / "session.json").read_text())
                    if metadata["status"] == "complete":
                        if metadata["source_sha256"] != digest(
                            Path(song["path"]).read_bytes()
                        ):
                            raise ValueError("Completed recovery source changed")
                        shutil.copytree(previous, folder)
                        return {**metadata, "song": song["id"], "preserved": True}
                budget.reserve("modal-" + song["id"] + "-" + alias, 0.50, modal=True)
                previous = (
                    Path(resume_batch) / "attempts" / song["id"] / alias
                    if resume_batch
                    else None
                )
                if previous is not None and not (previous / "history.json").exists():
                    previous = None
                start_turn = (
                    len(json.loads((previous / "history.json").read_text()))
                    if previous
                    else 0
                )
                result = run_arrangement(
                    Path(song["path"]).read_bytes(),
                    alias,
                    folder,
                    PythonModel(
                        alias,
                        song["id"],
                        folder,
                        budget,
                        selected,
                        start_turn=start_turn,
                    ),
                    resume_from=previous,
                )
                result.update(song=song["id"])
                print(
                    song["id"], alias, result["status"], result["actions"], flush=True
                )
                return result
            except Exception as exc:
                result = dict(
                    song=song["id"],
                    model=alias,
                    status="failed",
                    error=redact(str(exc)),
                )
                print(song["id"], alias, result["error"], flush=True)
                return result

        with ThreadPoolExecutor(max_workers=workers) as pool:
            results = list(pool.map(run, jobs))
        report = dict(
            results=results,
            model_spend_usd=sum(
                row.get("cost") or 0
                for row in budget.rows.values()
                if row["state"] == "settled"
            ),
            spend_with_compute_allowance_usd=budget.total(),
            approved_cap_usd=cap,
        )
        save(root / "report.json", report)
        return report


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--budget-usd", type=float, default=30)
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--resume-batch", type=Path)
    args = parser.parse_args()
    if args.execute:
        execute(
            args.root, args.manifest, args.budget_usd, resume_batch=args.resume_batch
        )
    else:
        print(json.dumps(freeze(args.root, args.manifest), indent=2))


if __name__ == "__main__":
    main()
