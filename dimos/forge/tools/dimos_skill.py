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

"""Forge → dimos MCP bridge.

Thin wrappers over ``dimos.agents.mcp.mcp_adapter.McpAdapter``. The only
value-add over calling the adapter directly is converting connection
errors into LLM-readable strings so the loop doesn't crash when dimos is
down.
"""

from __future__ import annotations

from typing import Any

import requests

from dimos.agents.mcp.mcp_adapter import McpAdapter, McpError

_NOT_RUNNING = (
    "dimos is not running (MCP server unreachable on localhost:9990). "
    "Call dimos_lifecycle_start before invoking skills."
)


def list_skills() -> str:
    try:
        tools = McpAdapter().list_tools()
    except requests.ConnectionError:
        return _NOT_RUNNING
    except McpError as exc:
        return f"error: {exc}"

    if not tools:
        return "no skills currently exposed."

    lines = []
    for t in tools:
        name = t.get("name", "?")
        desc = (t.get("description") or "").strip().splitlines()[0] if t.get("description") else ""
        lines.append(f"- {name}: {desc}" if desc else f"- {name}")
    return "\n".join(lines)


def call_skill(name: str, arguments: dict[str, Any] | None = None) -> str:
    try:
        text = McpAdapter().call_tool_text(name, arguments or {})
    except requests.ConnectionError:
        return _NOT_RUNNING
    except McpError as exc:
        return f"error: {exc}"
    return text or "(empty result)"


__all__ = ["call_skill", "list_skills"]
