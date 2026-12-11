"""ConsentGate — policy-driven human-in-the-loop gateway for MCP & AI agents."""

from __future__ import annotations

__version__ = "0.1.0"

from .gateway import ConsentGate  # noqa: E402
from .policy import PolicyEngine  # noqa: E402

__all__ = ["ConsentGate", "PolicyEngine", "__version__"]
