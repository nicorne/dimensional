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

"""chatgpt.com codex backend OAuth — device-code login + token refresh.

Vendored from hermes-agent's ``hermes_cli/auth.py`` (functions
``_codex_device_code_login``, ``refresh_codex_oauth_pure``,
``_decode_jwt_claims``, ``_codex_access_token_is_expiring``,
``resolve_codex_runtime_credentials``, ``_import_codex_cli_tokens``).

Differences from the hermes original:
  * Tokens persist at ``~/.dimos/forge_auth.json`` (one provider, single
    file) instead of hermes's multi-provider auth store with locking.
  * No ``AuthError`` hierarchy — we raise ``CodexAuthError`` (a single
    plain exception) so the loop can surface it to the operator.
  * Falls back to importing tokens from ``~/.codex/auth.json`` if the
    Codex CLI is already authenticated and the forge store is empty.
"""

from __future__ import annotations

import base64
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import time
from typing import Any

import httpx

# ---- Constants (copied verbatim from hermes auth.py) -----------------------

CLIENT_ID = "app_EMoamEEZ73f0CkXaXp7hrann"
TOKEN_URL = "https://auth.openai.com/oauth/token"
ISSUER = "https://auth.openai.com"
DEFAULT_BASE_URL = "https://chatgpt.com/backend-api/codex"
DEFAULT_REFRESH_SKEW_SECONDS = 300  # refresh if access token expires within 5 min

_FORGE_AUTH_PATH = Path.home() / ".dimos" / "forge_auth.json"


class CodexAuthError(Exception):
    """OAuth failure — token refresh failed, login required, etc."""

    def __init__(self, message: str, *, relogin_required: bool = False) -> None:
        self.relogin_required = relogin_required
        super().__init__(message)


# ---- JWT expiry check ------------------------------------------------------


def _decode_jwt_claims(token: Any) -> dict[str, Any]:
    """Decode a JWT payload without signature validation.

    Verbatim from hermes auth.py:1642.
    """
    if not isinstance(token, str) or token.count(".") != 2:
        return {}
    payload = token.split(".")[1]
    payload += "=" * ((4 - len(payload) % 4) % 4)
    try:
        raw = base64.urlsafe_b64decode(payload.encode("utf-8"))
        claims = json.loads(raw.decode("utf-8"))
    except Exception:
        return {}
    return claims if isinstance(claims, dict) else {}


def _access_token_is_expiring(access_token: Any, skew_seconds: int) -> bool:
    """Verbatim from hermes auth.py:1904."""
    claims = _decode_jwt_claims(access_token)
    exp = claims.get("exp")
    if not isinstance(exp, (int, float)):
        return False
    return float(exp) <= (time.time() + max(0, int(skew_seconds)))


# ---- Token persistence -----------------------------------------------------


def _save_tokens(tokens: dict[str, str], last_refresh: str | None = None) -> None:
    if last_refresh is None:
        last_refresh = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    _FORGE_AUTH_PATH.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "tokens": tokens,
        "last_refresh": last_refresh,
        "auth_mode": "chatgpt",
    }
    tmp = _FORGE_AUTH_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    os.replace(tmp, _FORGE_AUTH_PATH)
    try:
        os.chmod(_FORGE_AUTH_PATH, 0o600)
    except OSError:
        pass


def _load_tokens() -> dict[str, Any] | None:
    if not _FORGE_AUTH_PATH.is_file():
        return None
    try:
        payload = json.loads(_FORGE_AUTH_PATH.read_text(encoding="utf-8"))
    except Exception:
        return None
    tokens = payload.get("tokens")
    if not isinstance(tokens, dict):
        return None
    if not tokens.get("access_token") or not tokens.get("refresh_token"):
        return None
    return payload


def _import_codex_cli_tokens() -> dict[str, str] | None:
    """Fallback: load tokens from ``~/.codex/auth.json`` (Codex CLI) if the
    forge store is empty and the user is already logged in via the official
    Codex CLI. Verbatim from hermes auth.py:3373.
    """
    codex_home = os.getenv("CODEX_HOME", "").strip() or str(Path.home() / ".codex")
    auth_path = Path(codex_home).expanduser() / "auth.json"
    if not auth_path.is_file():
        return None
    try:
        payload = json.loads(auth_path.read_text(encoding="utf-8"))
    except Exception:
        return None
    tokens = payload.get("tokens")
    if not isinstance(tokens, dict):
        return None
    if not tokens.get("access_token") or not tokens.get("refresh_token"):
        return None
    if _access_token_is_expiring(tokens["access_token"], 0):
        return None
    return dict(tokens)


# ---- OAuth flows -----------------------------------------------------------


def _refresh(refresh_token: str, timeout_seconds: float = 20.0) -> dict[str, str]:
    """Refresh the access token. Adapted from hermes auth.py:3248."""
    if not refresh_token.strip():
        raise CodexAuthError(
            "Missing refresh_token. Run `dimos forge auth` to log in.",
            relogin_required=True,
        )

    with httpx.Client(
        timeout=httpx.Timeout(max(5.0, timeout_seconds)),
        headers={"Accept": "application/json"},
    ) as client:
        resp = client.post(
            TOKEN_URL,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            data={
                "grant_type": "refresh_token",
                "refresh_token": refresh_token,
                "client_id": CLIENT_ID,
            },
        )

    if resp.status_code != 200:
        code = "refresh_failed"
        message = f"Codex token refresh failed with status {resp.status_code}."
        relogin = resp.status_code in {401, 403}
        try:
            err = resp.json().get("error")
            if isinstance(err, dict):
                code = err.get("code") or err.get("type") or code
                msg = err.get("message")
                if msg:
                    message = f"Codex token refresh failed: {msg}"
            elif isinstance(err, str):
                code = err
        except Exception:
            pass
        if code in {"invalid_grant", "invalid_token", "invalid_request"}:
            relogin = True
        if code == "refresh_token_reused":
            message = (
                "Codex refresh token was already consumed by another client "
                "(Codex CLI or VS Code extension). Run `codex` in a terminal "
                "to generate fresh tokens, then `dimos forge auth`."
            )
            relogin = True
        raise CodexAuthError(message, relogin_required=relogin)

    try:
        payload = resp.json()
    except Exception as exc:
        raise CodexAuthError(
            "Codex token refresh returned invalid JSON.", relogin_required=True
        ) from exc

    new_access = payload.get("access_token")
    if not isinstance(new_access, str) or not new_access.strip():
        raise CodexAuthError(
            "Codex token refresh response was missing access_token.",
            relogin_required=True,
        )

    updated = {
        "access_token": new_access.strip(),
        "refresh_token": refresh_token.strip(),
    }
    next_refresh = payload.get("refresh_token")
    if isinstance(next_refresh, str) and next_refresh.strip():
        updated["refresh_token"] = next_refresh.strip()
    return updated


def login() -> dict[str, Any]:
    """Run the OpenAI device-code login flow and persist tokens. Adapted
    from hermes auth.py:6736.
    """
    print("Starting Codex (chatgpt.com) login...\n")

    # Step 1: request a device code
    try:
        with httpx.Client(timeout=httpx.Timeout(15.0)) as client:
            resp = client.post(
                f"{ISSUER}/api/accounts/deviceauth/usercode",
                json={"client_id": CLIENT_ID},
                headers={"Content-Type": "application/json"},
            )
    except Exception as exc:
        raise CodexAuthError(f"Failed to request device code: {exc}") from exc

    if resp.status_code != 200:
        raise CodexAuthError(f"Device code request returned status {resp.status_code}.")

    device_data = resp.json()
    user_code = device_data.get("user_code", "")
    device_auth_id = device_data.get("device_auth_id", "")
    poll_interval = max(3, int(device_data.get("interval", "5")))

    if not user_code or not device_auth_id:
        raise CodexAuthError("Device code response missing required fields.")

    # Step 2: show the user the code
    print("To continue, follow these steps:\n")
    print("  1. Open this URL in your browser:")
    print(f"     \033[94m{ISSUER}/codex/device\033[0m\n")
    print("  2. Enter this code:")
    print(f"     \033[94m{user_code}\033[0m\n")
    print("Waiting for sign-in... (Ctrl-C to cancel)")

    # Step 3: poll for authorization code
    max_wait = 15 * 60  # 15 minutes
    start = time.monotonic()
    code_resp: dict[str, Any] | None = None

    try:
        with httpx.Client(timeout=httpx.Timeout(15.0)) as client:
            while time.monotonic() - start < max_wait:
                time.sleep(poll_interval)
                poll_resp = client.post(
                    f"{ISSUER}/api/accounts/deviceauth/token",
                    json={"device_auth_id": device_auth_id, "user_code": user_code},
                    headers={"Content-Type": "application/json"},
                )
                if poll_resp.status_code == 200:
                    code_resp = poll_resp.json()
                    break
                if poll_resp.status_code in {403, 404}:
                    continue
                raise CodexAuthError(
                    f"Device auth polling returned status {poll_resp.status_code}."
                )
    except KeyboardInterrupt:
        print("\nLogin cancelled.")
        raise SystemExit(130) from None

    if code_resp is None:
        raise CodexAuthError("Login timed out after 15 minutes.")

    # Step 4: exchange authorization code for tokens
    authorization_code = code_resp.get("authorization_code", "")
    code_verifier = code_resp.get("code_verifier", "")
    redirect_uri = f"{ISSUER}/deviceauth/callback"

    if not authorization_code or not code_verifier:
        raise CodexAuthError("Device auth response missing authorization_code or code_verifier.")

    try:
        with httpx.Client(timeout=httpx.Timeout(15.0)) as client:
            token_resp = client.post(
                TOKEN_URL,
                data={
                    "grant_type": "authorization_code",
                    "code": authorization_code,
                    "redirect_uri": redirect_uri,
                    "client_id": CLIENT_ID,
                    "code_verifier": code_verifier,
                },
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )
    except Exception as exc:
        raise CodexAuthError(f"Token exchange failed: {exc}") from exc

    if token_resp.status_code != 200:
        raise CodexAuthError(f"Token exchange returned status {token_resp.status_code}.")

    tokens_raw = token_resp.json()
    access_token = tokens_raw.get("access_token", "")
    refresh_token = tokens_raw.get("refresh_token", "")
    if not access_token:
        raise CodexAuthError("Token exchange did not return an access_token.")

    tokens = {"access_token": access_token, "refresh_token": refresh_token}
    last_refresh = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    _save_tokens(tokens, last_refresh)

    print(f"\nLogin successful. Tokens saved to {_FORGE_AUTH_PATH}.")
    return {
        "tokens": tokens,
        "base_url": DEFAULT_BASE_URL,
        "last_refresh": last_refresh,
        "auth_mode": "chatgpt",
        "source": "device-code",
    }


# ---- Public resolve entry point -------------------------------------------


def resolve_credentials(
    *,
    force_refresh: bool = False,
    refresh_skew_seconds: int = DEFAULT_REFRESH_SKEW_SECONDS,
) -> dict[str, str]:
    """Load tokens from the forge store, refresh if expiring, return
    ``{access_token, base_url}``. Falls back to ``~/.codex/auth.json``.
    Adapted from hermes auth.py:3407.
    """
    payload = _load_tokens()
    if payload is None:
        imported = _import_codex_cli_tokens()
        if imported is None:
            raise CodexAuthError(
                "No Codex tokens found. Run `dimos forge auth` to log in.",
                relogin_required=True,
            )
        _save_tokens(imported)
        payload = {"tokens": imported}

    tokens = dict(payload["tokens"])
    access_token = str(tokens.get("access_token", "")).strip()

    should_refresh = force_refresh or _access_token_is_expiring(access_token, refresh_skew_seconds)
    if should_refresh:
        tokens = _refresh(tokens["refresh_token"])
        _save_tokens(tokens)
        access_token = tokens["access_token"]

    base_url = os.getenv("FORGE_CODEX_BASE_URL", "").strip().rstrip("/") or DEFAULT_BASE_URL

    return {"access_token": access_token, "base_url": base_url}


__all__ = [
    "DEFAULT_BASE_URL",
    "CodexAuthError",
    "login",
    "resolve_credentials",
]
