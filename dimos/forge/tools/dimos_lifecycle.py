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

"""Lifecycle control for the dimos process.

``dimos run --daemon`` is already a blocking-until-ready command: the
parent process builds the blueprint, starts every module, runs a health
check, prints ``✓ DimOS running in background``, then ``daemonize()``s
and exits with code 0. So we shell out with ``subprocess.run`` and use
the exit code + captured stdout as the readiness signal — no polling.
"""

from __future__ import annotations

import subprocess

import requests

from dimos.agents.mcp.mcp_adapter import McpAdapter
from dimos.core.coordination.coordinator_rpc import CoordinatorRPC

DEFAULT_BLUEPRINT = "unitree-go2-agentic-forge"
_WAIT_FOR_DOWN_TIMEOUT = 30.0
_RELOAD_CONNECT_TIMEOUT = 2.0
_RELOAD_RPC_TIMEOUT = 60.0
_LAUNCH_TIMEOUT = 240.0
_CLI = "dimos"


def _run_cli(args: list[str], timeout: float = 300.0) -> tuple[int, str]:
    """Run ``dimos <args>`` capturing stdout/stderr; return (code, output)."""
    try:
        proc = subprocess.run(
            [_CLI, *args],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return 124, f"timeout running 'dimos {' '.join(args)}'"
    except FileNotFoundError:
        return 127, "'dimos' CLI not found on PATH"
    return proc.returncode, (proc.stdout or "") + (proc.stderr or "")


def start(blueprint: str = DEFAULT_BLUEPRINT, simulation: str = "") -> str:
    """Launch dimos in daemon mode and block until ready.

    Returns when ``dimos run --daemon`` exits (it daemonizes and exits 0
    once the health check passes — typically 90-180 s). On failure the
    captured stdout/stderr is in the return value so the LLM can read it
    directly without a separate log call.

    ``simulation`` may be ``""`` (real robot), ``"mujoco"``, or
    ``"dimsim"``.
    """
    args: list[str] = []
    if simulation:
        args = ["--simulation", simulation]
    args += ["run", blueprint, "--daemon"]

    code, out = _run_cli(args, timeout=_LAUNCH_TIMEOUT)
    mode = f"simulation: {simulation}" if simulation else "real robot"
    if code == 0:
        return f"ok: dimos started ({mode}, blueprint: {blueprint}).\n{out}".rstrip() + "\n"
    return f"error: dimos exited with code {code} before becoming ready.\n{out}"


def stop() -> str:
    code, out = _run_cli(["stop"])
    if code != 0:
        return f"error: dimos stop exited with code {code}\n{out}"

    McpAdapter().wait_for_down(timeout=_WAIT_FOR_DOWN_TIMEOUT, interval=0.5)
    return f"ok: dimos stopped.\n{out}".rstrip() + "\n"


def restart() -> str:
    """Restart the running dimos process and block until ready.

    Same shape as ``start``: returns when ``dimos restart`` exits.
    """
    code, out = _run_cli(["restart"], timeout=_LAUNCH_TIMEOUT)
    if code == 0:
        return f"ok: dimos restarted.\n{out}".rstrip() + "\n"
    return f"error: dimos restart exited with code {code} before becoming ready.\n{out}"


def status() -> str:
    code, out = _run_cli(["status"])
    if code != 0:
        return f"error: dimos status exited with code {code}\n{out}"

    try:
        mcp_ok = bool(McpAdapter().list_tools())
    except requests.ConnectionError:
        mcp_ok = False
    except Exception:
        mcp_ok = False

    return f"{out.rstrip()}\nmcp_reachable: {mcp_ok}\n"


def reload(class_name: str = "ForgeSkills") -> str:
    """Hot-reload a deployed Module class in the running dimos process.

    Re-executes the module's source file via ``importlib.reload`` and
    respawns its worker on a fresh forkserver child. The fresh worker
    re-imports the package from disk, so edits to mixin submodules
    (e.g. ``dimos/skills/forge/greet.py``) and to the package
    ``__init__.py`` both land. MCP refreshes its skill list
    automatically — no polling needed.

    Use after editing files under ``dimos/skills/forge/``. For changes
    that need a full daemon restart (new pip deps, edits to
    ``registry.py``, anything outside the forge skills tree), call
    ``restart`` instead.
    """
    try:
        client = CoordinatorRPC.connect(timeout=_RELOAD_CONNECT_TIMEOUT)
    except TimeoutError:
        return "error: dimos coordinator is not reachable. Call dimos_lifecycle_start first."

    try:
        client.call(
            "restart_module_by_class_name",
            class_name,
            rpc_timeout=_RELOAD_RPC_TIMEOUT,
        )
    except Exception as exc:
        return (
            f"error: reload of {class_name!r} failed: {exc}. "
            f"Check dimos_lifecycle_log for the traceback."
        )
    finally:
        client.stop()

    return (
        f"ok: reloaded {class_name} (source reloaded, worker respawned, "
        f"MCP refreshed). New @skill methods are callable now."
    )


def log(n: int = 100) -> str:
    """Return the last N lines of the dimos-managed log (``main.jsonl``)."""
    code, out = _run_cli(["log", "-n", str(n)])
    if code != 0:
        return f"error: dimos log exited with code {code}\n{out}"
    return out
