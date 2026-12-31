"""OpenCode CLI harness adapter for OpenAI-compatible local MLX and API models."""

from __future__ import annotations

import os
import re
from typing import TYPE_CHECKING, override

from raidar.contract.harbor_backend import require_harbor
from raidar.subject.agent.adapters.opencode_audit import (
    DEFAULT_LOCAL_API_KEY,
    DEFAULT_PROVIDER_NAME,
    OPENAI_API_KEY_ENV,
    OPENCODE_API_KEY_ENV,
    OPENCODE_UPSTREAM_MODEL_ENV,
    resolve_opencode_base_url,
)

from .harbor_cli import HarborCliAdapter, SupportedModelProfile

if TYPE_CHECKING:
    from harbor.agents.base import BaseAgent


_PROVIDER_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
_MODEL_ALIAS_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]*$")
_CUSTOM_REASONING_LEVELS = ("none", "minimal", "low", "medium", "high", "xhigh", "max")


class OpenCodeCliAdapter(HarborCliAdapter):
    """Adapter for OpenCode CLI against OpenAI-compatible local MLX and API endpoints."""

    HARBOR_HARNESS_NAME = "opencode"
    REQUIRED_PROVIDER = DEFAULT_PROVIDER_NAME
    ADAPTER_LABEL = "OpenCode CLI adapter"
    CLI_ENV_VAR = "OPENCODE_CLI_PATH"
    DEFAULT_BINARY = "opencode"
    SUPPORTED_MODELS: dict[str, SupportedModelProfile] = {
        "muse-glimmer-1.5-30b-base": SupportedModelProfile(
            reasoning_levels=("low", "medium", "high"),
        ),
        "muse-glimmer-1.5-30b": SupportedModelProfile(
            reasoning_levels=("low", "medium", "high"),
        ),
    }
    CUSTOM_MODEL_PATTERN = _MODEL_ALIAS_RE
    CUSTOM_MODEL_PROFILE = SupportedModelProfile(reasoning_levels=_CUSTOM_REASONING_LEVELS)

    @classmethod
    @override
    def native_agent_class(cls) -> type[BaseAgent]:
        require_harbor("OpenCode native Harbor agent")
        from raidar.subject.agent.adapters.isolated_opencode import IsolatedOpenCode

        return IsolatedOpenCode

    @classmethod
    @override
    def supports_provider(cls, provider: str) -> bool:
        return bool(_PROVIDER_RE.fullmatch(provider))

    @classmethod
    @override
    def supported_model_summary(cls) -> str:
        base = super().supported_model_summary()
        return f"{base} (+ custom OpenAI-compatible aliases)"

    @override
    def credential_environment_sources(self) -> dict[str, str]:
        sources = super().credential_environment_sources()
        if sources:
            return sources
        if resolve_opencode_base_url(os.environ.get):
            return {OPENCODE_API_KEY_ENV: DEFAULT_LOCAL_API_KEY}
        return {}

    @override
    def execution_metadata(self) -> dict[str, str | None]:
        base_url = resolve_opencode_base_url(os.environ.get)
        upstream_model = os.environ.get(OPENCODE_UPSTREAM_MODEL_ENV, "").strip() or None
        if os.environ.get(OPENCODE_API_KEY_ENV, "").strip():
            auth_source = OPENCODE_API_KEY_ENV
        elif os.environ.get(OPENAI_API_KEY_ENV, "").strip():
            auth_source = OPENAI_API_KEY_ENV
        elif base_url:
            auth_source = "local_openai_endpoint"
        else:
            auth_source = None
        return {
            "base_url": base_url,
            "upstream_model": upstream_model,
            "auth_source": auth_source,
        }
