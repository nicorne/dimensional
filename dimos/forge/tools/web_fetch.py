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

"""Read-only HTTP fetch + main-content extraction (no JS rendering).

Strips boilerplate via trafilatura. Falls back to raw HTML if extraction
yields nothing.
"""

from __future__ import annotations

_MAX_BYTES = 1_000_000  # 1 MiB cap on fetched bodies


def fetch(url: str) -> str:
    import httpx  # local import — keeps web_fetch a soft dep

    try:
        resp = httpx.get(url, follow_redirects=True, timeout=20.0)
        resp.raise_for_status()
    except httpx.HTTPError as exc:
        return f"error: fetch failed: {exc}"

    body = resp.text
    if len(body.encode("utf-8")) > _MAX_BYTES:
        body = body.encode("utf-8")[:_MAX_BYTES].decode("utf-8", errors="ignore")

    try:
        import trafilatura

        extracted = trafilatura.extract(body, include_links=True, favor_recall=True)
        if extracted:
            return extracted
    except ImportError:
        pass

    return body
