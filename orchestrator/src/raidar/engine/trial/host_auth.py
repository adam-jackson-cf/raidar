"""Host session auth for file-backed Codex and Claude Code subscription logins."""

from __future__ import annotations

import os
from collections.abc import Mapping
from typing import TYPE_CHECKING

from raidar.engine.trial.agent_config import native_agent
from raidar.subject.agent.config import HARBOR_AGENT_NAMES, Harness
from raidar.subject.agent.native import credentials

if TYPE_CHECKING:
    from harbor.models.trial.config import AgentConfig

CODEX_AUTH_ENV = "CODEX_AUTH_JSON_PATH"
CLAUDE_AUTH_ENV = "CLAUDE_CREDENTIALS_PATH"
_SESSION_AUTH_ENV: Mapping[Harness, str] = {
    Harness.CODEX_CLI: CODEX_AUTH_ENV,
    Harness.CLAUDE_CODE: CLAUDE_AUTH_ENV,
}


def with_host_auth(config: AgentConfig, harness: Harness) -> AgentConfig:
    """Point a Harbor agent at its host file-backed session auth, if configured.

    Only the file path is passed (presence-checked); credential contents are
    never read here. Without a session file Harbor falls back to env-var auth.
    The workflow runner hands its env to every native turn, so every turn authenticates.
    """
    auth_env = _SESSION_AUTH_ENV.get(harness)
    name, _ = native_agent(config)
    if auth_env is None or name != HARBOR_AGENT_NAMES[harness]:
        return config
    host = credentials(harness, os.environ)
    if host.issue is not None:
        raise OSError(host.issue)
    if not host.session_used or host.session_file is None:
        return config
    return config.model_copy(update={"env": {**config.env, auth_env: str(host.session_file)}})
