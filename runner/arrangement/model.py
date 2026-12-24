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

from runner.arrangement.errors import IncompleteModelResponse
from runner.arrangement.schemas import (
    IncompleteResponseDetails,
    MaxPrice,
    ModelConfig,
    ProviderRule,
    RequestReceipt,
    RequestUsage,
)
from runner.arranger import digest, save
from runner.enums import ProviderDataCollection, RequestState
from runner.tracing import redact


class ProviderRejected(RuntimeError):
    def __init__(self, status_code: int):
        self.status_code = status_code
        super().__init__(f"OpenRouter rejected request: HTTP {status_code}")


def api(path, body=None, *, progress=None, response_path=None, timeout=None):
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
        request, timeout=timeout or (1800 if body is not None else 30)
    ) as response:
        if progress is not None:
            progress(response.headers.get("X-Generation-Id"))
        raw = bytearray()
        deadline = time.monotonic() + (timeout or 1800)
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


class RequestNotDispatched(RuntimeError):
    pass


def reported_cost(value):
    # A malformed or missing provider charge is unresolved, never free.
    if type(value) in (int, float):
        try:
            if math.isfinite(value) and value >= 0:
                return value
        except OverflowError:
            pass
    return None


def _save_receipt(path: Path, receipt: RequestReceipt) -> None:
    # Retain the complete model config, but never invent absent usage fields.
    document = receipt.model_dump(mode="json", exclude_unset=True)
    document["config"] = receipt.config.model_dump(mode="json")
    save(path, document)


class Budget:
    def __init__(self, root, cap, *, transport=None):
        if cap is not None and (not math.isfinite(cap) or cap <= 0):
            raise ValueError("Use a positive finite budget")
        self.root, self.cap = Path(root), cap
        self.transport = transport or api
        self.lock = threading.Lock()
        file = self.root / "ledger.json"
        self.rows = json.loads(file.read_text()) if file.exists() else {}

    def total(self):
        if any(
            row.get("cost") is None and "reserved" not in row
            for row in self.rows.values()
        ):
            raise RuntimeError("Unknown billing: reconcile unresolved requests")
        return sum(
            row["cost"] if row.get("cost") is not None else row["reserved"]
            for row in self.rows.values()
        )

    def _check_request(self, key):
        if key in self.rows:
            raise ValueError("Attempt already dispatched; use a new explicit attempt")
        if any(
            row.get("state") != "settled" or reported_cost(row.get("cost")) is None
            for row in self.rows.values()
        ):
            raise RuntimeError(
                "Unknown billing: reconcile pending or unknown ledger entries before dispatch"
            )

    def begin(self, key):
        with self.lock:
            if self.cap is not None:
                raise ValueError("Capped requests require a reservation")
            self._check_request(key)
            self.rows[key] = {"cost": None, "state": "pending"}
            save(self.root / "ledger.json", self.rows)

    def reserve(self, key, amount):
        with self.lock:
            if self.cap is None:
                raise ValueError("Uncapped requests do not use reservations")
            self._check_request(key)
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
        allowed_providers: list[str] | None = None,
        ignored_providers: list[str] | None = None,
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
        self.allowed_providers = allowed_providers
        self.ignored_providers = ignored_providers

    def _lookup_billing(self, receipt: RequestReceipt) -> None:
        if receipt.cost is not None or not receipt.generation:
            return
        try:
            billing = self.transport(
                "generation?id=" + urllib.parse.quote(receipt.generation)
            )["data"]
            receipt.cost = reported_cost(billing.get("total_cost"))
        except Exception as exc:
            receipt.receipt_error = redact(str(exc))[:700]

    def __call__(self, prompt, audio, limit):
        key = f"{self.request_prefix}-{self.turn:02d}"
        self.turn += 1
        prices = self.info["pricing"]
        prompt_rate = max(float(prices["prompt"]), float(prices.get("audio", 0)))
        completion_rate = float(prices["completion"])
        provider = ProviderRule(
            require_parameters=True,
            allow_fallbacks=False,
            data_collection=ProviderDataCollection.DENY,
            max_price=MaxPrice(
                prompt=prompt_rate * 1e6 * 1.12,
                completion=completion_rate * 1e6 * 1.12,
                request=0,
            ),
            only=self.allowed_providers
            if self.allowed_providers is not None
            else [self.config.provider]
            if self.config.provider is not None
            else None,
            ignore=self.ignored_providers,
        )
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
            provider=provider.model_dump(mode="json"),
            store=False,
        )
        if self.config.reasoning_effort is not None:
            body["reasoning"] = {"effort": self.config.reasoning_effort}
        receipt = RequestReceipt(
            id=key,
            model=self.config.model_id,
            config=self.config,
            prompt=prompt,
            audio_sha256=digest(audio) if audio else None,
            provider_rule=provider,
            max_output_tokens=limit,
            state=RequestState.PENDING,
            cost=None,
        )
        if self.budget.cap is None:
            self.budget.begin(key)
        else:
            reservation = 0.01 + 1.2 * (
                (len(prompt.encode()) + (25000 if audio else 2048)) * prompt_rate
                + limit * completion_rate
            )
            self.budget.reserve(key, reservation)
        path = self.folder / "requests" / (key + ".json")

        _save_receipt(path, receipt)
        started = time.monotonic()

        def progress(generation):
            if generation:
                receipt.generation = generation
                _save_receipt(path, receipt)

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
                # Record known billing before validating optional provider metadata.
                receipt.cost = cost
                receipt.generation = response.get("id") or receipt.generation
                receipt.response_status = response.get("status")
                if response.get("incomplete_details") is not None:
                    receipt.incomplete_details = (
                        IncompleteResponseDetails.model_validate(
                            response["incomplete_details"]
                        )
                    )
                receipt.usage = RequestUsage.model_validate(usage)
                receipt.actual_model = response.get("model")
                reply = "".join(
                    item.get("text", "")
                    for output in response.get("output", [])
                    if output.get("type") == "message"
                    for item in output.get("content", [])
                    if item.get("type") == "output_text"
                )
                receipt.reply = reply
            except RequestNotDispatched:
                receipt.state = RequestState.CANCELLED
                receipt.cost = 0.0
                receipt.error = "Cancelled before provider dispatch"
                raise
            except urllib.error.HTTPError as exc:
                receipt.state = RequestState.REJECTED
                receipt.http = exc.code
                receipt.error = redact(exc.read(4096).decode(errors="replace"))
                if not receipt.generation and exc.code in (
                    400,
                    401,
                    402,
                    403,
                    404,
                    422,
                    429,
                ):
                    receipt.cost = 0.0
                self._lookup_billing(receipt)
                raise ProviderRejected(exc.code) from None
            except KeyboardInterrupt:
                raise
            except BaseException:
                self._lookup_billing(receipt)
                raise
            else:
                self._lookup_billing(receipt)
                if receipt.cost is None:
                    raise RuntimeError(
                        "Provider omitted billing; pause for reconciliation"
                    )
                # Incomplete responses are retained and charged, but never executed.
                receipt.state = RequestState.COMPLETED
                if receipt.response_status != "completed":
                    raise IncompleteModelResponse(
                        key,
                        receipt.response_status,
                        receipt.incomplete_details.reason
                        if receipt.incomplete_details is not None
                        else None,
                    )
                return reply, key
        except IncompleteModelResponse:
            raise
        except KeyboardInterrupt:
            receipt.state = RequestState.CANCELLED
            receipt.error = "Cancelled by user"
            raise
        except BaseException as exc:
            if receipt.state not in (RequestState.REJECTED, RequestState.CANCELLED):
                receipt.state = RequestState.FAILED
                receipt.error = redact(str(exc))
            raise
        finally:
            receipt.seconds = time.monotonic() - started
            _save_receipt(path, receipt)
            self.budget.settle(key, receipt.cost)
