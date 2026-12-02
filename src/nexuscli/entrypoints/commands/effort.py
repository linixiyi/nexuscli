"""effort.py — Session-level reasoning-effort switch (/effort).

Pi-style thinking levels: ``off minimal low medium high xhigh max``. The
command sets the level live on the current client (no /model re-creation);
``/effort`` with no argument cycles to the next level, and the status bar
shows the active level next to the model name — the same place pi puts it.
"""

from __future__ import annotations

from rich.console import Console

from nexuscli.llm.effort import (
    EFFORT_ALIASES,
    EFFORT_LEVELS,
    effort_reaches_wire,
    next_effort_level,
    supports_effort,
)

# Back-compat alias: this module was the original home of the level vocabulary
# and callers still import the names from here.
_ALIASES = EFFORT_ALIASES


def _usage_line() -> str:
    return "Usage: /effort off|minimal|low|medium|high|xhigh|max (no arg cycles)"


def _effort_command(arg: str, console: Console, agent: Agent) -> None:  # noqa: F821
    """Session-level reasoning effort switch (live on the current client)."""
    client = agent.llm_client
    if not supports_effort(client):
        console.print(
            f"[yellow]Provider {client.provider_name} does not support reasoning effort.[/yellow]"
        )
        return
    if not arg:
        level = next_effort_level(client.reasoning_effort)
        _apply_level(client, level)
        _print_set(console, client, cycled=True)
        return
    level = arg.strip().lower()
    if level in _ALIASES:
        level = _ALIASES[level] or "off"
    if level not in EFFORT_LEVELS:
        console.print(f"[red]{_usage_line()}[/red]")
        return
    _apply_level(client, level)
    _print_set(console, client)


def _apply_level(client, level: str) -> None:
    """Store the level, and remember that "off" was a decision, not a default.

    The wire payload is identical either way (no reasoning_effort field), but
    the status bar needs to tell "I turned it off" from "never touched it".
    """
    client.reasoning_effort = None if level == "off" else level
    client.reasoning_effort_explicit_off = level == "off"


def _print_set(console: Console, client, *, cycled: bool = False) -> None:
    verb = "cycled to" if cycled else "set to"
    level = client.reasoning_effort
    if level is None:
        console.print(
            f"[green]Reasoning effort {verb} off[/green] (no reasoning_effort field sent)"
        )
    else:
        console.print(f"[green]Reasoning effort {verb} {level}[/green]")
    # The client stores the level on every provider that has the field, but the
    # request builder only forwards it for whitelisted backends. Reporting a
    # successful switch while the field is silently dropped is a lie the user
    # pays for in tokens and latency, so say it plainly.
    if level is not None and not effort_reaches_wire(client):
        console.print(
            f"[yellow]Not sent:[/yellow] provider {client.provider_name} does not forward "
            "reasoning_effort (only openai / openai-compatible do). The level is stored but "
            "has no effect on requests."
        )
    console.print("[dim]Live for this client; a /model switch resets it.[/dim]")
