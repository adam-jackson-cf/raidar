"""OpenCode under Harbor, isolated for OpenAI-compatible local MLX and API endpoints.

Mirrors CQT's containerized OpenCode protocol (``opencode.json`` with
``@ai-sdk/openai-compatible``, custom ``baseURL``, model aliasing, context/output limits,
``OPENCODE_FAKE_VCS=git``, and ``opencode run --format=json --thinking``) inside Raidar's
native-agent isolation boundary:

- refuses managed system configs under ``/etc/opencode`` and container-resident skills under
  ``~/.config/opencode/skills`` or ``/etc/opencode/skills``;
- refuses Harbor ``skills_dir`` and ``mcp_servers``;
- runs each turn with a fresh ``/tmp/opencode-home`` (``XDG_CONFIG_HOME``, ``XDG_CACHE_HOME``,
  ``OPENCODE_CONFIG``), references the API key via ``{env:OPENCODE_API_KEY}`` so no secret
  material is written to disk, and removes ``/tmp/opencode-home`` in ``finally``;
- persists only the session store under ``/logs/agent/opencode`` for ``--continue`` resume;
- extracts deterministic token usage and provider failures from ``opencode.txt`` via
  ``opencode_audit`` (pricing through Raidar's shared LiteLLM table; never self-reported cost).
"""

from __future__ import annotations

import base64
import json
import shlex
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Literal, override

from harbor.agents.installed.base import NonZeroAgentExitCodeError, with_prompt_template
from harbor.agents.installed.opencode import OpenCode, OpenCodeOptions
from harbor.environments.base import BaseEnvironment
from harbor.models.agent.context import AgentContext
from pydantic import Field

from raidar.subject.agent.adapters.instructions import (
    instructions_target,
    place_instructions_command,
)
from raidar.subject.agent.adapters.opencode_audit import (
    DEFAULT_LOCAL_API_KEY,
    OPENAI_API_KEY_ENV,
    OPENAI_BASE_URL_ENV,
    OPENCODE_API_KEY_ENV,
    OPENCODE_BASE_URL_ENV,
    OPENCODE_UPSTREAM_MODEL_ENV,
    STORE_DIR,
    STREAM_FILE,
    is_sole_bun_shutdown_epipe,
    opencode_last_message,
    opencode_session_audit,
    opencode_turn_usage,
    parse_terminal_stdout_event,
    resolve_opencode_base_url,
    scan_opencode_provider_events,
    strip_bun_shutdown_epipe,
)
from raidar.subject.agent.adapters.probe import parse_probe, probe_command
from raidar.subject.agent.protocol import (
    IsolationError,
    fixed_session_store,
    per_turn_accounting,
    refuse_harbor_native_inputs,
    stream_provider_failure,
)
from raidar.subject.agent.records import Credentials, StatePath

DEFAULT_CONTEXT_LIMIT = 131072
DEFAULT_OUTPUT_LIMIT = 16384
DEFAULT_PROVIDER_NPM = "@ai-sdk/openai-compatible"
MANAGED_CONFIGS = ("/etc/opencode/opencode.json", "/etc/opencode/config.json")
USER_SKILLS = '"$HOME/.config/opencode/skills"'
SYSTEM_SKILLS = "/etc/opencode/skills"
NVM = "[ -f ~/.nvm/nvm.sh ] && . ~/.nvm/nvm.sh"
FIXED_ENVIRONMENT = {
    "OPENCODE_DISABLE_AUTOUPDATE": "true",
    "OPENCODE_FAKE_VCS": "git",
}


class OpenCodeIsolationError(IsolationError):
    """The container or agent config would let host settings reach OpenCode."""


class IsolatedOpenCodeOptions(OpenCodeOptions):
    """Options accepted by ``IsolatedOpenCode`` from Raidar arm configs."""

    reasoning_effort: Literal["none", "minimal", "low", "medium", "high", "xhigh", "max"] | None = (
        Field(default=None, description="Reasoning effort / OpenCode variant.")
    )
    base_url: str | None = Field(
        default=None, description="OpenAI-compatible base URL (e.g. local MLX endpoint)."
    )
    upstream_model: str | None = Field(
        default=None, description="Optional upstream model ID mapped behind a local alias."
    )
    context_limit: int = Field(default=DEFAULT_CONTEXT_LIMIT, ge=1)
    output_limit: int = Field(default=DEFAULT_OUTPUT_LIMIT, ge=1)
    provider_npm: str = Field(default=DEFAULT_PROVIDER_NPM, min_length=1)


@dataclass(frozen=True, slots=True)
class _OpenCodeConfigSpec:
    provider_name: str
    model_id: str
    base_url: str | None
    context_limit: int = DEFAULT_CONTEXT_LIMIT
    output_limit: int = DEFAULT_OUTPUT_LIMIT
    provider_npm: str = DEFAULT_PROVIDER_NPM
    upstream_model: str | None = None
    reasoning_effort: str | None = None
    instructions_file: str | None = None
    api_key_expr: str = f"{{env:{OPENCODE_API_KEY_ENV}}}"


def _build_opencode_config(spec: _OpenCodeConfigSpec) -> dict[str, Any]:
    """Build an isolated ``opencode.json`` mirroring CQT's OpenAI-compatible protocol."""
    provider_options: dict[str, Any] = {"apiKey": spec.api_key_expr}
    if spec.base_url:
        provider_options["baseURL"] = spec.base_url

    model_entry: dict[str, Any] = {
        "name": spec.model_id,
        "limit": {
            "context": spec.context_limit,
            "output": spec.output_limit,
        },
    }
    if spec.upstream_model and spec.upstream_model != spec.model_id:
        model_entry["id"] = spec.upstream_model
    if spec.reasoning_effort:
        model_entry["options"] = {"reasoningEffort": spec.reasoning_effort}
        model_entry["variants"] = {
            spec.reasoning_effort: {"reasoningEffort": spec.reasoning_effort}
        }

    config: dict[str, Any] = {
        "$schema": "https://opencode.ai/config.json",
        "provider": {
            spec.provider_name: {
                "npm": spec.provider_npm,
                "name": spec.provider_name,
                "options": provider_options,
                "models": {spec.model_id: model_entry},
            }
        },
    }
    if spec.instructions_file:
        config["instructions"] = [spec.instructions_file]
    return config


def _split_provider_and_model(model_name: str | None) -> tuple[str, str]:
    if not model_name or "/" not in model_name:
        raise ValueError("Model name must be in the format provider/model_name")
    provider, model_id = model_name.split("/", 1)
    if not provider or not model_id:
        raise ValueError("Model name must be in the format provider/model_name")
    return provider, model_id


def _build_turn_env(
    api_key: str,
    *,
    config_dir: PurePosixPath,
    cache_dir: PurePosixPath,
    config_path: PurePosixPath,
    logs_dir: PurePosixPath,
) -> dict[str, str]:
    return {
        **FIXED_ENVIRONMENT,
        "XDG_CONFIG_HOME": config_dir.as_posix(),
        "XDG_CACHE_HOME": cache_dir.as_posix(),
        "XDG_DATA_HOME": (logs_dir / STORE_DIR / "xdg-data").as_posix(),
        "XDG_STATE_HOME": (logs_dir / STORE_DIR / "xdg-state").as_posix(),
        "OPENCODE_CONFIG": config_path.as_posix(),
        OPENCODE_API_KEY_ENV: api_key,
    }


def _write_config_command(
    config_json: str, config_path: PurePosixPath, cache_dir: PurePosixPath
) -> str:
    encoded = base64.b64encode(config_json.encode("utf-8")).decode("ascii")
    config_dir = shlex.quote(config_path.parent.as_posix())
    quoted_config = shlex.quote(config_path.as_posix())
    quoted_cache = shlex.quote(cache_dir.as_posix())
    return (
        f"mkdir -p {config_dir} {quoted_cache} && "
        f"printf %s {shlex.quote(encoded)} | base64 -d > {quoted_config} && "
        f"chmod 600 {quoted_config}"
    )


def _build_run_command(
    model_ref: str,
    instruction: str,
    *,
    effort: str | None,
    resume: bool,
    output_path: str,
) -> str:
    variant_flag = f"--variant {shlex.quote(effort)} " if effort else ""
    resume_flag = "--continue " if resume else ""
    return (
        f"{NVM}; "
        f"opencode run --model={shlex.quote(model_ref)} "
        f"--format=json {resume_flag}{variant_flag}--thinking "
        f"--dangerously-skip-permissions -- {shlex.quote(instruction)} "
        f"2>&1 </dev/null | stdbuf -oL tee {shlex.quote(output_path)}"
    )


def _isolation_record(opencode_home: str, effort: str | None) -> dict[str, Any]:
    return {
        "opencode_home": f"{opencode_home}: fresh isolated config and cache per turn",
        "refused_if_present": [*MANAGED_CONFIGS, "$HOME/.config/opencode/skills"],
        "environment": dict(FIXED_ENVIRONMENT),
        "flags": [f"--variant={effort}"] if effort else [],
    }


class IsolatedOpenCode(OpenCode):
    """Harbor's OpenCode agent with Raidar isolation and CQT OpenAI-compatible wiring."""

    _REMOTE_OPENCODE_HOME = PurePosixPath("/tmp/opencode-home")
    _REMOTE_CONFIG_DIR = _REMOTE_OPENCODE_HOME / "config"
    _REMOTE_CACHE_DIR = _REMOTE_OPENCODE_HOME / "cache"
    _REMOTE_CONFIG_PATH = _REMOTE_CONFIG_DIR / "opencode" / "opencode.json"

    options_model = IsolatedOpenCodeOptions
    options: IsolatedOpenCodeOptions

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
        self._placed_instructions_path: str | None = None
        self.harness_isolation: dict[str, Any] | None = None
        self.agent_process: dict[str, str | None] | None = None

    @property
    def opencode_home(self) -> str:
        return self._REMOTE_OPENCODE_HOME.as_posix()

    @property
    def isolation_options(self) -> IsolatedOpenCodeOptions:
        options = self.options
        if not isinstance(options, IsolatedOpenCodeOptions):
            raise OpenCodeIsolationError("IsolatedOpenCode was built without its options")
        return options

    def _resolved_upstream_model(self) -> str | None:
        return (
            self.isolation_options.upstream_model
            or self._get_env(OPENCODE_UPSTREAM_MODEL_ENV)
            or None
        )

    def _resolved_effort(self) -> str | None:
        return self.isolation_options.reasoning_effort or self.isolation_options.variant

    def _resolved_api_key(self, base_url: str | None) -> str:
        explicit = self._get_env(OPENCODE_API_KEY_ENV) or self._get_env(OPENAI_API_KEY_ENV) or ""
        if explicit.strip():
            return explicit.strip()
        if base_url:
            return DEFAULT_LOCAL_API_KEY
        raise OpenCodeIsolationError(
            "OpenCode requires OPENCODE_API_KEY, OPENAI_API_KEY, or an OpenAI-compatible "
            "OPENCODE_BASE_URL endpoint."
        )

    async def isolate(self, environment: BaseEnvironment) -> None:
        """Refuse unmanaged host configs/skills, reset /tmp/opencode-home, and probe."""
        refuse_harbor_native_inputs(
            error_type=OpenCodeIsolationError,
            skills_dir=self.skills_dir,
            skills_destination="~/.config/opencode/skills",
            mcp_servers=self.mcp_servers,
            mcp_destination="opencode.json; configure no MCP servers",
        )
        self._placed_instructions_path = None
        checks = " ".join(f'[ -e "{path}" ] && echo "{path}";' for path in MANAGED_CONFIGS)
        found = await self.exec_as_root(
            environment,
            command=f"{checks} rm -rf {shlex.quote(self.opencode_home)}",
        )
        managed = [line for line in (found.stdout or "").splitlines() if line.strip()]
        if managed:
            raise OpenCodeIsolationError(
                f"opencode applies {managed} regardless of XDG_CONFIG_HOME: remove them"
            )
        probe = await self.exec_as_agent(
            environment,
            command=probe_command(NVM, (USER_SKILLS, SYSTEM_SKILLS)),
            env={"XDG_CONFIG_HOME": self._REMOTE_CONFIG_DIR.as_posix()},
        )
        facts, host_skills = parse_probe(probe.stdout or "")
        if host_skills:
            raise OpenCodeIsolationError(
                f"container holds host opencode skills ({host_skills}): remove them from the image"
            )
        if self._instructions is not None:
            target = instructions_target(self._instructions_path, self.opencode_home)
            await self.exec_as_agent(
                environment,
                command=place_instructions_command(target, self._instructions),
                env={"XDG_CONFIG_HOME": self._REMOTE_CONFIG_DIR.as_posix()},
            )
            self._placed_instructions_path = target
        self.agent_process = facts
        self.harness_isolation = _isolation_record(self.opencode_home, self._resolved_effort())

    def _build_turn_config(self, provider: str, model_id: str, base_url: str | None) -> str:
        opts = self.isolation_options
        cfg = _build_opencode_config(
            _OpenCodeConfigSpec(
                provider_name=provider,
                model_id=model_id,
                base_url=base_url,
                context_limit=opts.context_limit,
                output_limit=opts.output_limit,
                provider_npm=opts.provider_npm,
                upstream_model=self._resolved_upstream_model(),
                reasoning_effort=self._resolved_effort(),
                instructions_file=self._placed_instructions_path,
            )
        )
        if self._opencode_config:
            cfg = self._deep_merge(cfg, dict(self._opencode_config))
        return json.dumps(cfg, indent=2)

    @override
    @with_prompt_template
    async def run(
        self,
        instruction: str,
        environment: BaseEnvironment,
        context: AgentContext,
    ) -> None:
        self._instruction = instruction
        provider, model_id = _split_provider_and_model(self.model_name)
        base_url = resolve_opencode_base_url(
            self._get_env,
            explicit=self.isolation_options.base_url,
        )
        api_key = self._resolved_api_key(base_url)
        await self.isolate(environment)

        config_json = self._build_turn_config(provider, model_id, base_url)
        run_cmd = _build_run_command(
            f"{provider}/{model_id}",
            instruction,
            effort=self._resolved_effort(),
            resume=self._resume,
            output_path=(self.environment_logs_dir / STREAM_FILE).as_posix(),
        )
        turn_env = _build_turn_env(
            api_key,
            config_dir=self._REMOTE_CONFIG_DIR,
            cache_dir=self._REMOTE_CACHE_DIR,
            config_path=self._REMOTE_CONFIG_PATH,
            logs_dir=self.environment_logs_dir,
        )
        try:
            await self.exec_as_agent(
                environment,
                command=_write_config_command(
                    config_json, self._REMOTE_CONFIG_PATH, self._REMOTE_CACHE_DIR
                ),
            )
            await self.exec_as_agent(
                environment,
                command=run_cmd,
                env=turn_env,
            )
        finally:
            await self.exec_as_agent(
                environment,
                command=f"rm -rf {shlex.quote(self.opencode_home)}",
            )

        messages = self._error_messages()
        if messages:
            raise NonZeroAgentExitCodeError(
                "OpenCode emitted error event(s): " + "; ".join(messages[:3])
            )

    @override
    def populate_context_post_run(self, context: AgentContext) -> None:
        """Write ATIF trajectory via Harbor, then populate deterministic turn usage."""
        super().populate_context_post_run(context)
        usage = opencode_turn_usage(self.logs_dir, model_name=self.model_name)
        context.n_input_tokens = usage.input if usage else None
        context.n_cache_tokens = usage.cached if usage else None
        context.n_output_tokens = usage.output if usage else None
        context.cost_usd = usage.cost_usd if usage else None

    def process_facts(self) -> dict[str, str | None] | None:
        return self.agent_process

    accounting = staticmethod(per_turn_accounting)

    def last_message(self, turn_dir: Path) -> str | None:
        return opencode_last_message(turn_dir)

    session_store = fixed_session_store(STORE_DIR)

    def session_audit(self, turn_dir: Path) -> dict[str, Any]:
        return opencode_session_audit(turn_dir, version=self.version())

    def provider_failure(self, turn_dir: Path) -> dict[str, str] | None:
        return stream_provider_failure(
            turn_dir,
            STREAM_FILE,
            scan_opencode_provider_events,
            preprocess=strip_bun_shutdown_epipe,
        )

    def terminal_event(self, turn_dir: Path) -> tuple[str, str]:
        """Return ``(event_type, reason)`` for the final JSON event in ``opencode.txt``."""
        stream_path = turn_dir / STREAM_FILE
        if not stream_path.is_file():
            return "", ""
        text = stream_path.read_text(encoding="utf-8", errors="replace")
        if is_sole_bun_shutdown_epipe(text):
            return "", ""
        return parse_terminal_stdout_event(text)

    @classmethod
    def credentials(cls, env: Mapping[str, str]) -> Credentials:
        """An API key or a configured OpenAI-compatible local base URL."""
        if any(
            (env.get(name) or "").strip()
            for name in (
                OPENCODE_API_KEY_ENV,
                OPENAI_API_KEY_ENV,
                OPENCODE_BASE_URL_ENV,
                OPENAI_BASE_URL_ENV,
            )
        ):
            return Credentials(None)
        return Credentials(
            "no credential or endpoint: set OPENCODE_API_KEY, OPENAI_API_KEY, or OPENCODE_BASE_URL"
        )

    @classmethod
    def state_paths(cls) -> tuple[StatePath, ...]:
        return (
            StatePath("${RAIDAR_OPENCODE_HOME:-/tmp/opencode-home}", "opencode-home", "dir"),
            StatePath("$HOME_DIR/.config/opencode", "opencode-config", "dir"),
            StatePath("$HOME_DIR/.local/share/opencode", "opencode-data", "dir"),
        )
