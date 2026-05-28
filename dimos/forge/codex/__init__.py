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

"""Codex / chatgpt.com backend for the forge LLM loop.

Vendored from hermes-agent (https://github.com/NousResearch/hermes-agent) —
specifically:
  * ``codex_responses_adapter.py`` — Responses-API ↔ chat-completions format
    conversion. Stateless, copied near-verbatim.
  * ``codex_runtime.py`` — streaming HTTP loop against the Codex backend.
    Adapted to drop the hermes ``AIAgent`` coupling; uses a small
    ``CodexContext`` object instead.
  * ``oauth.py`` — fresh ~250 LOC distilled from
    ``/tmp/hermes-agent/hermes_cli/auth.py`` (device-code login,
    refresh, JWT expiry check, token persistence). Stores tokens at
    ``~/.dimos/forge_auth.json`` instead of hermes's auth store.

Public entry points:
  * ``oauth.login()`` — interactive device-code OAuth, persists tokens.
  * ``oauth.resolve_credentials()`` — load + refresh-if-expiring, returns
    ``{access_token, base_url}``.
  * ``runtime.run_codex_turn(messages, tools, instructions, model, ...)``
    — one streamed turn against gpt-5.5; returns the parsed final
    response.
"""
