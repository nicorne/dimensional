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

"""Forge tool surface.

``TOOLS`` is the registry consumed by the loop: each entry is a dict with
the JSON Schema (passed to the LLM) and a ``call`` function (invoked with
``arguments`` when the LLM emits a ``function_call`` for that tool).
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, TypedDict

from dimos.forge.tools import bash, dimos_lifecycle, dimos_skill, file_ops, web_fetch


class ToolSpec(TypedDict):
    name: str
    description: str
    parameters: dict[str, Any]
    call: Callable[..., str]


def _spec(
    name: str,
    description: str,
    parameters: dict[str, Any],
    fn: Callable[..., str],
) -> ToolSpec:
    return ToolSpec(name=name, description=description, parameters=parameters, call=fn)


TOOLS: list[ToolSpec] = [
    _spec(
        "read_file",
        "Read a UTF-8 text file and return its full contents.",
        {
            "type": "object",
            "properties": {"path": {"type": "string"}},
            "required": ["path"],
        },
        file_ops.read_file,
    ),
    _spec(
        "write_file",
        "Create or overwrite a UTF-8 text file with the given content.",
        {
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "content": {"type": "string"},
            },
            "required": ["path", "content"],
        },
        file_ops.write_file,
    ),
    _spec(
        "edit_file",
        (
            "Replace one occurrence of old_str with new_str in the file at "
            "path. old_str must appear exactly once. Use read_file first to "
            "see the current content."
        ),
        {
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "old_str": {"type": "string"},
                "new_str": {"type": "string"},
            },
            "required": ["path", "old_str", "new_str"],
        },
        file_ops.edit_file,
    ),
    _spec(
        "bash",
        (
            "Run a shell command and return stdout+stderr. Runs from the "
            "dimos checkout root by default. Use for git, pytest, file "
            "listings, etc. Times out after 60 seconds unless overridden."
        ),
        {
            "type": "object",
            "properties": {
                "command": {"type": "string"},
                "timeout": {"type": "number", "default": 60},
            },
            "required": ["command"],
        },
        bash.run,
    ),
    _spec(
        "web_fetch",
        "Fetch a URL and return its main text content (Markdown-ish).",
        {
            "type": "object",
            "properties": {"url": {"type": "string"}},
            "required": ["url"],
        },
        web_fetch.fetch,
    ),
    _spec(
        "dimos_skill_list",
        (
            "List the @skill tools currently exposed by the running dimos "
            "MCP server. Returns 'dimos not running' if the server is "
            "unreachable; call dimos_lifecycle_start in that case."
        ),
        {"type": "object", "properties": {}},
        dimos_skill.list_skills,
    ),
    _spec(
        "dimos_skill",
        "Invoke a @skill on the running dimos MCP server by name.",
        {
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "arguments": {"type": "object"},
            },
            "required": ["name"],
        },
        dimos_skill.call_skill,
    ),
    _spec(
        "dimos_lifecycle_start",
        (
            "Start dimos in daemon mode with the given blueprint. Blocks "
            "until dimos is ready (~90-180 s) and returns ok: or error: "
            "with the captured launch output. Pass simulation='mujoco' "
            "(or 'dimsim') to run the robot in a simulator instead of "
            "trying to connect to real hardware."
        ),
        {
            "type": "object",
            "properties": {
                "blueprint": {
                    "type": "string",
                    "default": "unitree-go2-agentic-forge",
                },
                "simulation": {
                    "type": "string",
                    "description": "'mujoco', 'dimsim', or '' for real robot.",
                    "default": "",
                },
            },
        },
        dimos_lifecycle.start,
    ),
    _spec(
        "dimos_lifecycle_stop",
        "Stop the running dimos process.",
        {"type": "object", "properties": {}},
        dimos_lifecycle.stop,
    ),
    _spec(
        "dimos_lifecycle_restart",
        (
            "Restart the running dimos process. Blocks until the MCP server "
            "is reachable again (or times out). Use after editing a skill "
            "file before calling dimos_skill on the new skill."
        ),
        {"type": "object", "properties": {}},
        dimos_lifecycle.restart,
    ),
    _spec(
        "dimos_module_reload",
        (
            "Hot-reload a deployed Module class (default: ForgeSkills) in "
            "the running dimos process — re-executes its source file and "
            "respawns just that worker on a fresh forkserver child (~5 s). "
            "The MCP skill list refreshes automatically; no polling needed. "
            "Use after editing files under dimos/skills/forge/. For new "
            "pip deps, edits to registry.py, or files outside the forge "
            "skills tree, use dimos_lifecycle_restart instead."
        ),
        {
            "type": "object",
            "properties": {
                "class_name": {"type": "string", "default": "ForgeSkills"},
            },
        },
        dimos_lifecycle.reload,
    ),
    _spec(
        "dimos_lifecycle_status",
        "Return the status of the running dimos process (or 'not running').",
        {"type": "object", "properties": {}},
        dimos_lifecycle.status,
    ),
    _spec(
        "dimos_lifecycle_log",
        "Return the last N lines of the running dimos process's main log.",
        {
            "type": "object",
            "properties": {"n": {"type": "integer", "default": 100}},
        },
        dimos_lifecycle.log,
    ),
]

TOOLS_BY_NAME: dict[str, ToolSpec] = {t["name"]: t for t in TOOLS}


__all__ = ["TOOLS", "TOOLS_BY_NAME", "ToolSpec"]
