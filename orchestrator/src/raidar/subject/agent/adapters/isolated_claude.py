"""Claude Code under Harbor, kept apart from its home and its container (design section 4).

Harbor's installed ``ClaudeCode`` agent runs ``claude --print`` (``--continue`` on a resumed turn)
with ``CLAUDE_CONFIG_DIR=/logs/agent/sessions``, which is also where claude keeps the session
transcripts the next turn resumes from, so the home is kept between the turns of a session.
``IsolatedClaudeCode`` applies the agent definition's isolation on top, on every command it runs,
first turn and resumed (factory-x-loops ``harness/claude_code.py``, adapted to Harbor):

- a container with a managed settings, managed MCP or managed ``CLAUDE.md`` file under
  ``/etc/claude-code`` is refused: claude applies them whatever ``CLAUDE_CONFIG_DIR`` is;
- Harbor copies the container user's ``~/.claude/skills`` into the home before every command, so
  a container that has any is refused; a Harbor ``skills_dir``, ``memory_dir``, MCP servers or
  native settings file, which Harbor would put into the home, are refused too;
- a session's first turn starts from a home created for it (an earlier one is removed); a resumed
  turn keeps the transcripts and removes any skills, plugins, commands, agents, hooks, settings
  and ``CLAUDE.md`` found in the home. The sign-in is the credential environment Raidar hands the
  turn (``ANTHROPIC_API_KEY`` / ``CLAUDE_CODE_OAUTH_TOKEN``), not a file in the home;
- the command carries ``--setting-sources user,project,local`` (the user level is the empty home)
  and ``--strict-mcp-config``, and runs with ``DISABLE_AUTOUPDATER=1`` so the baked-in release is
  what is measured. Harbor's own ``--permission-mode=bypassPermissions`` stays: the trial
  container is the sandbox.

Before the command it reads, as the agent user with the command's shell start-up, what the agent
process runs with: user, ``PATH`` and ``TMPDIR``. After a turn ``harness_isolation`` holds what
was applied and ``agent_process`` what the process ran with.

Claude counts usage per call: each turn's usage is read from its own stream's ``result`` envelope
and the session total is the sum of the turns (``accounting``).
"""

from __future__ import annotations

import asyncio
import os
import shlex
import tempfile
from collections.abc import Callable, Mapping
from pathlib import Path, PurePosixPath
from typing import Any, override

from harbor.agents.installed.claude_code import ClaudeCode
from harbor.environments.base import BaseEnvironment
from harbor.models.agent.context import AgentContext

from raidar.subject.agent.adapters.claude_audit import (
    SESSIONS_DIR,
    claude_last_message,
    claude_provider_failure,
    claude_session_audit,
    claude_turn_usage,
)
from raidar.subject.agent.adapters.claude_auth import (
    ANTHROPIC_API_KEY_ENV,
    ANTHROPIC_AUTH_TOKEN_ENV,
    CLAUDE_AUTH_MODE_ENV,
    CLAUDE_CONFIG_DIR_ENV,
    CLAUDE_CREDENTIALS_PATH_ENV,
    CLAUDE_FORCE_OAUTH_ENV,
    CLAUDE_KEYCHAIN_AUTH_ENV,
    CLAUDE_KEYCHAIN_SERVICE_ENV,
    CLAUDE_OAUTH_TOKEN_ENV,
    CREDENTIALS_FILENAME,
    claude_credentials_path,
    has_file_backed_claude_auth,
    is_keychain_auth_enabled,
    read_claude_keychain_credentials,
    resolve_claude_auth,
)
from raidar.subject.agent.adapters.instructions import (
    instructions_target,
    place_instructions_command,
)
from raidar.subject.agent.adapters.probe import parse_probe, probe_command
from raidar.subject.agent.protocol import (
    IsolationError,
    fixed_session_store,
    per_turn_accounting,
    refuse_harbor_native_inputs,
)
from raidar.subject.agent.records import Credentials, StatePath

MANAGED_FILES = (
    "/etc/claude-code/managed-settings.json",
    "/etc/claude-code/managed-mcp.json",
    "/etc/claude-code/CLAUDE.md",
)
ISOLATION_FLAGS = ("--setting-sources", "user,project,local", "--strict-mcp-config")
FIXED_ENVIRONMENT = {"DISABLE_AUTOUPDATER": "1"}
STARTUP = 'export PATH="$HOME/.local/bin:$PATH"'
"""Harbor's claude command puts ``~/.local/bin`` first; the process facts are read after it."""
USER_SKILLS = '"$HOME/.claude/skills"'
HOME_ARTIFACTS = (
    "skills",
    "plugins",
    "commands",
    "agents",
    "hooks",
    "settings.json",
    "settings.local.json",
    "CLAUDE.md",
    CREDENTIALS_FILENAME,
)
"""What claude would read from the home as skills, instructions, settings or stale credentials."""
CREDENTIAL_NAMES = (ANTHROPIC_API_KEY_ENV, ANTHROPIC_AUTH_TOKEN_ENV, CLAUDE_OAUTH_TOKEN_ENV)
"""Harbor's claude-code agent signs in with an API key, an auth token or a subscription token."""
_AUTH_ENV_KEYS = (
    CLAUDE_AUTH_MODE_ENV,
    CLAUDE_FORCE_OAUTH_ENV,
    CLAUDE_CREDENTIALS_PATH_ENV,
    CLAUDE_CONFIG_DIR_ENV,
    CLAUDE_KEYCHAIN_AUTH_ENV,
    CLAUDE_KEYCHAIN_SERVICE_ENV,
    CLAUDE_OAUTH_TOKEN_ENV,
    ANTHROPIC_API_KEY_ENV,
    ANTHROPIC_AUTH_TOKEN_ENV,
)


class ClaudeIsolationError(IsolationError):
    """The container or the agent's configuration would let host settings reach claude."""


def _collect_host_auth_env(get_env: Callable[[str], str | None]) -> dict[str, str]:
    return {key: value for key in _AUTH_ENV_KEYS if (value := get_env(key)) is not None}


def _check_explicit_credentials(raw: str) -> tuple[Path, bool]:
    expanded = Path(raw).expanduser()
    return expanded, has_file_backed_claude_auth(expanded)


def _write_keychain_credentials_file(stage_dir: str, raw: bytes) -> Path:
    stage_path = Path(stage_dir) / CREDENTIALS_FILENAME
    fd = os.open(stage_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, raw)
    finally:
        os.close(fd)
    return stage_path


def _refuse_claude_native_inputs(
    skills_dir: Any, mcp_servers: Any, memory_dir: Any, config_source: Any
) -> None:
    refuse_harbor_native_inputs(
        error_type=ClaudeIsolationError,
        skills_dir=skills_dir,
        skills_destination="CLAUDE_CONFIG_DIR",
        mcp_servers=mcp_servers,
        mcp_destination="CLAUDE_CONFIG_DIR",
    )
    if memory_dir:
        raise ClaudeIsolationError("a Harbor memory_dir would be copied into CLAUDE_CONFIG_DIR")
    if config_source is not None:
        raise ClaudeIsolationError("a Harbor native config would be applied as --settings")


def _prepare_claude_command(claude_home: str, *, resume: bool) -> str:
    """The root command: report managed files, then clean the home for this turn."""
    home = shlex.quote(claude_home)
    if resume:
        clean = "rm -rf " + " ".join(f"{home}/{name}" for name in HOME_ARTIFACTS)
    else:
        clean = f"rm -rf {home}"
    checks = " ".join(f'[ -e "{path}" ] && echo "{path}";' for path in MANAGED_FILES)
    return f"{checks} {clean}"


def _claude_isolation_record(claude_home: str, *, resume: bool) -> dict[str, Any]:
    state = "kept for the session, host-readable files removed" if resume else "created"
    return {
        "claude_config_dir": (
            f"{claude_home}: {state}; sign-in from the turn's credential environment"
        ),
        "refused_if_present": [*MANAGED_FILES, "$HOME/.claude/skills"],
        "environment": dict(FIXED_ENVIRONMENT),
        "flags": list(ISOLATION_FLAGS),
    }


class IsolatedClaudeCode(ClaudeCode):
    """Harbor's claude-code agent with the agent definition's isolation (module docstring)."""

    _REMOTE_SECRETS_DIR = PurePosixPath("/tmp/claude-secrets")
    _REMOTE_CREDENTIALS_PATH = _REMOTE_SECRETS_DIR / CREDENTIALS_FILENAME

    def __init__(
        self,
        *args: Any,
        instructions: str | None = None,
        instructions_path: str | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(*args, **kwargs)
        self._instructions = instructions
        self._instructions_path = instructions_path
        self._subscription_staged = False
        self._auth_source_label: str | None = None
        self.harness_isolation: dict[str, Any] | None = None
        self.agent_process: dict[str, str | None] | None = None

    @property
    def claude_home(self) -> str:
        return (self.environment_logs_dir / SESSIONS_DIR).as_posix()

    async def _upload_isolated_credentials(
        self, environment: BaseEnvironment, source: Path
    ) -> None:
        secrets_dir = shlex.quote(self._REMOTE_SECRETS_DIR.as_posix())
        remote_creds = shlex.quote(self._REMOTE_CREDENTIALS_PATH.as_posix())
        home = shlex.quote(self.claude_home)
        link_target = shlex.quote(f"{self.claude_home}/{CREDENTIALS_FILENAME}")
        await self.exec_as_agent(
            environment,
            command=f"mkdir -p {secrets_dir} {home} && chmod 700 {secrets_dir}",
        )
        await environment.upload_file(source, self._REMOTE_CREDENTIALS_PATH.as_posix())
        if environment.default_user is not None:
            owner = shlex.quote(str(environment.default_user))
            await self.exec_as_root(
                environment,
                command=f"chown {owner} {remote_creds} && chmod 600 {remote_creds}",
            )
        else:
            await self.exec_as_agent(environment, command=f"chmod 600 {remote_creds}")
        await self.exec_as_agent(
            environment,
            command=f"ln -sf {remote_creds} {link_target}",
        )

    async def _upload_keychain_credentials(
        self, environment: BaseEnvironment, service: str
    ) -> None:
        raw = read_claude_keychain_credentials(service)
        with tempfile.TemporaryDirectory(prefix="raidar-claude-auth-") as stage_dir:
            stage_path = _write_keychain_credentials_file(stage_dir, raw)
            await self._upload_isolated_credentials(environment, stage_path)

    async def _stage_subscription_credentials(self, environment: BaseEnvironment) -> bool:
        auth_env = _collect_host_auth_env(self._get_env)
        explicit = auth_env.get(CLAUDE_CREDENTIALS_PATH_ENV, "").strip()
        if not explicit and not is_keychain_auth_enabled(auth_env):
            return False
        try:
            resolved = resolve_claude_auth(auth_env)
        except OSError as exc:
            if explicit:
                expanded, valid = await asyncio.to_thread(_check_explicit_credentials, explicit)
                if not valid:
                    raise ClaudeIsolationError(
                        "CLAUDE_CREDENTIALS_PATH does not point to valid Claude Code credentials: "
                        f"{expanded}"
                    ) from exc
            raise
        if resolved.credentials_path is not None:
            await self._upload_isolated_credentials(environment, resolved.credentials_path)
            self._auth_source_label = resolved.source_label
            return True
        if resolved.keychain_service is not None:
            await self._upload_keychain_credentials(environment, resolved.keychain_service)
            self._auth_source_label = resolved.source_label
            return True
        return False

    async def _cleanup_subscription_credentials(self, environment: BaseEnvironment) -> None:
        secrets_dir = shlex.quote(self._REMOTE_SECRETS_DIR.as_posix())
        link_target = shlex.quote(f"{self.claude_home}/{CREDENTIALS_FILENAME}")
        await self.exec_as_agent(
            environment,
            command=f"rm -rf {secrets_dir} {link_target}",
        )

    @override
    async def run(
        self, instruction: str, environment: BaseEnvironment, context: AgentContext
    ) -> None:
        self._subscription_staged = False
        self._auth_source_label = None
        await self.isolate(environment)
        staged = await self._stage_subscription_credentials(environment)
        self._subscription_staged = staged
        if staged and self.harness_isolation is not None:
            self.harness_isolation = {
                **self.harness_isolation,
                "auth_source": self._auth_source_label,
            }
        try:
            await super().run(instruction, environment, context)
        finally:
            self._subscription_staged = False
            if staged:
                await self._cleanup_subscription_credentials(environment)

    async def isolate(self, environment: BaseEnvironment) -> None:
        """Refuse what the home cannot keep out, clean the home and fix the flags."""
        _refuse_claude_native_inputs(
            self.skills_dir, self.mcp_servers, self.options.memory_dir, self.config_source
        )
        found = await self.exec_as_root(
            environment, command=_prepare_claude_command(self.claude_home, resume=self._resume)
        )
        managed = [line for line in (found.stdout or "").splitlines() if line.strip()]
        if managed:
            raise ClaudeIsolationError(
                f"claude applies {managed} whatever CLAUDE_CONFIG_DIR is: remove them from the "
                "image"
            )
        probe = await self.exec_as_agent(
            environment,
            command=probe_command(STARTUP, (USER_SKILLS,)),
            env={"CLAUDE_CONFIG_DIR": self.claude_home},
        )
        facts, host_skills = parse_probe(probe.stdout or "")
        if host_skills:
            raise ClaudeIsolationError(
                f"Harbor would copy the container user's ~/.claude/skills ({host_skills}) into "
                "CLAUDE_CONFIG_DIR: remove them from the image"
            )
        if self._instructions is not None:
            await self.exec_as_agent(
                environment,
                command=place_instructions_command(
                    instructions_target(self._instructions_path, self.claude_home),
                    self._instructions,
                ),
                env={"CLAUDE_CONFIG_DIR": self.claude_home},
            )
        self.agent_process = facts
        self.harness_isolation = _claude_isolation_record(self.claude_home, resume=self._resume)

    @override
    def build_cli_flags(self) -> str:
        base = super().build_cli_flags()
        return " ".join([*([base] if base else []), *map(shlex.quote, ISOLATION_FLAGS)])

    @override
    def _resolve_auth_env(self) -> dict[str, str]:
        if self._subscription_staged:
            return dict(FIXED_ENVIRONMENT)
        return {**super()._resolve_auth_env(), **FIXED_ENVIRONMENT}

    @override
    def populate_context_post_run(self, context: AgentContext) -> None:
        """Harbor's trajectory over the whole transcript store, but the turn's own usage.

        Harbor sums the store, which holds every turn of the session; the turn's tokens are the
        ``result`` envelopes of its own stream. Without one the turn's usage is unknown.
        """
        super().populate_context_post_run(context)
        usage = claude_turn_usage(self.logs_dir)
        context.n_input_tokens = usage.input if usage else None
        context.n_cache_tokens = usage.cached if usage else None
        context.n_output_tokens = usage.output if usage else None
        context.cost_usd = usage.cost_usd if usage else None

    def process_facts(self) -> dict[str, str | None] | None:
        return self.agent_process

    accounting = staticmethod(per_turn_accounting)

    def last_message(self, turn_dir: Path) -> str | None:
        return claude_last_message(turn_dir)

    session_store = fixed_session_store(SESSIONS_DIR)

    def session_audit(self, turn_dir: Path) -> dict[str, Any]:
        return claude_session_audit(turn_dir)

    def provider_failure(self, turn_dir: Path) -> dict[str, str] | None:
        return claude_provider_failure(turn_dir)

    @classmethod
    def credentials(cls, env: Mapping[str, str]) -> Credentials:
        """API key, OAuth token, file-backed subscription cache, or opt-in Keychain."""
        cred_path = claude_credentials_path(env)
        present = has_file_backed_claude_auth(cred_path)
        try:
            resolved = resolve_claude_auth(env)
        except (OSError, ValueError) as exc:
            return Credentials(
                str(exc),
                cred_path if present else None,
                present,
                False,
                CLAUDE_AUTH_MODE_ENV,
            )
        used = resolved.source_kind == "credentials-file"
        session_file = resolved.credentials_path if used else (cred_path if present else None)
        return Credentials(None, session_file, present, used, CLAUDE_AUTH_MODE_ENV)

    @classmethod
    def state_paths(cls) -> tuple[StatePath, ...]:
        return (
            StatePath("${RAIDAR_CLAUDE_CONFIG_DIR:-$LOGS_DIR/sessions}", "claude-config", "dir"),
            StatePath("$HOME_DIR/.claude", "claude-config", "dir"),
            StatePath("$HOME_DIR/.claude.json", "claude.json", "file"),
        )
