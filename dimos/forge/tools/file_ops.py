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

"""Stdlib-only file primitives for the forge LLM.

Read/write/edit semantics mirror hermes's ``ShellFileOperations`` minus the
security layer, fuzzy matching, lint, LSP, and shell exec wrapper. v1 is
trusted-environment only; the operator is responsible for what the LLM
writes.
"""

from __future__ import annotations

from pathlib import Path


def _resolve(path: str) -> Path:
    return Path(path).expanduser().resolve()


def read_file(path: str) -> str:
    p = _resolve(path)
    if not p.exists():
        return f"error: file not found: {p}"
    if p.is_dir():
        return f"error: path is a directory, not a file: {p}"
    try:
        return p.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        return f"error: not a UTF-8 text file ({exc})"
    except OSError as exc:
        return f"error: {exc}"


def write_file(path: str, content: str) -> str:
    p = _resolve(path)
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
    except OSError as exc:
        return f"error: {exc}"
    return f"ok: wrote {len(content)} bytes to {p}"


def edit_file(path: str, old_str: str, new_str: str) -> str:
    p = _resolve(path)
    if not p.exists():
        return f"error: file not found: {p}"
    try:
        content = p.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        return f"error: not a UTF-8 text file ({exc})"
    except OSError as exc:
        return f"error: {exc}"

    count = content.count(old_str)
    if count == 0:
        return f"error: old_str not found in {p}. Use read_file to see the current content."
    if count > 1:
        return (
            f"error: old_str appears {count} times in {p}. Make it unique "
            "(add more surrounding context) or call edit_file multiple times."
        )

    new_content = content.replace(old_str, new_str, 1)
    try:
        p.write_text(new_content, encoding="utf-8")
    except OSError as exc:
        return f"error: {exc}"
    return f"ok: edited {p}"
