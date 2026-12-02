"""Reasoning-effort vocabulary shared by the REPL /effort command and the
Runtime API "模型与 API" settings surface.

Pi-style thinking levels: ``off minimal low medium high xhigh max``. The wire
builder (openai_compatible._payload) only forwards ``reasoning_effort`` for a
narrow provider whitelist, so the capability helpers here keep a single source
of truth for "is this level actually sent".
"""

from __future__ import annotations

# Ordered low→high; the cycle and clamping both read this order.
EFFORT_LEVELS: tuple[str, ...] = (
    "off",
    "minimal",
    "low",
    "medium",
    "high",
    "xhigh",
    "max",
)

# Legacy four-level spelling kept as aliases so old fingers and old docs land.
EFFORT_ALIASES: dict[str, str | None] = {"default": None, "clear": "off", "none": "off"}

# Providers whose request builder actually forwards reasoning_effort. The
# client keeps the attribute everywhere it exists, so hasattr alone would
# report a level as "set" on a provider that silently drops it.
EFFORT_WIRE_PROVIDERS = frozenset({"openai", "openai-compatible", "compatible"})


def next_effort_level(current: str | None) -> str:
    """The level after *current* in the cycle; None/unset starts at ``low``."""
    if current is None or current == "":
        return "low"
    try:
        index = EFFORT_LEVELS.index(current)
    except ValueError:
        return "low"
    return EFFORT_LEVELS[(index + 1) % len(EFFORT_LEVELS)]


def supports_effort(client) -> bool:
    """Capability probe: AnthropicClient is a slots dataclass without the field."""
    return hasattr(client, "reasoning_effort")


def effort_reaches_wire(client) -> bool:
    """True when the current provider will actually send reasoning_effort."""
    return str(getattr(client, "provider_name", "")).lower() in EFFORT_WIRE_PROVIDERS
