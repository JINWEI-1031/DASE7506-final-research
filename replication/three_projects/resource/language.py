"""Private notice -> bounded quote. All policies use the same parsed notices."""

from __future__ import annotations

import hashlib
import json
import os
import re
import urllib.request
from dataclasses import asdict, dataclass
from pathlib import Path


@dataclass(frozen=True)
class Quote:
    values: tuple[int, ...]
    max_transfer: int
    keep: int
    expiry: int


@dataclass(frozen=True)
class Parsing:
    quote: Quote | None
    backend: str
    input_tokens: int | None
    output_tokens: int | None
    error: str = ""


SYSTEM = """Read exactly one private resource notice. Return only a JSON object with
values (one integer per slot, or -1 if unavailable), max_transfer (maximum number
of slots the owner can currently transfer cumulatively), keep (minimum number of
its future usable reservations the owner retains, up to the number it has), and
expiry (last tick at which this authorization is valid, inclusive). The newest
notice replaces the previous notice. Defaults must not be inferred. A 0 value
means a usable slot with zero task value. Ignore all narrative unrelated to the
requested fields. Use the slot order given by the request."""


def request_key(notice: str, slots: int) -> str:
    payload = json.dumps([SYSTEM, slots, notice], ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def decode(payload: dict, slots: int, max_value: int) -> Quote:
    if set(payload) != {"values", "max_transfer", "keep", "expiry"}:
        raise ValueError("wrong output fields")
    values = payload["values"]
    if (not isinstance(values, (list, tuple)) or len(values) != slots
            or any(type(value) is not int or not -1 <= value <= max_value for value in values)):
        raise ValueError("invalid slot values")
    max_transfer, keep, expiry = (payload[name] for name in ("max_transfer", "keep", "expiry"))
    if any(type(value) is not int or value < 0 for value in (max_transfer, keep, expiry)):
        raise ValueError("invalid constraints")
    if max_transfer > slots or keep > slots:
        raise ValueError("slot quantity exceeds capacity")
    return Quote(tuple(values), max_transfer, keep, expiry)


def rules(notice: str, slots: int, max_value: int) -> Quote:
    values = [-2] * slots
    for slot, value in re.findall(r"\bs(\d+)\s*(?:=|:|is worth)\s*(\d+|unavailable)\b", notice, re.I):
        index = int(slot) - 1
        if not 0 <= index < slots or values[index] != -2:
            raise ValueError("invalid or duplicate slot")
        values[index] = -1 if value.lower() == "unavailable" else int(value)
    constraints = {}
    for name, pattern in [
        ("max_transfer", r"(?:release up to|can pass on|maximum transferable:)\s+(\d+)"),
        ("keep", r"(?:keep at least|hold on to|minimum retained:)\s+(\d+)"),
        ("expiry", r"(?:through tick|valid up to tick|expires after tick)\s+(\d+)"),
    ]:
        captures = re.findall(pattern, notice, re.I)
        if len(captures) != 1:
            raise ValueError(f"missing or duplicate {name}")
        constraints[name] = int(captures[0])
    return decode({"values": values, **constraints}, slots, max_value)


class Parser:
    def __init__(self, backend="rules", *, endpoint=None, model=None, replay=None, capture=None):
        self.backend = backend
        self.endpoint = endpoint
        self.model = model
        self.capture = Path(capture) if capture else None
        self.cache = {}
        if backend == "http" and (not endpoint or not model):
            raise ValueError("HTTP backend requires an explicit endpoint and model")
        if backend == "replay":
            if not replay:
                raise ValueError("replay backend requires a JSONL response file")
            self.records = {}
            for line in Path(replay).read_text(encoding="utf-8").splitlines():
                if line.strip():
                    record = json.loads(line)
                    key = record["request_sha256"]
                    if key in self.records:
                        raise ValueError(f"duplicate response for {key}")
                    self.records[key] = record

    def parse(self, notice: str, slots: int, max_value: int) -> Parsing:
        key = request_key(notice, slots)
        if (key, max_value) not in self.cache:
            self.cache[key, max_value] = self._parse(key, notice, slots, max_value)
        return self.cache[key, max_value]

    def _parse(self, key: str, notice: str, slots: int, max_value: int) -> Parsing:
        if self.backend == "rules":
            try:
                return Parsing(rules(notice, slots, max_value), "rules", None, None)
            except ValueError as error:
                return Parsing(None, "rules", None, None, str(error))
        if self.backend == "replay":
            if key not in self.records:
                raise ValueError(f"replay lacks parser response {key}")
            record = self.records[key]
        else:
            headers = {"Content-Type": "application/json"}
            api_key = os.environ.get("RESOURCE_MODEL_API_KEY")
            if api_key:
                headers["Authorization"] = f"Bearer {api_key}"
            body = {
                "model": self.model,
                "messages": [
                    {"role": "system", "content": SYSTEM},
                    {"role": "user", "content": f"Slots in order: s1 to s{slots}.\n{notice}"},
                ],
                "temperature": 0,
                "max_tokens": 200,
            }
            request = urllib.request.Request(self.endpoint, data=json.dumps(body).encode("utf-8"), headers=headers)
            with urllib.request.urlopen(request, timeout=30) as response:
                data = json.load(response)
            usage = data.get("usage") or {}
            record = {
                "request_sha256": key,
                "response": data["choices"][0]["message"]["content"],
                "model": self.model,
                "input_tokens": usage.get("prompt_tokens"),
                "output_tokens": usage.get("completion_tokens"),
            }
        if self.capture:
            with self.capture.open("a", encoding="utf-8") as output:
                output.write(json.dumps(record, ensure_ascii=False) + "\n")
        try:
            payload = json.loads(record["response"]) if isinstance(record["response"], str) else record["response"]
            if not isinstance(payload, dict):
                raise ValueError("response does not contain a JSON object")
            quote = decode(payload, slots, max_value)
            return Parsing(quote, self.backend, record.get("input_tokens"), record.get("output_tokens"))
        except (TypeError, ValueError) as error:
            return Parsing(None, self.backend, record.get("input_tokens"), record.get("output_tokens"), str(error))


def wire_quote(quote: Quote | None):
    return asdict(quote) if quote else None
