# Copyright 2025-2026 Dimensional Inc.
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Codex / chatgpt.com Responses API streaming runtime.

Vendored from hermes-agent's ``agent/codex_runtime.py``. Adapted to:

* Drop ``run_codex_app_server_turn`` (the subprocess app-server path —
  we go straight to the streaming HTTP endpoint).
* Replace the ``agent: AIAgent`` first argument with a small
  ``CodexContext`` dataclass that carries the interrupt flag, the
  streamed-text accumulator, and three optional callback hooks
  (``on_text_delta``, ``on_reasoning_delta``, ``on_activity``).
* Inline ``_StreamEventError`` (originally lived in ``run_agent.py``).

Streaming-quirk handling, retry policy, prelude/postlude error recovery,
and the ``stream=True`` fallback are preserved verbatim — the comments
document real-world bugs hermes hit against the chatgpt.com backend,
and we want the same robustness.

Public surface:

* ``CodexContext`` — passed through ``run_codex_turn``.
* ``run_codex_turn(input_items, tools, instructions, model, ...)`` —
  high-level entry point: resolves OAuth, builds the OpenAI SDK client
  with the chatgpt.com base URL, runs one streamed turn, returns
  ``(assistant_message, finish_reason)`` from the responses adapter.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
import logging
import time
from types import SimpleNamespace
from typing import Any

import httpx

from dimos.forge.codex import oauth, responses_adapter as ra

logger = logging.getLogger(__name__)

DEFAULT_MODEL = "gpt-5.5"


# ---- Inlined exception (originally in run_agent.py) ------------------------


class _StreamEventError(Exception):
    """Raised when the stream emits a provider-side ``error`` SSE frame
    (e.g. xAI Grok subscription exhausted, codex-lb rate-limit). The
    fallback path uses this to surface the provider's real message
    instead of a generic RuntimeError. Verbatim from
    ``/tmp/hermes-agent/run_agent.py:288``.
    """

    def __init__(
        self,
        message: str,
        *,
        code: Any = None,
        param: Any = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.param = param


# ---- Context object (replaces ``agent`` first-arg) -------------------------


@dataclass
class CodexContext:
    """Thin replacement for the hermes ``AIAgent`` callbacks we depend on."""

    interrupt_flag: bool = False
    streamed_text: list[str] = field(default_factory=list)
    last_event_ts: float | None = None

    on_text_delta: Callable[[str], None] | None = None
    on_reasoning_delta: Callable[[str], None] | None = None
    on_activity: Callable[[str], None] | None = None

    def fire_text_delta(self, text: str) -> None:
        if self.on_text_delta is not None:
            try:
                self.on_text_delta(text)
            except Exception:
                logger.debug("on_text_delta raised", exc_info=True)

    def fire_reasoning_delta(self, text: str) -> None:
        if self.on_reasoning_delta is not None:
            try:
                self.on_reasoning_delta(text)
            except Exception:
                logger.debug("on_reasoning_delta raised", exc_info=True)

    def touch_activity(self, msg: str) -> None:
        if self.on_activity is not None:
            try:
                self.on_activity(msg)
            except Exception:
                logger.debug("on_activity raised", exc_info=True)


# ---- Streaming loop --------------------------------------------------------


def _run_stream(
    ctx: CodexContext,
    client: Any,
    api_kwargs: dict,
    on_first_delta: Callable[[], None] | None = None,
) -> Any:
    """Execute one streaming Responses API request and return the final
    response.

    Adapted from hermes ``codex_runtime.run_codex_stream`` +
    ``run_codex_create_stream_fallback`` (consolidated). Uses the raw
    ``responses.create(stream=True)`` event stream rather than the SDK's
    ``.stream()`` helper — the helper parses intermediate snapshots and
    crashes when the chatgpt.com backend sends ``response.created`` with
    ``output=None`` (OpenAI SDK ≥ 2.x).

    Streaming-quirk handling preserved verbatim from hermes:
      * Backfill empty terminal ``response.output`` from collected
        ``response.output_item.done`` events.
      * Synthesize output from accumulated text deltas if no items
        collected (the second-tier chatgpt.com backend behaviour).
      * Convert ``error`` SSE frames into ``_StreamEventError``.
    """
    max_stream_retries = 1
    has_tool_calls = False
    first_delta_fired = False
    ctx.streamed_text = []

    stream_kwargs = dict(api_kwargs)
    stream_kwargs["stream"] = True

    for attempt in range(max_stream_retries + 1):
        if ctx.interrupt_flag:
            raise InterruptedError("Interrupted before Codex stream retry")

        collected_output_items: list = []
        terminal_response = None

        try:
            stream = client.responses.create(**stream_kwargs)
        except (
            httpx.RemoteProtocolError,
            httpx.ReadTimeout,
            httpx.ConnectError,
            ConnectionError,
        ) as exc:
            if attempt < max_stream_retries:
                logger.debug(
                    "Codex stream open failed (attempt %s); retrying. error=%s",
                    attempt + 1,
                    exc,
                )
                continue
            raise

        try:
            for event in stream:
                ctx.last_event_ts = time.time()
                ctx.touch_activity("receiving stream response")
                if ctx.interrupt_flag:
                    break

                event_type = getattr(event, "type", None)
                if not event_type and isinstance(event, dict):
                    event_type = event.get("type")
                event_type = event_type or ""

                # Provider-side error frame — surface real message.
                if event_type == "error":
                    err_message = getattr(event, "message", None)
                    if not err_message and isinstance(event, dict):
                        err_message = event.get("message")
                    err_code = getattr(event, "code", None)
                    if not err_code and isinstance(event, dict):
                        err_code = event.get("code")
                    err_param = getattr(event, "param", None)
                    if not err_param and isinstance(event, dict):
                        err_param = event.get("param")
                    raise _StreamEventError(
                        (err_message or "stream emitted error event").strip(),
                        code=err_code,
                        param=err_param,
                    )

                # Text deltas — fire callbacks and accumulate.
                if "output_text.delta" in event_type or event_type == "response.output_text.delta":
                    delta_text = getattr(event, "delta", "")
                    if not delta_text and isinstance(event, dict):
                        delta_text = event.get("delta", "")
                    if delta_text:
                        ctx.streamed_text.append(delta_text)
                        if not has_tool_calls:
                            if not first_delta_fired:
                                first_delta_fired = True
                                if on_first_delta:
                                    try:
                                        on_first_delta()
                                    except Exception:
                                        pass
                            ctx.fire_text_delta(delta_text)
                elif "function_call" in event_type:
                    has_tool_calls = True
                elif "reasoning" in event_type and "delta" in event_type:
                    reasoning_text = getattr(event, "delta", "")
                    if reasoning_text:
                        ctx.fire_reasoning_delta(reasoning_text)
                elif event_type == "response.output_item.done":
                    done_item = getattr(event, "item", None)
                    if done_item is None and isinstance(event, dict):
                        done_item = event.get("item")
                    if done_item is not None:
                        collected_output_items.append(done_item)
                elif event_type in {
                    "response.completed",
                    "response.incomplete",
                    "response.failed",
                }:
                    terminal_response = getattr(event, "response", None)
                    if terminal_response is None and isinstance(event, dict):
                        terminal_response = event.get("response")

                    if event_type in {
                        "response.incomplete",
                        "response.failed",
                    }:
                        status = (
                            getattr(terminal_response, "status", None)
                            if terminal_response
                            else None
                        )
                        logger.warning(
                            "Codex stream terminal event %s (status=%s, streamed_chars=%d)",
                            event_type,
                            status,
                            sum(len(p) for p in ctx.streamed_text),
                        )
        finally:
            close_fn = getattr(stream, "close", None)
            if callable(close_fn):
                try:
                    close_fn()
                except Exception:
                    pass

        if terminal_response is None:
            if attempt < max_stream_retries:
                logger.debug(
                    "Codex stream closed without terminal event (attempt %s); retrying.",
                    attempt + 1,
                )
                continue
            raise RuntimeError("Codex stream closed without a terminal response.completed event.")

        # Backfill empty output from collected items / text deltas. The
        # chatgpt.com backend frequently returns ``output=None`` (not
        # ``[]``) on the terminal response object; treat both cases the
        # same.
        _out = getattr(terminal_response, "output", None)
        if _out is None or (isinstance(_out, list) and not _out):
            if collected_output_items:
                terminal_response.output = list(collected_output_items)
                logger.debug(
                    "Codex stream: backfilled %d output items from events",
                    len(collected_output_items),
                )
            elif ctx.streamed_text and not has_tool_calls:
                assembled = "".join(ctx.streamed_text)
                terminal_response.output = [
                    SimpleNamespace(
                        type="message",
                        role="assistant",
                        status="completed",
                        content=[SimpleNamespace(type="output_text", text=assembled)],
                    )
                ]
                logger.debug(
                    "Codex stream: synthesized output from %d text deltas",
                    len(ctx.streamed_text),
                )
            else:
                # Nothing collected and no text — still avoid downstream
                # ``TypeError: NoneType not iterable`` in the adapter by
                # ensuring ``output`` is at least an empty list.
                terminal_response.output = []

        return terminal_response

    raise RuntimeError("Codex stream exhausted retries without producing a response")


# ---- High-level entry point ------------------------------------------------


def _codex_cloudflare_headers(access_token: str) -> dict[str, str]:
    """Headers required to avoid Cloudflare 403s on
    chatgpt.com/backend-api/codex. Adapted from hermes
    ``agent/auxiliary_client.py:444``.

    The Cloudflare layer whitelists a small set of first-party originators
    (codex_cli_rs, codex_vscode, codex_sdk_ts, anything starting with
    Codex). Non-residential IPs that don't advertise an allowed originator
    get a 403. We pin ``originator: codex_cli_rs`` and inject
    ``ChatGPT-Account-ID`` (canonical casing) from the JWT's
    ``chatgpt_account_id`` claim.
    """
    import base64
    import json as _json

    headers = {
        "User-Agent": "codex_cli_rs/0.0.0 (Forge)",
        "originator": "codex_cli_rs",
    }
    if not isinstance(access_token, str) or not access_token.strip():
        return headers
    try:
        parts = access_token.split(".")
        if len(parts) < 2:
            return headers
        payload_b64 = parts[1] + "=" * (-len(parts[1]) % 4)
        claims = _json.loads(base64.urlsafe_b64decode(payload_b64))
        acct_id = claims.get("https://api.openai.com/auth", {}).get("chatgpt_account_id")
        if isinstance(acct_id, str) and acct_id:
            headers["ChatGPT-Account-ID"] = acct_id
    except Exception:
        pass
    return headers


def _build_client(creds: dict[str, str]) -> Any:
    from openai import OpenAI

    # The chatgpt.com backend uses an OAuth bearer token instead of an
    # API key (the SDK passes it as ``Authorization: Bearer`` either way)
    # and rejects requests without ``originator`` + ``User-Agent`` that
    # impersonate a first-party Codex client.
    return OpenAI(
        api_key=creds["access_token"],
        base_url=creds["base_url"],
        default_headers=_codex_cloudflare_headers(creds["access_token"]),
    )


def run_codex_turn(
    *,
    input_items: list[dict],
    tools: list[dict] | None,
    instructions: str,
    model: str = DEFAULT_MODEL,
    ctx: CodexContext | None = None,
    on_first_delta: Callable[[], None] | None = None,
    extra_kwargs: dict[str, Any] | None = None,
) -> tuple[Any, str]:
    """Drive one streamed turn against the chatgpt.com Codex backend.

    Returns the ``(assistant_message, finish_reason)`` tuple produced by
    ``responses_adapter._normalize_codex_response``.

    Parameters
    ----------
    input_items
        Responses-API ``input`` list — items shaped like
        ``{"type": "message", "role": "...", "content": [...]}``,
        ``{"type": "function_call", ...}``,
        ``{"type": "function_call_output", ...}``,
        ``{"type": "reasoning", ...}``.
    tools
        List of tool definitions in Responses-API shape:
        ``{"type": "function", "name": ..., "description": ..., "parameters": {...}}``.
    instructions
        System prompt.
    model
        Model name. Defaults to ``"gpt-5.5"``.
    ctx
        Optional context with callback hooks. A fresh one is created if
        ``None``.
    on_first_delta
        Optional callback invoked the first time the model emits text.
    extra_kwargs
        Passed through to ``responses.stream(...)`` after preflight
        validation (``reasoning``, ``temperature``, etc.).
    """
    ctx = ctx or CodexContext()
    creds = oauth.resolve_credentials()
    client = _build_client(creds)

    api_kwargs: dict[str, Any] = {
        "model": model,
        "instructions": instructions,
        "input": input_items,
        "store": False,
    }
    if tools:
        api_kwargs["tools"] = tools
    if extra_kwargs:
        api_kwargs.update(extra_kwargs)

    api_kwargs = ra._preflight_codex_api_kwargs(api_kwargs, allow_stream=True)

    response = _run_stream(ctx, client, api_kwargs, on_first_delta=on_first_delta)
    return ra._normalize_codex_response(response)


__all__ = [
    "DEFAULT_MODEL",
    "CodexContext",
    "_StreamEventError",
    "run_codex_turn",
]
