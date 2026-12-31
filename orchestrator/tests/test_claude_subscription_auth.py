"""Local subscription auth for Claude Code and Codex: isolated staging and zero secret leakage."""

from __future__ import annotations

import asyncio
import ctypes
import hashlib
import json
import stat
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from harbor.models.agent.context import AgentContext
from harbor.models.trial.config import AgentConfig

from raidar.engine.trial.host_auth import CLAUDE_AUTH_ENV, CODEX_AUTH_ENV, with_host_auth
from raidar.subject.agent.config import AgentSpec, Harness, ModelTarget
from raidar.subject.agent.native import adapter_class_for_harness, credentials
from raidar.subject.agent.protocol import IsolationError
from raidar.subject.workflow.runner import WorkflowRunner
from tests.native_support import native_agent

ClaudeCodeCliAdapter = adapter_class_for_harness(Harness.CLAUDE_CODE)
SECRET_CANARY = "sk-ant-oat01-CANARY-SUBSCRIPTION-SECRET-9f8e7d6c5b4a"
CODEX_CANARY = "eyJhbGciOiJSUzI1NiJ9.CODEX-CANARY-SECRET-1a2b3c4d"
CLAUDE_ENV_KEYS = (
    "CLAUDE_CODE_CLI_PATH",
    "ANTHROPIC_API_KEY",
    "ANTHROPIC_AUTH_TOKEN",
    "CLAUDE_CODE_OAUTH_TOKEN",
    "CLAUDE_AUTH_MODE",
    "CLAUDE_FORCE_OAUTH",
    "CLAUDE_CREDENTIALS_PATH",
    "CLAUDE_CONFIG_DIR",
    "CLAUDE_KEYCHAIN_AUTH",
    "CLAUDE_KEYCHAIN_SERVICE",
)


def _write_claude_creds(path: Path, payload: dict[str, Any] | str | None = None) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(payload, str):
        path.write_text(payload, encoding="utf-8")
    else:
        data = (
            payload
            if payload is not None
            else {
                "claudeAiOauth": {
                    "accessToken": SECRET_CANARY,
                    "refreshToken": f"refresh-{SECRET_CANARY}",
                    "subscriptionType": "max",
                }
            }
        )
        path.write_text(json.dumps(data), encoding="utf-8")
    return path


def _clear_claude_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in CLAUDE_ENV_KEYS:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("CLAUDE_CODE_CLI_PATH", sys.executable)


def _claude_adapter(model: str = "claude-opus-5-6", effort: str | None = "medium") -> Any:
    return ClaudeCodeCliAdapter(
        AgentSpec(
            harness=Harness.CLAUDE_CODE,
            model=ModelTarget(provider="anthropic", name=model, reasoning_effort=effort),
        )
    )


class SubscriptionClaudeEnvironment:
    """Records exec calls and file uploads (checking file mode and capturing uploaded bytes)."""

    capabilities = SimpleNamespace(mounted=True)

    def __init__(self, *, default_user: str | None = "agent", fail_run: bool = False) -> None:
        self.default_user = default_user
        self.fail_run = fail_run
        self.calls: list[dict[str, Any]] = []
        self.uploads: list[tuple[Path, str, int, bytes]] = []

    async def upload_file(self, source: Path, target: str) -> None:
        mode = stat.S_IMODE(source.stat().st_mode)
        self.uploads.append((source, target, mode, source.read_bytes()))

    async def exec(self, command: str, **kwargs: Any) -> Any:
        self.calls.append({"command": command, **kwargs})
        stdout = ""
        if "SKILL.md" in command and "claude --verbose" not in command:
            stdout = "user=agent\npath=/usr/bin\ntmpdir=\n"
        if "claude --verbose" in command and self.fail_run:
            raise RuntimeError("claude run interrupted")
        return SimpleNamespace(return_code=0, stdout=stdout, stderr="")

    def commands(self, needle: str) -> list[dict[str, Any]]:
        return [call for call in self.calls if needle in call["command"]]


# --- host credential resolution & adapter modes ----------------------------------------------


def test_claude_file_backed_subscription_auth_precedence_and_modes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _clear_claude_env(monkeypatch)
    creds_path = _write_claude_creds(tmp_path / ".claude" / ".credentials.json")
    monkeypatch.setenv("HOME", str(tmp_path))

    # auto prefers local subscription credentials over API key
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-api-unused")
    adapter = _claude_adapter()
    adapter.validate()
    assert adapter.credential_file_sources() == {"CLAUDE_CREDENTIALS_FILE": creds_path}
    assert adapter.credential_environment_sources() == {}
    meta = adapter.execution_metadata()
    assert meta == {
        "auth_mode": "oauth",
        "auth_mode_requested": "auto",
        "auth_source": "file-backed Claude Code subscription cache",
        "credentials_path": str(creds_path),
    }
    assert SECRET_CANARY not in json.dumps(meta)

    # explicit api mode ignores file-backed credentials and uses API key
    monkeypatch.setenv("CLAUDE_AUTH_MODE", "api")
    api_adapter = _claude_adapter()
    api_adapter.validate()
    assert api_adapter.credential_file_sources() == {}
    assert api_adapter.credential_environment_sources() == {
        "ANTHROPIC_API_KEY": "sk-ant-api-unused"
    }
    assert api_adapter.execution_metadata()["auth_mode"] == "api"

    # explicit subscription mode accepts file-backed credentials
    monkeypatch.setenv("CLAUDE_AUTH_MODE", "subscription")
    sub_adapter = _claude_adapter()
    sub_adapter.validate()
    assert sub_adapter.execution_metadata()["auth_mode"] == "oauth"
    assert sub_adapter.execution_metadata()["auth_mode_requested"] == "subscription"


def test_claude_auth_errors_and_invalid_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _clear_claude_env(monkeypatch)
    monkeypatch.setenv("HOME", str(tmp_path))

    # Invalid auth mode
    bad_mode = credentials(Harness.CLAUDE_CODE, {"CLAUDE_AUTH_MODE": "invalid"})
    assert "Unsupported CLAUDE_AUTH_MODE" in str(bad_mode.issue)

    # API mode without API key or auth token
    missing_api = credentials(Harness.CLAUDE_CODE, {"CLAUDE_AUTH_MODE": "api"})
    assert "ANTHROPIC_API_KEY" in str(missing_api.issue)

    # OAuth mode with CLAUDE_CODE_OAUTH_TOKEN succeeds
    token_ok = credentials(
        Harness.CLAUDE_CODE,
        {"CLAUDE_AUTH_MODE": "oauth", "CLAUDE_CODE_OAUTH_TOKEN": "tok"},
    )
    assert token_ok.issue is None
    assert not token_ok.session_used

    # Unusable credentials files are rejected cleanly
    for name, body in (
        ("empty.json", "{}"),
        ("bad.json", "{broken"),
        ("list.json", "[]"),
        ("empty_oauth.json", json.dumps({"claudeAiOauth": {}})),
    ):
        bad_file = _write_claude_creds(tmp_path / name, body)
        found = credentials(
            Harness.CLAUDE_CODE,
            {"CLAUDE_CREDENTIALS_PATH": str(bad_file), "CLAUDE_AUTH_MODE": "subscription"},
        )
        assert found.issue is not None
        assert not found.session_present

    # Flat credentials dict without nested claudeAiOauth key is also accepted
    flat_creds = _write_claude_creds(tmp_path / "flat.json", {"accessToken": "flat-tok"})
    assert credentials(
        Harness.CLAUDE_CODE, {"CLAUDE_CREDENTIALS_PATH": str(flat_creds)}
    ).session_used

    # CLAUDE_CONFIG_DIR resolves .credentials.json inside it
    cfg_dir = tmp_path / "custom-claude"
    cfg_creds = _write_claude_creds(cfg_dir / ".credentials.json")
    found = credentials(Harness.CLAUDE_CODE, {"CLAUDE_CONFIG_DIR": str(cfg_dir)})
    assert found.issue is None
    assert found.session_file == cfg_creds
    assert found.session_present
    assert found.session_used


def test_claude_keychain_opt_in_adapter_validation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _clear_claude_env(monkeypatch)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("CLAUDE_KEYCHAIN_AUTH", "1")
    adapter = _claude_adapter()

    adapter.validate()

    assert adapter.credential_file_sources() == {}
    assert adapter.credential_environment_sources() == {}
    assert adapter.execution_metadata()["auth_source"] == "macOS Keychain Claude Code subscription"


# --- isolated staging, cleanup & zero secret leakage -----------------------------------------


@pytest.mark.parametrize("resume", [False, True], ids=["first-turn", "resumed-turn"])
def test_isolated_claude_stages_subscription_file_drops_api_key_and_wipes_secrets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, resume: bool
) -> None:
    _clear_claude_env(monkeypatch)
    creds_path = _write_claude_creds(tmp_path / "host-claude" / ".credentials.json")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-should-not-be-passed")
    monkeypatch.setenv("CLAUDE_CREDENTIALS_PATH", str(creds_path))
    env = SubscriptionClaudeEnvironment()
    agent = native_agent(Harness.CLAUDE_CODE, tmp_path / "logs")

    send = agent.resume if resume else agent.run
    asyncio.run(send("solve the task", env, AgentContext()))

    # Uploaded to isolated /tmp/claude-secrets, chowned, chmod 600, symlinked into CLAUDE_CONFIG_DIR
    assert len(env.uploads) == 1
    src, remote_target, _, uploaded_bytes = env.uploads[0]
    assert src == creds_path
    assert remote_target == "/tmp/claude-secrets/.credentials.json"
    assert SECRET_CANARY.encode("utf-8") in uploaded_bytes

    (chown_call,) = env.commands("chown agent /tmp/claude-secrets/.credentials.json")
    assert "chmod 600 /tmp/claude-secrets/.credentials.json" in chown_call["command"]
    assert chown_call["user"] == "root"
    assert env.commands(
        "ln -sf /tmp/claude-secrets/.credentials.json /logs/agent/sessions/.credentials.json"
    )

    # Container exec env drops API keys and never carries the canary secret or host file path
    (run_call,) = env.commands("claude --verbose")
    assert "ANTHROPIC_API_KEY" not in run_call["env"]
    assert "CLAUDE_CODE_OAUTH_TOKEN" not in run_call["env"]
    assert "CLAUDE_CREDENTIALS_PATH" not in run_call["env"]
    assert run_call["env"]["DISABLE_AUTOUPDATER"] == "1"

    # Cleanup ALWAYS removes both /tmp/claude-secrets and the symlink before returning
    assert env.calls[-1]["command"].endswith(
        "rm -rf /tmp/claude-secrets /logs/agent/sessions/.credentials.json"
    )

    # Zero secret leakage into commands, exec envs, or harness_isolation
    for call in env.calls:
        assert SECRET_CANARY not in call["command"]
        assert SECRET_CANARY not in json.dumps(call.get("env") or {})
    assert agent.harness_isolation is not None
    assert agent.harness_isolation["auth_source"] == "file-backed Claude Code subscription cache"
    assert SECRET_CANARY not in json.dumps(agent.harness_isolation)


def test_isolated_claude_cleans_up_staged_credentials_even_when_run_fails_and_without_default_user(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _clear_claude_env(monkeypatch)
    creds_path = _write_claude_creds(tmp_path / ".credentials.json")
    monkeypatch.setenv("CLAUDE_CREDENTIALS_PATH", str(creds_path))
    env = SubscriptionClaudeEnvironment(default_user=None, fail_run=True)
    agent = native_agent(Harness.CLAUDE_CODE, tmp_path / "logs")

    with pytest.raises(RuntimeError, match="claude run interrupted"):
        asyncio.run(agent.run("task", env, AgentContext()))

    assert env.commands("chmod 600 /tmp/claude-secrets/.credentials.json")
    assert env.calls[-1]["command"].endswith(
        "rm -rf /tmp/claude-secrets /logs/agent/sessions/.credentials.json"
    )


def test_isolated_claude_refuses_invalid_credentials_path_without_leaking_contents(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _clear_claude_env(monkeypatch)
    bad = tmp_path / "bad.json"
    bad.write_text(f"corrupt-{SECRET_CANARY}", encoding="utf-8")
    monkeypatch.setenv("CLAUDE_CREDENTIALS_PATH", str(bad))
    env = SubscriptionClaudeEnvironment()
    agent = native_agent(Harness.CLAUDE_CODE, tmp_path / "logs")

    with pytest.raises(IsolationError, match="CLAUDE_CREDENTIALS_PATH") as exc_info:
        asyncio.run(agent.run("task", env, AgentContext()))

    assert SECRET_CANARY not in str(exc_info.value)
    assert env.uploads == []


def test_isolated_claude_honors_api_and_oauth_token_modes_over_exported_credentials_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _clear_claude_env(monkeypatch)
    creds_path = _write_claude_creds(tmp_path / ".credentials.json")
    monkeypatch.setenv("CLAUDE_CREDENTIALS_PATH", str(creds_path))
    monkeypatch.setenv("CLAUDE_AUTH_MODE", "api")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-explicit-api")
    env = SubscriptionClaudeEnvironment()
    agent = native_agent(Harness.CLAUDE_CODE, tmp_path / "logs-api")

    asyncio.run(agent.run("task", env, AgentContext()))

    assert env.uploads == []
    run_call = env.commands("claude --verbose --output-format=stream-json")[-1]
    assert run_call["env"]["ANTHROPIC_API_KEY"] == "sk-ant-explicit-api"
    assert agent.harness_isolation is not None
    assert "auth_source" not in agent.harness_isolation

    monkeypatch.setenv("CLAUDE_AUTH_MODE", "oauth")
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "oauth-token-explicit")
    env_oauth = SubscriptionClaudeEnvironment()
    agent_oauth = native_agent(Harness.CLAUDE_CODE, tmp_path / "logs-oauth")

    asyncio.run(agent_oauth.run("task", env_oauth, AgentContext()))

    assert env_oauth.uploads == []
    oauth_call = env_oauth.commands("claude --verbose --output-format=stream-json")[-1]
    assert oauth_call["env"]["CLAUDE_CODE_OAUTH_TOKEN"] == "oauth-token-explicit"


def test_isolated_claude_api_mode_with_keychain_flag_requires_api_key_without_keychain_lookup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _clear_claude_env(monkeypatch)
    monkeypatch.setenv("CLAUDE_AUTH_MODE", "api")
    monkeypatch.setenv("CLAUDE_KEYCHAIN_AUTH", "1")
    monkeypatch.setattr(
        ctypes,
        "CDLL",
        lambda _path: (_ for _ in ()).throw(AssertionError("Keychain must not be queried")),
    )
    agent = native_agent(Harness.CLAUDE_CODE, tmp_path / "logs")

    with pytest.raises(OSError, match="ANTHROPIC_API_KEY"):
        asyncio.run(agent.run("task", SubscriptionClaudeEnvironment(), AgentContext()))


def _fake_security_cdll(
    *,
    payload: bytes | None = None,
    status: int = 0,
    seen_services: list[str] | None = None,
    freed: list[int] | None = None,
) -> Any:
    """In-memory stub for macOS Security.framework CDLL (stdlib ctypes boundary)."""
    buf = ctypes.create_string_buffer(payload) if payload is not None else None

    class _Fn:
        argtypes: list[Any] = []
        restype: Any = None

        def __init__(self, impl: Any) -> None:
            self._impl = impl

        def __call__(self, *args: Any) -> int:
            return int(self._impl(*args))

    def find_pw(
        _kc: Any,
        _slen: int,
        sbytes: bytes,
        _alen: int,
        _abytes: Any,
        len_out: Any,
        ptr_out: Any,
        _item: Any,
    ) -> int:
        if seen_services is not None:
            seen_services.append(sbytes.decode("utf-8"))
        if status == 0 and buf is not None and payload is not None:
            len_out._obj.value = len(payload)
            ptr_out._obj.value = ctypes.addressof(buf)
        return status

    def free_pw(_attr: Any, ptr: Any) -> int:
        if freed is not None:
            freed.append(int(ptr.value or 0))
        return 0

    return SimpleNamespace(
        SecKeychainFindGenericPassword=_Fn(find_pw),
        SecKeychainItemFreeContent=_Fn(free_pw),
    )


def test_isolated_claude_keychain_staging_uses_0600_temp_file_and_cleans_up(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _clear_claude_env(monkeypatch)
    custom_dir = tmp_path / "orca-claude-profile"
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(custom_dir))
    monkeypatch.setenv("CLAUDE_KEYCHAIN_AUTH", "1")
    expected_digest = hashlib.sha256(str(custom_dir).encode("utf-8")).hexdigest()[:8]
    expected_service = f"Claude Code-credentials-{expected_digest}"

    seen_services: list[str] = []
    freed: list[int] = []
    payload = json.dumps({"claudeAiOauth": {"accessToken": SECRET_CANARY}}).encode("utf-8")
    fake_lib = _fake_security_cdll(payload=payload, seen_services=seen_services, freed=freed)
    monkeypatch.setattr(ctypes, "CDLL", lambda _path: fake_lib)
    env = SubscriptionClaudeEnvironment()
    agent = native_agent(Harness.CLAUDE_CODE, tmp_path / "logs")

    asyncio.run(agent.run("task", env, AgentContext()))

    assert seen_services == [expected_service]
    assert len(freed) == 1
    assert len(env.uploads) == 1
    staged_src, target, mode, raw = env.uploads[0]
    assert target == "/tmp/claude-secrets/.credentials.json"
    assert mode == 0o600
    assert raw == payload
    assert not staged_src.exists()  # host temp file immediately deleted
    assert env.calls[-1]["command"].endswith(
        "rm -rf /tmp/claude-secrets /logs/agent/sessions/.credentials.json"
    )
    assert agent.harness_isolation is not None
    assert agent.harness_isolation["auth_source"] == "macOS Keychain Claude Code subscription"
    assert SECRET_CANARY not in json.dumps(agent.harness_isolation)


@pytest.mark.parametrize(
    ("cdll_factory", "match"),
    [
        (
            lambda: (_ for _ in ()).throw(OSError("Security.framework unavailable")),
            "Keychain lookup failed",
        ),
        (lambda: _fake_security_cdll(status=-25300), "not found"),
        (
            lambda: _fake_security_cdll(payload=f"not-json-{SECRET_CANARY}".encode()),
            "valid credentials JSON",
        ),
        (
            lambda: _fake_security_cdll(payload=b'{"claudeAiOauth": {}}'),
            "usable OAuth payload",
        ),
    ],
)
def test_claude_keychain_failures_never_leak_secret_bytes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    cdll_factory: Any,
    match: str,
) -> None:
    _clear_claude_env(monkeypatch)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("CLAUDE_KEYCHAIN_SERVICE", "Custom-Claude-Service")
    monkeypatch.setattr(ctypes, "CDLL", lambda _path: cdll_factory())
    agent = native_agent(Harness.CLAUDE_CODE, tmp_path / "logs")

    with pytest.raises(OSError, match=match) as exc_info:
        asyncio.run(agent.run("task", SubscriptionClaudeEnvironment(), AgentContext()))

    assert SECRET_CANARY not in str(exc_info.value)


# --- host_auth parity for both Claude Code and Codex -----------------------------------------


def test_with_host_auth_mounts_path_only_and_never_leaks_secrets_for_claude_and_codex(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _clear_claude_env(monkeypatch)
    claude_creds = _write_claude_creds(tmp_path / ".claude" / ".credentials.json")
    codex_dir = tmp_path / ".codex"
    codex_dir.mkdir()
    codex_auth = codex_dir / "auth.json"
    codex_auth.write_text(json.dumps({"tokens": {"access_token": CODEX_CANARY}}), encoding="utf-8")

    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("CODEX_HOME", str(codex_dir))
    monkeypatch.delenv("CODEX_AUTH_MODE", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)

    claude_wrapper = AgentConfig(
        import_path=WorkflowRunner.import_path(),
        kwargs={"inner_agent": {"name": "claude-code", "kwargs": {"version": "2.1.285"}}},
    )
    codex_wrapper = AgentConfig(
        import_path=WorkflowRunner.import_path(),
        kwargs={"inner_agent": {"name": "codex", "kwargs": {"version": "0.156.1"}}},
    )

    claude_cfg = with_host_auth(claude_wrapper, Harness.CLAUDE_CODE)
    codex_cfg = with_host_auth(codex_wrapper, Harness.CODEX_CLI)

    assert claude_cfg.env == {CLAUDE_AUTH_ENV: str(claude_creds)}
    assert codex_cfg.env == {CODEX_AUTH_ENV: str(codex_auth)}
    assert SECRET_CANARY not in claude_cfg.model_dump_json()
    assert CODEX_CANARY not in codex_cfg.model_dump_json()

    # OpenCode never consults file-backed session host auth
    opencode_cfg = AgentConfig(name="opencode")
    assert with_host_auth(opencode_cfg, Harness.OPENCODE) == opencode_cfg

    # API mode for Claude leaves config unchanged
    monkeypatch.setenv("CLAUDE_AUTH_MODE", "api")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-api-test")
    assert with_host_auth(claude_wrapper, Harness.CLAUDE_CODE) == claude_wrapper
