#!/usr/bin/env python3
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

# Forge-enabled go2 blueprint.
#
# Differs from ``unitree_go2_agentic`` in one way:
#   * Includes the forge-authored Module classes listed in
#     ``dimos.skills.forge.registry.FORGE_MODULES``.
#
# ``McpClient`` is kept — Decision 011 originally proposed omitting it on the
# grounds that the sibling ``dimos forge`` process replaces its operator-
# facing LLM role. That's true, but ``McpClient`` also serves as the
# ``AgentSpec`` implementation that internal modules like ``PerceiveLoopSkill``
# (``dimos/perception/perceive_loop_skill.py:48``) require at blueprint build
# time. Forge only replaces the operator-facing surface, not the internal
# spec contract. So both coexist: forge for operator queries, McpClient as
# the perception dispatch target.
#
# This file is written once at install time and is not edited by forge.
# Forge edits ``dimos/skills/forge/`` instead.

from dimos.agents.mcp.mcp_client import McpClient
from dimos.agents.mcp.mcp_server import McpServer
from dimos.core.coordination.blueprints import autoconnect
from dimos.robot.unitree.go2.blueprints.agentic._common_agentic import _common_agentic
from dimos.robot.unitree.go2.blueprints.smart.unitree_go2_spatial import unitree_go2_spatial
from dimos.skills.forge.registry import FORGE_MODULES

unitree_go2_agentic_forge = autoconnect(
    unitree_go2_spatial,
    McpServer.blueprint(),
    McpClient.blueprint(),
    _common_agentic,
    *(M.blueprint() for M in FORGE_MODULES),
)

__all__ = ["unitree_go2_agentic_forge"]
