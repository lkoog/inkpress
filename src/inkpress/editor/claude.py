"""Talking to Claude: one select call, then one summary request per story.

Two modes:
- "batch" (default for the 05:00 run): Message Batches API, half price, done within
  minutes usually; we wait at most `batch_timeout` and then give up (Rohfassung instead).
- "sync": normal calls, for trying things out on the Mac.

Every call uses structured outputs (a JSON schema), so the answer is always parseable JSON.
"""

from __future__ import annotations

import json
import os
import subprocess
import time
from dataclasses import dataclass, field

import anthropic
from anthropic.types.message_create_params import MessageCreateParamsNonStreaming
from anthropic.types.messages.batch_create_params import Request

MODEL = "claude-opus-5-5"
KEYCHAIN_SERVICE = "inkpress-anthropic-key"

# USD per million tokens (input, output) for cost logging; batch = half of this.
# Source: Anthropic pricing, checked 2026-12-09. Thinking tokens count as output.
PRICES = {
    "claude-opus-5-5": (4.00, 20.00),
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-haiku-5-5": (0.10, 0.50),
}


def api_key() -> str:
    """ANTHROPIC_API_KEY if set (the Pi add-on sets it from its options), else the Mac Keychain."""
    key = os.environ.get("ANTHROPIC_API_KEY")
    if key:
        return key
    try:
        out = subprocess.run(["security", "find-generic-password", "-s", KEYCHAIN_SERVICE, "-w"],
                             capture_output=True, text=True, timeout=10)
        if out.returncode == 0 and out.stdout.strip():
            return out.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        pass
    raise RuntimeError(f"No API key: set ANTHROPIC_API_KEY or store it in the Keychain as '{KEYCHAIN_SERVICE}'.")


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    calls: list = field(default_factory=list)

    def add(self, name: str, model: str, usage, batch: bool) -> None:
        inp = (usage.input_tokens or 0) + (getattr(usage, "cache_creation_input_tokens", 0) or 0) \
              + (getattr(usage, "cache_read_input_tokens", 0) or 0)
        out = usage.output_tokens or 0
        p_in, p_out = PRICES.get(model, PRICES[MODEL])
        cost = (inp * p_in + out * p_out) / 1e6 * (0.5 if batch else 1.0)
        self.input_tokens += inp
        self.output_tokens += out
        self.cost_usd += cost
        self.calls.append({"call": name, "in": inp, "out": out, "usd": round(cost, 4), "batch": batch})


class EditorError(RuntimeError):
    pass


def _text(msg) -> str:
    if msg.stop_reason == "refusal":
        raise EditorError(f"refused ({getattr(msg.stop_details, 'category', None)})")
    if msg.stop_reason == "max_tokens":
        raise EditorError("answer cut off at max_tokens")
    return next(b.text for b in msg.content if b.type == "text")


def _params(prompt: str, schema: dict, model: str, effort: str, max_tokens: int) -> dict:
    return {
        "model": model,
        "max_tokens": max_tokens,
        "thinking": {"type": "adaptive"},
        "output_config": {"effort": effort, "format": {"type": "json_schema", "schema": schema}},
        "messages": [{"role": "user", "content": prompt}],
    }


class ClaudeBackend:
    def __init__(self, model: str = MODEL, mode: str = "batch", batch_timeout: int = 5400, log=print,
                 summary_model: str | None = None):
        self.client = anthropic.Anthropic(api_key=api_key())
        self.model, self.mode, self.batch_timeout, self.log = model, mode, batch_timeout, log
        # picking stories needs judgement (main model); summaries are faithful condensing and
        # may run on a cheaper model
        self.summary_model = summary_model or model
        self.usage = Usage()

    # one request ------------------------------------------------------------
    def ask(self, name: str, prompt: str, schema: dict, effort: str = "medium", max_tokens: int = 16000,
            model: str | None = None) -> dict:
        model = model or self.model
        if self.mode == "batch":
            return self.ask_many({name: (prompt, schema)}, effort, max_tokens, model)[name]
        try:
            # server-side fallback: if Opus declines for policy reasons, another model answers
            msg = self.client.beta.messages.create(
                betas=["server-side-fallback-2026-07-01"], fallbacks="default",
                **_params(prompt, schema, model, effort, max_tokens))
        except anthropic.APIStatusError as e:
            raise EditorError(f"API error {e.status_code}: {e.message}") from e
        except anthropic.APIConnectionError as e:
            raise EditorError(f"network error: {e}") from e
        self.usage.add(name, msg.model, msg.usage, batch=False)
        return json.loads(_text(msg))

    # many requests (one per story) --------------------------------------------
    def ask_many(self, reqs: dict[str, tuple[str, dict]], effort: str = "medium",
                 max_tokens: int = 16000, model: str | None = None) -> dict[str, dict | Exception]:
        model = model or self.model
        if self.mode == "sync":
            out: dict[str, dict | Exception] = {}
            for name, (prompt, schema) in reqs.items():
                try:
                    out[name] = self.ask(name, prompt, schema, effort, max_tokens, model)
                except (EditorError, json.JSONDecodeError) as e:
                    out[name] = e
            return out
        try:
            batch = self.client.messages.batches.create(requests=[
                Request(custom_id=name, params=MessageCreateParamsNonStreaming(
                    **_params(prompt, schema, model, effort, max_tokens)))
                for name, (prompt, schema) in reqs.items()
            ])
            start = time.monotonic()
            while batch.processing_status != "ended":
                if time.monotonic() - start > self.batch_timeout:
                    self.client.messages.batches.cancel(batch.id)
                    raise EditorError(f"batch {batch.id} not done after {self.batch_timeout}s")
                time.sleep(20)
                batch = self.client.messages.batches.retrieve(batch.id)
            self.log(f"  batch {batch.id}: {batch.request_counts.succeeded} ok, {batch.request_counts.errored} errors")
            out = {}
            for r in self.client.messages.batches.results(batch.id):  # any order: key by custom_id
                if r.result.type == "succeeded":
                    self.usage.add(r.custom_id, r.result.message.model, r.result.message.usage, batch=True)
                    try:
                        out[r.custom_id] = json.loads(_text(r.result.message))
                    except (EditorError, json.JSONDecodeError) as e:
                        out[r.custom_id] = e
                else:
                    out[r.custom_id] = EditorError(f"batch result {r.result.type}")
            return out
        except anthropic.APIStatusError as e:
            raise EditorError(f"API error {e.status_code}: {e.message}") from e
        except anthropic.APIConnectionError as e:
            raise EditorError(f"network error: {e}") from e
