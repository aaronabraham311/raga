import base64
import json
import math
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from runner.arrangement.schemas import ModelConfig
from runner.arranger import digest, save
from runner.tracing import redact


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


def reported_cost(value):
    # A malformed or missing provider charge is unresolved, never free.
    if type(value) in (int, float):
        try:
            if math.isfinite(value) and value >= 0:
                return value
        except OverflowError:
            pass
    return None


class Budget:
    def __init__(self, root, cap, *, transport=None):
        if not math.isfinite(cap) or cap <= 0:
            raise ValueError("Use a positive finite budget")
        self.root, self.cap = Path(root), cap
        self.transport = transport or api
        self.lock = threading.Lock()
        file = self.root / "ledger.json"
        self.rows = json.loads(file.read_text()) if file.exists() else {}

    def total(self):
        return sum(
            row["cost"] if row.get("cost") is not None else row["reserved"]
            for row in self.rows.values()
        )

    def reserve(self, key, amount):
        with self.lock:
            if key in self.rows:
                raise ValueError(
                    "Attempt already dispatched; use a new explicit attempt"
                )
            if any(
                row.get("state") != "settled" or reported_cost(row.get("cost")) is None
                for row in self.rows.values()
            ):
                raise RuntimeError(
                    "Unknown billing: reconcile pending or unknown ledger entries before dispatch"
                )
            if not math.isfinite(amount) or amount <= 0:
                raise ValueError("Invalid reservation")
            if self.total() + amount > self.cap + 1e-9:
                raise RuntimeError(
                    "Approved total budget has insufficient unreserved funds"
                )
            credits = self.transport("credits")["data"]
            key_info = self.transport("auth/key")["data"]
            available = credits["total_credits"] - credits["total_usage"]
            allowance = key_info.get("limit_remaining")
            if allowance is not None:
                available = min(available, allowance)
            if available < amount + 0.10:
                raise RuntimeError(
                    "OpenRouter credits insufficient for another reserved request"
                )
            self.rows[key] = {
                "reserved": amount,
                "cost": None,
                "state": "pending",
            }
            save(self.root / "ledger.json", self.rows)

    def settle(self, key, cost):
        with self.lock:
            cost = reported_cost(cost)
            self.rows[key].update(
                cost=cost, state="settled" if cost is not None else "unknown"
            )
            save(self.root / "ledger.json", self.rows)


class OpenRouterPythonModel:
    def __init__(
        self,
        *,
        config: ModelConfig,
        request_prefix: str,
        folder,
        budget,
        catalog_entry,
        start_turn=0,
        transport=None,
    ):
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", request_prefix):
            raise ValueError(
                "Use a safe request prefix of 1..128 letters, digits, _ or -"
            )
        self.config = config
        self.request_prefix = request_prefix
        self.folder = Path(folder)
        self.budget, self.info = budget, catalog_entry
        self.turn = start_turn
        self.transport = transport or api

    def __call__(self, prompt, audio, limit):
        key = f"{self.request_prefix}-{self.turn:02d}"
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
        if self.config.provider is not None:
            provider["only"] = [self.config.provider]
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
            model=self.config.model_id,
            input=[dict(role="user", content=content)],
            max_output_tokens=limit,
            reasoning={"effort": self.config.reasoning_effort},
            provider=provider,
            store=False,
        )
        self.budget.reserve(key, reservation)
        record: dict = dict(
            id=key,
            model=self.config.model_id,
            config=self.config.model_dump(),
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

        def check_receipt(record):
            if record["cost"] is not None or not record.get("generation"):
                return
            try:
                receipt = self.transport(
                    "generation?id=" + urllib.parse.quote(record["generation"])
                )["data"]
                record["cost"] = reported_cost(receipt.get("total_cost"))
            except Exception as exc:
                record["receipt_error"] = redact(str(exc))[:700]

        try:
            try:
                response = self.transport(
                    "responses",
                    body,
                    progress=progress,
                    response_path=path.with_suffix(".response"),
                )
                usage = dict(response.get("usage") or {})
                cost = reported_cost(usage.get("cost"))
                if "cost" in usage:
                    usage["cost"] = cost
                record.update(
                    generation=response.get("id") or record.get("generation"),
                    response_status=response.get("status"),
                    usage=usage,
                    actual_model=response.get("model"),
                    cost=cost,
                )
                reply = "".join(
                    item.get("text", "")
                    for output in response.get("output", [])
                    if output.get("type") == "message"
                    for item in output.get("content", [])
                    if item.get("type") == "output_text"
                )
                record["reply"] = reply
            except urllib.error.HTTPError as exc:
                record.update(
                    state="rejected",
                    http=exc.code,
                    error=redact(exc.read(4096).decode(errors="replace")),
                )
                if not record.get("generation") and exc.code in (
                    400,
                    401,
                    402,
                    403,
                    404,
                    422,
                    429,
                ):
                    record["cost"] = 0.0
                check_receipt(record)
                raise RuntimeError(
                    f"OpenRouter rejected request: HTTP {exc.code}"
                ) from None
            except KeyboardInterrupt:
                raise
            except BaseException:
                check_receipt(record)
                raise
            else:
                check_receipt(record)
                if record["cost"] is None:
                    raise RuntimeError(
                        "Provider omitted billing; pause for reconciliation"
                    )
                # Incomplete responses are retained and charged, but never executed.
                record["state"] = "completed"
                return (reply if response.get("status") == "completed" else ""), key
        except KeyboardInterrupt:
            record.update(state="cancelled", error="Cancelled by user")
            raise
        except BaseException as exc:
            if record["state"] != "rejected":
                record.update(state="failed", error=redact(str(exc)))
            raise
        finally:
            record["seconds"] = time.monotonic() - started
            save(path, record)
            self.budget.settle(key, record["cost"])
