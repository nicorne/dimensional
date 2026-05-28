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

"""Forge preflight: configure the host and start dimos before the REPL.

Runs at ``dimos forge`` startup so the LLM doesn't have to deal with
launch logistics. Three steps, in order:

1. Raise ``RLIMIT_NOFILE`` in this process; dimos subprocesses inherit
   it, so ``MaxFileConfigurator``'s check passes silently.
2. On macOS, ensure the LCM loopback multicast route exists by reusing
   dimos's own ``MulticastConfiguratorMacOS``. Triggers a single sudo
   prompt the first time after each reboot.
3. If MCP isn't already reachable, call ``dimos_lifecycle.start`` (now
   synchronous) to launch the simulator. The forge agent can still
   ``dimos_lifecycle_restart`` or ``dimos_lifecycle_stop`` from inside
   the REPL whenever it wants.
"""

from __future__ import annotations

import resource
import sys

import requests
import typer

from dimos.agents.mcp.mcp_adapter import McpAdapter
from dimos.forge.tools import dimos_lifecycle

_NOFILE_TARGET = 65536


def preflight(simulation: str = "mujoco") -> None:
    """Configure the host and start dimos if not already running."""
    _raise_nofile()
    if sys.platform == "darwin":
        _ensure_macos_multicast_route()
    _autostart_dimos(simulation)


def _raise_nofile() -> None:
    soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    if soft >= _NOFILE_TARGET:
        return
    try:
        resource.setrlimit(resource.RLIMIT_NOFILE, (min(_NOFILE_TARGET, hard), hard))
    except OSError as exc:
        typer.echo(f"forge: could not raise open-file limit: {exc}", err=True)


def _ensure_macos_multicast_route() -> None:
    from dimos.protocol.service.system_configurator.lcm import MulticastConfiguratorMacOS

    cfg = MulticastConfiguratorMacOS()
    if cfg.check():
        return
    typer.echo("forge: LCM loopback multicast route missing; configuring (sudo prompt incoming)...")
    try:
        cfg.fix()
    except Exception as exc:
        typer.echo(
            f"forge: failed to configure multicast route: {exc}. "
            "LCM may not work; dimos skills may hang.",
            err=True,
        )


def _autostart_dimos(simulation: str) -> None:
    if _dimos_already_running():
        typer.echo("forge: dimos already running, skipping autostart.")
        return
    label = simulation or "real robot"
    typer.echo(f"forge: starting dimos ({label}); may take ~90-180 s...")
    result = dimos_lifecycle.start(simulation=simulation)
    typer.echo(result.rstrip())


def _dimos_already_running() -> bool:
    try:
        return bool(McpAdapter().list_tools())
    except requests.ConnectionError:
        return False
    except Exception:
        return False


__all__ = ["preflight"]
