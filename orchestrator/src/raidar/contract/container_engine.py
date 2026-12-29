"""Container engine detection and ``docker build`` environment selection.

Raidar drives both Docker Engine (OrbStack, Docker Desktop, moby) and Podman's
Docker-compatible socket through the ``docker`` CLI. Docker Engine requires
BuildKit (``DOCKER_BUILDKIT=1``) for ``RUN --network=none`` and
``RUN --mount=type=bind``. Podman's compat socket does not expose BuildKit's
gRPC endpoints: with ``DOCKER_BUILDKIT=1`` (or unset on Docker CLI 23+),
``docker build`` delegates to ``docker buildx``'s ``docker-container`` driver,
which cannot resolve local Podman base images and leaves built images outside
Podman's store. Setting ``DOCKER_BUILDKIT=0`` routes builds directly to
Podman's compat ``/build`` API (Buildah), which resolves local base images,
loads tags directly, and honors ``RUN --network=none`` and
``RUN --mount=type=bind``.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from enum import StrEnum

SERVER_VERSION_ARGS: tuple[str, ...] = ("version", "--format", "{{json .Server}}")


class ContainerEngine(StrEnum):
    """Daemon engine behind a Docker-compatible CLI context."""

    DOCKER = "docker"
    PODMAN = "podman"


def _mentions_podman(value: object) -> bool:
    return isinstance(value, str) and "podman" in value.lower()


def detect_container_engine(server_version_json: str) -> ContainerEngine:
    """Classify a daemon from ``docker version --format '{{json .Server}}'`` output.

    Podman's compat ``/version`` handler reports a ``Podman Engine`` entry in
    ``Components`` (and some builds also name Podman in ``Platform.Name``).
    Unrecognised or non-JSON output defaults to ``ContainerEngine.DOCKER`` so
    standard Docker and OrbStack daemons keep BuildKit enabled.
    """
    try:
        document = json.loads(server_version_json)
    except ValueError:
        return ContainerEngine.DOCKER
    if not isinstance(document, Mapping):
        return ContainerEngine.DOCKER
    platform = document.get("Platform")
    if isinstance(platform, Mapping) and _mentions_podman(platform.get("Name")):
        return ContainerEngine.PODMAN
    components = document.get("Components")
    if isinstance(components, list):
        for component in components:
            if isinstance(component, Mapping) and _mentions_podman(component.get("Name")):
                return ContainerEngine.PODMAN
    return ContainerEngine.DOCKER


def docker_build_env(engine: ContainerEngine) -> dict[str, str]:
    """Environment overrides for ``docker build`` against ``engine``."""
    return {"DOCKER_BUILDKIT": "0" if engine is ContainerEngine.PODMAN else "1"}
