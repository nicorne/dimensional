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

"""Local shell exec — stdlib subprocess only. No docker/ssh/modal/etc.

No approval gate, no path enforcement, no command vetting. Trusted
environment only.
"""

from __future__ import annotations

import subprocess

_MAX_OUTPUT = 32_000  # truncate to keep tool results bounded


def run(command: str, timeout: float = 60.0) -> str:
    try:
        proc = subprocess.run(
            command,
            shell=True,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return f"error: command timed out after {timeout}s: {command}"
    except OSError as exc:
        return f"error: {exc}"

    out = (proc.stdout or "") + (proc.stderr or "")
    if len(out) > _MAX_OUTPUT:
        head = out[: _MAX_OUTPUT // 2]
        tail = out[-_MAX_OUTPUT // 2 :]
        out = f"{head}\n... [truncated {len(out) - _MAX_OUTPUT} chars] ...\n{tail}"

    return f"exit_code: {proc.returncode}\n{out}".rstrip() + "\n"
