"""Adapter registry wiring harnesses to their implementations."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from raidar.contract.harbor_backend import is_harbor_available

from ..config import Harness
from .base import HarnessAdapter
from .claude_code_cli import ClaudeCodeCliAdapter
from .codex_cli import CodexCliAdapter
from .opencode_cli import OpenCodeCliAdapter

if TYPE_CHECKING:
    from ..config import AgentSpec


_HARBOR_NATIVE_AGENTS: dict[Harness, type[Any]] = {}
if is_harbor_available():
    from .isolated_claude import IsolatedClaudeCode
    from .isolated_codex import IsolatedCodex
    from .isolated_opencode import IsolatedOpenCode

    _HARBOR_NATIVE_AGENTS = {
        Harness.CLAUDE_CODE: IsolatedClaudeCode,
        Harness.CODEX_CLI: IsolatedCodex,
        Harness.OPENCODE: IsolatedOpenCode,
    }

AdapterType = type[HarnessAdapter]


class AdapterRegistry:
    """Simple registry mapping harnesses to adapter classes."""

    def __init__(self) -> None:
        self._adapters: dict[Harness, AdapterType] = {}

    def register(self, harness: Harness, adapter_class: AdapterType) -> None:
        self._adapters[harness] = adapter_class

    def resolve(self, spec: AgentSpec) -> HarnessAdapter:
        if spec.harness not in self._adapters:
            raise ValueError(f"No adapter registered for harness {spec.harness.value}")
        return self._adapters[spec.harness](spec)

    def adapter_class(self, harness: Harness) -> AdapterType:
        adapter_class = self._adapters.get(harness)
        if adapter_class is None:
            raise ValueError(f"No adapter registered for harness {harness.value}")
        return adapter_class

    def adapter_classes(self) -> tuple[AdapterType, ...]:
        """Every registered adapter class, in registration order."""
        return tuple(self._adapters.values())


registry = AdapterRegistry()


registry.register(Harness.CODEX_CLI, CodexCliAdapter)
registry.register(Harness.CLAUDE_CODE, ClaudeCodeCliAdapter)
registry.register(Harness.OPENCODE, OpenCodeCliAdapter)
