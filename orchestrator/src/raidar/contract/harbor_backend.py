"""Optional Harbor execution backend seam and pluggable backend registry.

Core Raidar functionality (CLI, contract validation, offline grading, scoring,
analysis, review, target management, and direct container execution) runs
without Harbor or LiteLLM installed. Harbor-only execution routes go through
this seam and fail with an actionable installation message when the optional
``[harbor]`` extra is absent.
"""

from __future__ import annotations

import importlib.metadata
import importlib.util
from types import ModuleType
from typing import Any, Protocol

HARBOR_EXTRA_INSTALL = (
    "Install the optional 'raidar[harbor]' extra (for example with your Python "
    "package manager using 'raidar[harbor]' or --extra harbor)"
)
HARBOR_BACKEND_NAME = "harbor"


class HarborUnavailableError(RuntimeError):
    """Raised when a Harbor-only route runs without the optional ``[harbor]`` extra."""

    def __init__(self, feature: str | None = None) -> None:
        subject = f"{feature} requires" if feature else "This operation requires"
        super().__init__(
            f"{subject} the optional Harbor execution backend, which is not installed. "
            f"{HARBOR_EXTRA_INSTALL}."
        )


def is_harbor_available() -> bool:
    """Whether the optional ``harbor`` package is importable in this environment."""
    return importlib.util.find_spec("harbor") is not None


def harbor_version() -> str:
    """Installed Harbor distribution version, or ``not-installed`` when absent."""
    try:
        return importlib.metadata.version("harbor")
    except importlib.metadata.PackageNotFoundError:
        return "not-installed"


def require_harbor(feature: str | None = None) -> ModuleType:
    """Import and return ``harbor``, or raise ``HarborUnavailableError``."""
    try:
        import harbor
    except ModuleNotFoundError as exc:
        if exc.name == "harbor" or (exc.name or "").startswith("harbor."):
            raise HarborUnavailableError(feature) from exc
        raise
    return harbor


class ExecutionBackend(Protocol):
    """Pluggable trial-execution backend contract."""

    @property
    def name(self) -> str: ...

    def is_available(self) -> bool: ...

    def require_available(self, feature: str | None = None) -> None: ...


class HarborExecutionBackend:
    """Default execution backend backed by the optional ``harbor`` package."""

    @property
    def name(self) -> str:
        return HARBOR_BACKEND_NAME

    def is_available(self) -> bool:
        return is_harbor_available()

    def require_available(self, feature: str | None = None) -> None:
        require_harbor(feature)


_BACKENDS: dict[str, ExecutionBackend] = {}


def register_execution_backend(backend: ExecutionBackend) -> None:
    """Register (or replace) a named execution backend."""
    _BACKENDS[backend.name] = backend


register_execution_backend(HarborExecutionBackend())


def get_execution_backend(name: str = HARBOR_BACKEND_NAME) -> ExecutionBackend:
    """Look up a registered execution backend by name."""
    try:
        return _BACKENDS[name]
    except KeyError as exc:
        known = ", ".join(sorted(_BACKENDS))
        raise ValueError(f"Unknown execution backend {name!r}; registered: {known}") from exc


def available_execution_backends() -> tuple[str, ...]:
    """Registered execution backend names whose runtime dependencies are importable."""
    return tuple(sorted(name for name, backend in _BACKENDS.items() if backend.is_available()))


def load_harbor_task_models(feature: str) -> tuple[Any, Any, Any, Any]:
    """Lazily load Harbor's task config/task classes behind the optional backend seam."""
    require_harbor(feature)
    from harbor.models.task.config import ArtifactConfig, TaskConfig, VerifierEnvironmentMode
    from harbor.models.task.task import Task

    return ArtifactConfig, TaskConfig, VerifierEnvironmentMode, Task
