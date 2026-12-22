import argparse
import base64
import fcntl
import json
import math
import os
import shutil
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from runner.arranger import (
    MAX_ACTIONS,
    MAX_OUTPUT_TOKENS,
    MODULES,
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


def api(path, body=None, *, progress=None, response_path=None):
    request = urllib.request.Request(
        "https://openrouter.ai/api/v1/" + path,
        data=json.dumps(body).encode() if body is not None else None,
        headers={
            "Authorization": "Bearer " + os.environ["OPENROUTER_API_KEY"],
            "Content-Type": "application/json",
            "X-OpenRouter-Metadata": "enabled",
        },
    )
    with urllib.request.urlopen(
        request, timeout=1800 if body is not None else 30
    ) as response:
        if progress is not None:
            progress(response.headers.get("X-Generation-Id"))
        raw = bytearray()
        deadline = time.monotonic() + 1800
        while chunk := response.read(65536):
            if time.monotonic() > deadline:
                raise TimeoutError("Provider response exceeded 30 minutes")
            if not raw:
                chunk = chunk.lstrip()
            raw.extend(chunk)
            if len(raw) > 16 * 1024**2:
                if response_path is not None:
                    Path(response_path).write_bytes(raw)
                raise ValueError("Provider JSON response exceeds limit")
    if response_path is not None:
        Path(response_path).write_bytes(raw)
    return json.loads(raw)


class Budget:
    def __init__(self, root, cap):
        if not math.isfinite(cap) or cap <= 0:
            raise ValueError("Use a positive finite budget")
        self.root, self.cap = Path(root), cap
        self.lock = threading.Lock()
        file = self.root / "ledger.json"
        self.rows = json.loads(file.read_text()) if file.exists() else {}

    def total(self):
        return sum(
            row["cost"] if row.get("cost") is not None else row["reserved"]
            for row in self.rows.values()
        )

    def reserve(self, key, amount, *, modal=False):
        with self.lock:
            if any(row.get("state") == "unknown" for row in self.rows.values()):
                raise RuntimeError("Unknown billing: reconcile ledger before dispatch")
            if key in self.rows:
                raise ValueError(
                    "Attempt already dispatched; use a new explicit attempt"
                )
            if not math.isfinite(amount) or amount <= 0:
                raise ValueError("Invalid reservation")
            if self.total() + amount > self.cap + 1e-9:
                raise RuntimeError(
                    "Approved total budget has insufficient unreserved funds"
                )
            if not modal:
                credits = api("credits")["data"]
                key_info = api("auth/key")["data"]
                available = credits["total_credits"] - credits["total_usage"]
                allowance = key_info.get("limit_remaining")
                if allowance is not None:
                    available = min(available, allowance)
                held = sum(
                    row["reserved"]
                    for row in self.rows.values()
                    if row.get("state") == "pending"
                )
                if available - held < amount + 0.10:
                    raise RuntimeError(
                        "OpenRouter credits insufficient for another reserved request"
                    )
            self.rows[key] = {
                "reserved": amount,
                "cost": amount if modal else None,
                "state": "modal_upper_bound" if modal else "pending",
            }
            save(self.root / "ledger.json", self.rows)

    def settle(self, key, cost):
        with self.lock:
            if cost is not None and (not math.isfinite(cost) or cost < 0):
                cost = None
            self.rows[key].update(
                cost=cost, state="settled" if cost is not None else "unknown"
            )
            save(self.root / "ledger.json", self.rows)


class PythonModel:
    def __init__(self, alias, song, folder, budget, catalog, *, start_turn=0):
        self.alias, self.song, self.folder = alias, song, Path(folder)
        self.budget, self.info = budget, catalog[alias]
        self.turn = start_turn

    def __call__(self, prompt, audio, limit):
        key = f"{self.song}-{self.alias}-{self.turn:02d}"
        self.turn += 1
        prices = self.info["pricing"]
        prompt_rate = max(float(prices["prompt"]), float(prices.get("audio", 0)))
        completion_rate = float(prices["completion"])
        reservation = 0.01 + 1.2 * (
            (len(prompt.encode()) + (25000 if audio else 2048)) * prompt_rate
            + limit * completion_rate
        )
        provider: dict = dict(
            require_parameters=True,
            allow_fallbacks=False,
            data_collection="deny",
            max_price=dict(
                prompt=prompt_rate * 1e6 * 1.12,
                completion=completion_rate * 1e6 * 1.12,
                request=0,
            ),
        )
        if self.alias == "astra":
            provider["only"] = ["openai"]
        content = [{"type": "input_text", "text": prompt}]
        if audio:
            content.insert(
                0,
                {
                    "type": "input_audio",
                    "audio_url": "data:audio/wav;base64,"
                    + base64.b64encode(audio).decode("ascii"),
                },
            )
        body = dict(
            model=MODELS[self.alias],
            input=[dict(role="user", content=content)],
            max_output_tokens=limit,
            reasoning={"effort": "low"},
            provider=provider,
            store=False,
        )
        self.budget.reserve(key, reservation)
        record: dict = dict(
            id=key,
            model=MODELS[self.alias],
            prompt=prompt,
            audio_sha256=digest(audio) if audio else None,
            provider_rule=provider,
            max_output_tokens=limit,
            state="pending",
            cost=None,
        )
        path = self.folder / "requests" / (key + ".json")
        save(path, record)
        started = time.monotonic()

        def progress(generation):
            if generation:
                record["generation"] = generation
                save(path, record)

        try:
            response = api(
                "responses",
                body,
                progress=progress,
                response_path=path.with_suffix(".response"),
            )
            usage = response.get("usage") or {}
            record.update(
                generation=response.get("id"),
                response_status=response.get("status"),
                usage=usage,
                actual_model=response.get("model"),
                cost=usage.get("cost"),
            )
            reply = "".join(
                item.get("text", "")
                for output in response.get("output", [])
                if output.get("type") == "message"
                for item in output.get("content", [])
                if item.get("type") == "output_text"
            )
            record.update(reply=reply, state="completed")
            if record["cost"] is None and record.get("generation"):
                receipt = api(
                    "generation?id=" + urllib.parse.quote(record["generation"])
                )["data"]
                record["cost"] = receipt.get("total_cost")
            if record["cost"] is None:
                raise RuntimeError("Provider omitted billing; pause for reconciliation")
            # Incomplete responses are retained and charged, but never executed.
            return (reply if response.get("status") == "completed" else ""), key
        except urllib.error.HTTPError as exc:
            record.update(
                state="rejected",
                http=exc.code,
                error=redact(exc.read(4096).decode(errors="replace")),
            )
            if exc.code in (400, 401, 402, 403, 404, 422, 429):
                record["cost"] = 0.0
            raise RuntimeError(
                f"OpenRouter rejected request: HTTP {exc.code}"
            ) from None
        except BaseException as exc:
            record.update(state="failed", error=redact(str(exc)))
            raise
        finally:
            if record["cost"] is None and record.get("generation"):
                try:
                    receipt = api(
                        "generation?id=" + urllib.parse.quote(record["generation"])
                    )["data"]
                    record["cost"] = receipt.get("total_cost")
                except Exception:
                    pass
            record["seconds"] = time.monotonic() - started
            save(path, record)
            self.budget.settle(key, record["cost"])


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
    files.extend(REPO / "experiments/audio-guitar" / name for name in MODULES)
    files.extend(
        REPO / "experiments/audio-guitar/arrangement" / name
        for name in ("autonomous.py", "arranger.txt", "python_controls.txt")
    )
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
        budget = Budget(root, cap)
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
