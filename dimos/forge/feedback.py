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

"""Tool-stream feedback from the running dimos process.

Mirrors ``dimos.agents.mcp.mcp_client.McpClient``'s LCM-based tool-stream
subscription (``mcp_client.py:118-131, 204-209``) — but over the MCP
server's ``GET /mcp`` SSE endpoint, so it works from a sibling process
(and across hosts).

Each tool-stream frame (``notifications/message`` or
``notifications/progress``) is formatted ``[tool:<name>] <text>`` and
queued. The forge agent drains the queue between LLM turns.
"""

from __future__ import annotations

import json
from queue import Empty, Queue
import threading
import time
from typing import Any

import requests

from dimos.agents.mcp.mcp_adapter import McpAdapter
from dimos.agents.mcp.tool_stream import (
    NOTIFICATIONS_MESSAGE_METHOD,
    NOTIFICATIONS_PROGRESS_METHOD,
)

_RECONNECT_DELAY_S = 2.0
_CONNECT_TIMEOUT_S = 5.0


def _format_frame(msg: dict[str, Any]) -> str | None:
    """Same logic as McpClient._on_tool_stream_message."""
    method = msg.get("method")
    params = msg.get("params") or {}
    if method == NOTIFICATIONS_PROGRESS_METHOD:
        text = params.get("message") or ""
        tool_name = (params.get("_meta") or {}).get("tool_name") or "tool"
    elif method == NOTIFICATIONS_MESSAGE_METHOD:
        text = params.get("data") or ""
        tool_name = params.get("logger") or "tool"
    else:
        return None
    if not text:
        return None
    return f"[tool:{tool_name}] {text}"


class ToolStreamSubscriber:
    """Background SSE subscriber on the MCP server's notification channel.

    Auto-reconnects when dimos is down or restarts. Safe to start before
    dimos is running — it will silently retry until the server appears.
    """

    def __init__(self, url: str | None = None) -> None:
        self._url = url or McpAdapter().url
        self._queue: Queue[str] = Queue()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._response: requests.Response | None = None

    def start(self) -> None:
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self._run, name="forge-tool-stream", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        resp = self._response
        if resp is not None:
            # Unblock iter_lines by tearing down the streaming connection.
            try:
                resp.close()
            except Exception:
                pass
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None

    def drain(self) -> list[str]:
        """Pop every queued message; return [] when there's nothing pending."""
        out: list[str] = []
        while True:
            try:
                out.append(self._queue.get_nowait())
            except Empty:
                return out

    # ---------------------------------------------------------------- internal

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self._consume_one_session()
            except Exception:
                # Connection refused, server restart, etc. — back off and retry.
                pass
            if self._stop.is_set():
                return
            time.sleep(_RECONNECT_DELAY_S)

    def _consume_one_session(self) -> None:
        with requests.get(
            self._url,
            headers={"Accept": "text/event-stream"},
            stream=True,
            timeout=(_CONNECT_TIMEOUT_S, None),
        ) as resp:
            self._response = resp
            resp.raise_for_status()
            data_lines: list[str] = []
            for line in resp.iter_lines(decode_unicode=True):
                if self._stop.is_set():
                    return
                if line is None:
                    continue
                if line == "":
                    if data_lines:
                        self._dispatch("\n".join(data_lines))
                        data_lines.clear()
                    continue
                if line.startswith(":"):
                    # SSE comment (": connected", ": keepalive").
                    continue
                if line.startswith("data:"):
                    data_lines.append(line[5:].lstrip())
                # event:/id:/retry: are intentionally ignored.

    def _dispatch(self, payload: str) -> None:
        try:
            msg = json.loads(payload)
        except json.JSONDecodeError:
            return
        formatted = _format_frame(msg)
        if formatted is not None:
            self._queue.put(formatted)


__all__ = ["ToolStreamSubscriber"]
