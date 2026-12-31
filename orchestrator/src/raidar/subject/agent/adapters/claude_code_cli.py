"""Claude Code CLI harness adapter."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, override

from raidar.contract.harbor_backend import require_harbor
from raidar.subject.agent.adapters.claude_auth import (
    CLAUDE_AUTH_MODE_ENV,
    VALID_CLAUDE_AUTH_MODES,
    ResolvedClaudeAuth,
    is_keychain_auth_enabled,
    resolve_claude_auth,
)
from raidar.subject.agent.config import AgentSpec
from raidar.subject.agent.protocol import normalize_auth_mode

from .harbor_cli import HarborCliAdapter, SupportedModelProfile

if TYPE_CHECKING:
    from harbor.agents.base import BaseAgent


class ClaudeCodeCliAdapter(HarborCliAdapter):
    """Adapter enforcing Claude Code CLI harness + model pairing."""

    HARBOR_HARNESS_NAME = "claude-code"
    REQUIRED_PROVIDER = "anthropic"
    ADAPTER_LABEL = "Claude Code CLI adapter"
    CLI_ENV_VAR = "CLAUDE_CODE_CLI_PATH"
    DEFAULT_BINARY = "claude"
    SUPPORTED_MODELS: dict[str, SupportedModelProfile] = {
        "claude-opus-5-6": SupportedModelProfile(
            reasoning_levels=("low", "medium", "high", "xhigh", "max"),
        ),
        "claude-opus-4-7": SupportedModelProfile(
            reasoning_levels=("low", "medium", "high", "xhigh", "max"),
        ),
        "claude-opus-4-6": SupportedModelProfile(
            reasoning_levels=("low", "medium", "high", "max"),
        ),
        "claude-sonnet-4-6": SupportedModelProfile(
            reasoning_levels=("low", "medium", "high", "max"),
        ),
        "claude-sonnet-4-5": SupportedModelProfile(),
        "claude-haiku-4-5": SupportedModelProfile(),
    }

    @classmethod
    @override
    def native_agent_class(cls) -> type[BaseAgent]:
        require_harbor("Claude Code native Harbor agent")
        from raidar.subject.agent.adapters.isolated_claude import IsolatedClaudeCode

        return IsolatedClaudeCode

    def __init__(self, config: AgentSpec) -> None:
        super().__init__(config)
        self._resolved_auth: ResolvedClaudeAuth | None = None

    def _resolve_auth(self) -> ResolvedClaudeAuth:
        if self._resolved_auth is not None:
            return self._resolved_auth
        self._resolved_auth = resolve_claude_auth()
        return self._resolved_auth

    @override
    def credential_environment_sources(self) -> dict[str, str]:
        env_sources = super().credential_environment_sources()
        try:
            auth = self._resolve_auth()
        except OSError:
            return env_sources
        if auth.source_kind in {"credentials-file", "keychain"}:
            return {}
        return env_sources

    @override
    def credential_file_sources(self) -> dict[str, Path]:
        try:
            auth = self._resolve_auth()
        except OSError:
            return {}
        if auth.source_kind != "credentials-file" or auth.credentials_path is None:
            return {}
        return {"CLAUDE_CREDENTIALS_FILE": auth.credentials_path}

    @override
    def _validate_credentials(self) -> None:
        mode = normalize_auth_mode(
            None,
            env_var=CLAUDE_AUTH_MODE_ENV,
            valid_modes=VALID_CLAUDE_AUTH_MODES,
        )
        if not self.resolved_credentials() and mode != "api" and is_keychain_auth_enabled():
            return
        super()._validate_credentials()

    @override
    def execution_metadata(self) -> dict[str, str | None]:
        auth = self._resolve_auth()
        return {
            "auth_mode": auth.resolved_mode,
            "auth_mode_requested": auth.requested_mode,
            "auth_source": auth.source_label,
            "credentials_path": str(auth.credentials_path) if auth.credentials_path else None,
        }
