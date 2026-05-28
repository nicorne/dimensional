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

"""``dimos forge`` — operator-facing REPL into the forge LLM.

One-process == one REPL session. Conversation is in-memory only and dies
when the REPL exits. No checkpoint/resume in v1.
"""

from __future__ import annotations

import sys

import typer

forge_app = typer.Typer(
    help="Sibling LLM agent that writes dimos skills from natural language.",
    no_args_is_help=False,
)


@forge_app.callback(invoke_without_command=True)
def _default(ctx: typer.Context) -> None:
    if ctx.invoked_subcommand is None:
        _run_repl()


@forge_app.command("auth")
def auth() -> None:
    """Run the chatgpt.com codex OAuth login flow and persist the token."""
    from dimos.forge.codex.oauth import login

    login()


@forge_app.command("chat")
def chat() -> None:
    """Open the forge REPL (same as ``dimos forge`` with no subcommand)."""
    _run_repl()


def _run_repl() -> None:
    # Lazy imports — keep the bare ``dimos forge --help`` light and avoid
    # paying the cost of pulling in the LLM stack when the user just wants
    # to run ``dimos forge auth``.
    from prompt_toolkit import PromptSession
    from prompt_toolkit.formatted_text import HTML

    from dimos.forge.loop import ForgeAgent
    from dimos.forge.preflight import preflight

    preflight()

    agent = ForgeAgent()
    session: PromptSession[str] = PromptSession(
        history=None,
        multiline=False,
    )

    typer.echo("forge ready. Ctrl-D or 'exit' to quit. Submit with Enter.\n")

    try:
        while True:
            try:
                user_input = session.prompt(HTML("<ansigreen><b>you ></b></ansigreen> "))
            except (EOFError, KeyboardInterrupt):
                typer.echo("\nbye.")
                return

            text = user_input.strip()
            if not text:
                continue
            if text.lower() in {"exit", "quit"}:
                typer.echo("bye.")
                return

            try:
                for chunk in agent.turn(text):
                    sys.stdout.write(chunk)
                    sys.stdout.flush()
                sys.stdout.write("\n")
            except Exception as exc:
                typer.echo(f"\n[forge error] {exc}", err=True)
    finally:
        agent.shutdown()
