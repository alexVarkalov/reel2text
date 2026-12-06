"""Thin wrapper over the Anthropic SDK: one JSON-schema request, refusal handling, cost tracking."""

from __future__ import annotations

import json
from typing import Any

# USD per 1M tokens (input, output). Used only for the cost estimate printed per reel.
PRICES = {
    "claude-opus-5-5": (4.0, 20.0),
    "claude-sonnet-5-5": (2.0, 10.0),
    "claude-haiku-5-5": (0.10, 0.50),
}

_client: Any = None
spent_usd = 0.0  # running total for the batch summary


def ask_json(
    model: str,
    system: str,
    content: list[dict[str, Any]],
    schema: dict[str, Any],
    label: str,
    effort: str = "medium",
) -> dict[str, Any]:
    """Send one user turn, get a JSON object matching `schema` back."""
    global _client, spent_usd
    import anthropic

    if _client is None:
        _client = anthropic.Anthropic()  # ANTHROPIC_API_KEY or `ant auth login` profile

    kwargs: dict[str, Any] = {}
    if "haiku" not in model:  # Haiku has no server-side fallback
        # On a safety decline, re-run on Anthropic's recommended fallback model instead of failing.
        kwargs = {"betas": ["server-side-fallback-2026-07-01"], "fallbacks": "default"}
    resp = _client.beta.messages.create(
        model=model,
        max_tokens=16000,
        system=system,
        messages=[{"role": "user", "content": content}],
        output_config={"effort": effort, "format": {"type": "json_schema", "schema": schema}},
        **kwargs,
    )
    if resp.stop_reason == "refusal":
        raise RuntimeError(f"Claude declined the {label} request")
    if resp.stop_reason == "max_tokens":
        raise RuntimeError(f"Claude {label} response truncated (max_tokens)")

    u = resp.usage
    p_in, p_out = PRICES.get(model, (0.0, 0.0))
    cost = (u.input_tokens * p_in + u.output_tokens * p_out) / 1e6
    spent_usd += cost
    print(f"  claude {label}: {u.input_tokens} in / {u.output_tokens} out tokens, ~${cost:.3f}", flush=True)
    return json.loads(next(b.text for b in resp.content if b.type == "text"))
