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

"""Lifecycle control for the dimos process — shell out to the existing
``dimos run/stop/restart/status/log`` CLI commands so we don't have to
duplicate any of that code.

Two important behaviours for daemon-launching commands (``start`` /
``restart``):

* **Output capture via temp files.** ``subprocess.run(capture_output=True)``
  blocks on inherited pipes that dimos's forkserver workers keep open
  past ``daemonize()``. We redirect stdout/stderr to a tempfile (which
  ``subprocess.run`` doesn't read from) and read it back afterwards — we
  see the crash reason on failure without ever blocking on a pipe.

* **Quick-check return.** After the daemon's foreground exits cleanly we
  poll ``McpAdapter.wait_for_ready`` for up to ``_QUICK_READY_TIMEOUT``
  seconds. If MCP comes up fast, we return success. If it takes longer,
  we return immediately with a ``warming up`` message — the LLM polls
  ``dimos_lifecycle_status`` (or just tries a skill) to know when it's
  ready, instead of blocking the operator for ~90 s.
"""

from __future__ import annotations

from pathlib import Path
import subprocess
import tempfile
import time

import requests

from dimos.agents.mcp.mcp_adapter import McpAdapter

DEFAULT_BLUEPRINT = "unitree-go2-agentic-forge"
# How long to wait for MCP before returning "still warming up". Average cold
# start is 60-90 s — well past anything we should block the operator on.
_QUICK_READY_TIMEOUT = 20.0
_WAIT_FOR_DOWN_TIMEOUT = 30.0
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


def _spawn_daemon(args: list[str], verb: str) -> str:
    """Spawn a daemon-launching ``dimos`` command (``run --daemon`` or
    ``restart``) and return one of three outcomes:

    * **fast success** — MCP reachable within ``_QUICK_READY_TIMEOUT`` s.
    * **fast failure** — immediate ``dimos`` process exits non-zero before
      MCP comes up; the captured stdout/stderr is surfaced.
    * **still warming up** — neither happened in time; the daemon is
      presumably mid-setup. The operator gets control back; subsequent
      calls to ``dimos_lifecycle_status`` (or any skill) will show when
      it's actually ready.

    Uses ``subprocess.Popen`` (not ``subprocess.run``) so we don't block
    for the full ~90 s cold-start window. ``start_new_session=True``
    keeps the daemon alive even if forge later goes away. stdout/stderr
    go to a tempfile (not a pipe) so there are no inherited pipes to
    deadlock on once the workers spin up.
    """
    tmp_path = Path(tempfile.mkstemp(prefix="forge-dimos-", suffix=".log")[1])
    try:
        stdio = tmp_path.open("ab")
        try:
            proc = subprocess.Popen(
                [_CLI, *args],
                stdin=subprocess.DEVNULL,
                stdout=stdio,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
        except FileNotFoundError:
            stdio.close()
            return "error: 'dimos' CLI not found on PATH"

        adapter = McpAdapter()
        deadline = time.monotonic() + _QUICK_READY_TIMEOUT
        ready = False
        while time.monotonic() < deadline:
            if adapter.wait_for_ready(timeout=1.0, interval=0.5):
                ready = True
                break
            rc = proc.poll()
            if rc is not None and rc != 0:
                # Fast failure — surface the captured output.
                try:
                    output = tmp_path.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    output = ""
                if len(output) > 16_000:
                    output = "... [truncated] ...\n" + output[-16_000:]
                return f"error: dimos exited with code {rc} before MCP came up.\n{output}"

        if ready:
            return f"ok: dimos {verb} and MCP reachable.\n"

        # Still booting. Daemon stays alive in its own session.
        return (
            f"dimos {verb}, MCP not reachable yet "
            f"(checked for {_QUICK_READY_TIMEOUT:.0f}s; cold start typically "
            f"takes 60-90 s in total). Inform the operator, then poll "
            f"dimos_lifecycle_status every ~20 s until it reports "
            f"mcp_reachable: True before invoking skills.\n"
        )
    finally:
        # The tempfile may still be held open by dimos workers; just unlink
        # the path. The fd lives until those processes close it.
        try:
            tmp_path.unlink()
        except OSError:
            pass


def start(blueprint: str = DEFAULT_BLUEPRINT, simulation: str = "") -> str:
    """Launch dimos in daemon mode.

    ``simulation`` may be ``""`` (real robot), ``"mujoco"``, or
    ``"dimsim"``. Non-empty values prepend ``--simulation <value>`` as a
    top-level dimos flag.
    """
    args: list[str] = []
    if simulation:
        args = ["--simulation", simulation]
    args += ["run", blueprint, "--daemon"]
    return _spawn_daemon(args, verb="launching")


def stop() -> str:
    code, out = _run_cli(["stop"])
    if code != 0:
        return f"error: dimos stop exited with code {code}\n{out}"

    McpAdapter().wait_for_down(timeout=_WAIT_FOR_DOWN_TIMEOUT, interval=0.5)
    return f"ok: dimos stopped.\n{out}".rstrip() + "\n"


def restart() -> str:
    return _spawn_daemon(["restart"], verb="restarting")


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


def log(n: int = 100) -> str:
    code, out = _run_cli(["log", "-n", str(n)])
    if code != 0:
        return f"error: dimos log exited with code {code}\n{out}"
    return out
