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

"""Forge agent loop — chat ↔ tool-call orchestration on top of
``dimos.forge.codex.runtime.run_codex_turn``.

Conversation state is a single ``input_items`` list in Responses-API
format. In-memory only — dies with the REPL session (per Decision Q3).

The loop yields strings (the CLI prints them verbatim). Live text
deltas are written directly to stdout via the ``on_text_delta``
callback; the generator only emits between-turn structure (tool-call
arrows, tool-result previews, a trailing newline).
"""

from __future__ import annotations

from collections.abc import Iterator
import json
import sys
from typing import Any

from dimos.forge.codex.oauth import CodexAuthError
from dimos.forge.codex.runtime import CodexContext, run_codex_turn
from dimos.forge.display import KawaiiSpinner, get_tool_emoji
from dimos.forge.feedback import ToolStreamSubscriber
from dimos.forge.system_prompt import SYSTEM_PROMPT
from dimos.forge.tools import TOOLS, TOOLS_BY_NAME, ToolSpec

_MAX_TOOL_ITERATIONS = 20
_TOOL_RESULT_PREVIEW_CHARS = 200


def _tool_defs_for_codex() -> list[dict]:
    """Return tool schemas in the shape ``codex_responses_adapter._preflight``
    expects: ``{type: "function", name, description, parameters, strict}``.
    """
    out = []
    for t in TOOLS:
        out.append(
            {
                "type": "function",
                "name": t["name"],
                "description": t["description"],
                "parameters": t["parameters"],
                "strict": False,
            }
        )
    return out


def _preview(text: str, limit: int = _TOOL_RESULT_PREVIEW_CHARS) -> str:
    text = text.replace("\n", " ").strip()
    if len(text) <= limit:
        return text
    return text[:limit] + f"… ({len(text) - limit} more chars)"


def _format_args(arguments: str) -> str:
    """Render JSON arg blob for inline display."""
    try:
        obj = json.loads(arguments)
        if not isinstance(obj, dict):
            return _preview(arguments, 80)
        if not obj:
            return ""
        parts = []
        for k, v in obj.items():
            sv = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)
            parts.append(f"{k}={_preview(str(sv), 60)}")
        return ", ".join(parts)
    except Exception:
        return _preview(arguments, 80)


class ForgeAgent:
    """Stateful chat loop. One instance per REPL session."""

    def __init__(self) -> None:
        self.input_items: list[dict] = []
        self.tools = _tool_defs_for_codex()
        self.system_prompt = SYSTEM_PROMPT
        # Mirrors McpClient's tool_stream subscription (mcp_client.py:204-209)
        # — same notifications, delivered over MCP SSE instead of LCM so we
        # can consume them from this sibling process.
        self.feedback = ToolStreamSubscriber()
        self.feedback.start()

    def shutdown(self) -> None:
        self.feedback.stop()

    def _drain_feedback(self) -> None:
        for line in self.feedback.drain():
            self.input_items.append({"role": "user", "content": line})

    # ------------------------------------------------------------------ turn

    def turn(self, user_text: str) -> Iterator[str]:
        """Run one operator turn: append the user message, run codex,
        dispatch any tool calls, loop until the model emits a plain
        assistant message with no tool calls. Yields rendered between-turn
        structure; streamed assistant text is written directly to stdout.
        """
        self._drain_feedback()
        self.input_items.append({"role": "user", "content": user_text})

        for _ in range(_MAX_TOOL_ITERATIONS):
            self._drain_feedback()
            spinner = KawaiiSpinner("thinking", spinner_type="dots")
            stopped: list[bool] = [False]

            def _stop_spinner(
                spinner: KawaiiSpinner = spinner, stopped: list[bool] = stopped
            ) -> None:
                if not stopped[0]:
                    spinner.stop()
                    stopped[0] = True

            ctx = CodexContext(
                on_text_delta=lambda t: (_stop_spinner(), _stdout_writer(t)),
            )
            spinner.start()
            try:
                msg, finish = run_codex_turn(
                    input_items=self.input_items,
                    tools=self.tools,
                    instructions=self.system_prompt,
                    ctx=ctx,
                    on_first_delta=_stop_spinner,
                )
            except CodexAuthError as exc:
                _stop_spinner()
                yield (
                    f"\n[forge] codex auth error: {exc}\n"
                    "Run `dimos forge auth` to re-authenticate.\n"
                )
                return
            except KeyboardInterrupt:
                _stop_spinner()
                yield "\n[forge] interrupted.\n"
                return
            finally:
                _stop_spinner()

            self._append_assistant(msg)

            if not msg.tool_calls:
                yield "\n"
                return

            for tc in msg.tool_calls:
                name = tc.function.name
                args = tc.function.arguments
                emoji = get_tool_emoji(name, default="⚡")
                yield f"\n  {emoji} {name}({_format_args(args)})\n"
                tool_spinner = KawaiiSpinner(name, spinner_type="dots")
                tool_spinner.start()
                try:
                    result = self._dispatch_tool(name, args)
                finally:
                    tool_spinner.stop()
                self.input_items.append(
                    {
                        "type": "function_call_output",
                        "call_id": tc.call_id,
                        "output": result,
                    }
                )
                yield f"  ← {_preview(result)}\n"

        yield (f"\n[forge] hit tool-iteration cap ({_MAX_TOOL_ITERATIONS}). Stopping.\n")

    # -------------------------------------------------------- internal helpers

    def _append_assistant(self, msg: Any) -> None:
        """Append the assistant's reasoning + message + function_call
        items back into ``input_items`` so the next turn has full
        continuity. Multi-turn reasoning continuity requires replaying
        the ``encrypted_content`` blobs the backend handed us.
        """
        # Reasoning items first (preserve chain-of-thought across tool turns)
        for r in msg.codex_reasoning_items or []:
            self.input_items.append(dict(r))

        # Then the assistant message items (visible text)
        if msg.codex_message_items:
            for m in msg.codex_message_items:
                self.input_items.append(dict(m))
        elif msg.content:
            # Fallback if the adapter didn't surface raw items
            self.input_items.append(
                {
                    "type": "message",
                    "role": "assistant",
                    "status": "completed",
                    "content": [{"type": "output_text", "text": msg.content}],
                }
            )

        # Finally the function_call items, one per tool call
        for tc in msg.tool_calls:
            self.input_items.append(
                {
                    "type": "function_call",
                    "call_id": tc.call_id,
                    "name": tc.function.name,
                    "arguments": tc.function.arguments,
                }
            )

    def _dispatch_tool(self, name: str, raw_args: str) -> str:
        spec: ToolSpec | None = TOOLS_BY_NAME.get(name)
        if spec is None:
            return f"error: unknown tool {name!r}"

        try:
            args = json.loads(raw_args) if raw_args.strip() else {}
        except json.JSONDecodeError as exc:
            return f"error: tool arguments not valid JSON: {exc}"
        if not isinstance(args, dict):
            return "error: tool arguments must be a JSON object"

        try:
            result = spec["call"](**args)
        except TypeError as exc:
            return f"error: bad tool arguments: {exc}"
        except Exception as exc:
            return f"error: tool raised: {type(exc).__name__}: {exc}"

        return str(result) if not isinstance(result, str) else result


def _stdout_writer(text: str) -> None:
    sys.stdout.write(text)
    sys.stdout.flush()


__all__ = ["ForgeAgent"]
