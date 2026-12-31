"""OpenCode adapter: CLI validation, custom OpenAI-compatible MLX wiring, isolation, and audit."""

from __future__ import annotations

import asyncio
import base64
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from harbor.agents.installed.base import NonZeroAgentExitCodeError
from harbor.models.agent.context import AgentContext

from raidar.engine.health.base import Audit
from raidar.engine.health.isolation import SECRET_ISOLATION_FILE, check_p6
from raidar.engine.health.model import PASS, VIOLATION
from raidar.subject.agent.config import AgentSpec, Harness, ModelTarget
from raidar.subject.agent.definition import harness_of, load_agent, provider_of
from raidar.subject.agent.native import (
    adapter_class_for_harness,
    credentials,
    resolve_adapter,
    state_paths,
)
from raidar.subject.agent.pricing import price_tokens
from raidar.subject.agent.protocol import IsolationError
from raidar_contract.agent import AgentDefinitionError
from raidar_contract.agent_records import Tokens
from tests.capability_support import CAPABILITIES
from tests.health_support import healthy_trial
from tests.native_support import native_agent

OpenCodeCliAdapter = adapter_class_for_harness(Harness.OPENCODE)
ENV_KEYS = (
    "OPENCODE_CLI_PATH",
    "OPENCODE_API_KEY",
    "OPENAI_API_KEY",
    "OPENCODE_BASE_URL",
    "OPENAI_BASE_URL",
    "OPENCODE_UPSTREAM_MODEL",
)
BUN_EPIPE = (
    "12 | write(buf)\n"
    "     ^\n"
    "error: EPIPE: broken pipe, write\n"
    "    at emitErrorNT (node:events:151:8)\n"
    "    at afterWrite (internal:streams/destroy:99:3)\n"
)


def _spec(
    model: str = "muse-glimmer-1.5-30b-base",
    provider: str = "local_openai",
    reasoning_effort: str | None = "medium",
) -> AgentSpec:
    return AgentSpec(
        harness=Harness.OPENCODE,
        model=ModelTarget(provider=provider, name=model, reasoning_effort=reasoning_effort),
    )


def _host(monkeypatch: pytest.MonkeyPatch, **env: str) -> None:
    for key in ENV_KEYS:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("OPENCODE_CLI_PATH", sys.executable)
    for key, value in env.items():
        monkeypatch.setenv(key, value)


def _lines(*events: dict[str, Any]) -> str:
    return "\n".join(json.dumps(event) for event in events) + "\n"


# --- adapter validation, custom providers & model aliases ------------------------------------


def test_opencode_accepts_local_mlx_base_url_without_api_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _host(
        monkeypatch,
        OPENCODE_BASE_URL="http://mac-cf2:8000/v1",
        OPENCODE_UPSTREAM_MODEL="mlx-community/muse-glimmer-1.5-30b-cqt",
    )
    adapter = resolve_adapter(_spec("muse-glimmer-1.5-30b", reasoning_effort="medium"))

    adapter.validate()

    assert adapter.harbor_harness() == "opencode"
    assert adapter.model_argument() == "local_openai/muse-glimmer-1.5-30b"
    assert adapter.credential_environment_sources() == {"OPENCODE_API_KEY": "local-dummy-key"}
    assert adapter.execution_metadata() == {
        "base_url": "http://mac-cf2:8000/v1",
        "upstream_model": "mlx-community/muse-glimmer-1.5-30b-cqt",
        "auth_source": "local_openai_endpoint",
    }
    assert adapter.runtime_env() == {"OPENCODE_CLI_PATH": sys.executable}


@pytest.mark.parametrize(
    ("env", "expected_source"),
    [
        ({"OPENCODE_API_KEY": "sk-opencode-secret-value"}, "OPENCODE_API_KEY"),
        ({"OPENAI_API_KEY": "sk-openai-secret-value"}, "OPENAI_API_KEY"),
    ],
)
def test_opencode_accepts_api_keys_and_never_leaks_them_in_metadata(
    monkeypatch: pytest.MonkeyPatch, env: dict[str, str], expected_source: str
) -> None:
    _host(monkeypatch, **env)
    adapter = resolve_adapter(_spec("muse-glimmer-1.5-30b-lora-v2", provider="mlx"))

    adapter.validate()

    meta = adapter.execution_metadata()
    assert meta["auth_source"] == expected_source
    for secret in env.values():
        assert secret not in json.dumps(meta)


def test_opencode_rejects_missing_credentials_and_bad_provider_or_model(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _host(monkeypatch)
    adapter = resolve_adapter(_spec())
    assert adapter.execution_metadata()["auth_source"] is None
    with pytest.raises(OSError, match="require credentials"):
        adapter.validate()

    _host(monkeypatch, OPENCODE_BASE_URL="http://127.0.0.1:8000/v1")
    with pytest.raises(ValueError, match="provider"):
        resolve_adapter(_spec(provider="bad provider!")).validate()
    with pytest.raises(ValueError, match="only supports models"):
        resolve_adapter(_spec(model="bad model!")).validate()
    with pytest.raises(ValueError, match="only supports reasoning levels"):
        resolve_adapter(_spec("muse-glimmer-1.5-30b-base", reasoning_effort="xhigh")).validate()


def test_opencode_summary_and_agent_definition_loading_with_custom_aliases(
    tmp_path: Path,
) -> None:
    summary = OpenCodeCliAdapter.supported_model_summary()
    assert "local_openai/muse-glimmer-1.5-30b-base" in summary
    assert "local_openai/muse-glimmer-1.5-30b" in summary
    assert "custom OpenAI-compatible aliases" in summary

    doc = {
        "schema": 1,
        "name": "opencode-local",
        "adapter": "opencode",
        "tool": {"package": "opencode-ai", "binary": "opencode", "version": "1.19.6"},
        "settings": {"isolated_home": True, "ignore_user_config": True},
        "placement": {"skills": ".agents/skills", "instructions": "{home}/AGENTS.md"},
        "resume": True,
        "models": {
            "base": {"canonical": "muse-glimmer-1.5-30b-base", "reasoning": ["medium"]},
            "cqt": {"canonical": "muse-glimmer-1.5-30b-cqt-r3", "reasoning": ["medium", "high"]},
        },
        "capabilities": {**CAPABILITIES, "version_pin": "1.19.6"},
    }
    (tmp_path / "opencode-local.yaml").write_text(json.dumps(doc), encoding="utf-8")

    definition = load_agent(tmp_path, "opencode-local")
    assert harness_of(definition) is Harness.OPENCODE
    assert provider_of(definition) == "local_openai"

    bad = json.loads(json.dumps(doc))
    bad["name"] = "opencode-bad"
    bad["models"]["cqt"]["canonical"] = "invalid alias!"
    (tmp_path / "opencode-bad.yaml").write_text(json.dumps(bad), encoding="utf-8")
    with pytest.raises(AgentDefinitionError, match=r"models\.cqt"):
        load_agent(tmp_path, "opencode-bad")


# --- isolated container execution & CQT opencode.json protocol -------------------------------


class OpenCodeEnvironment:
    """Scripted container environment capturing commands, envs, and config payloads."""

    default_user = "agent"
    capabilities = SimpleNamespace(mounted=True)

    def __init__(
        self,
        *,
        managed: str = "",
        host_skill: str = "",
        fail_run: bool = False,
        stream_output: str = "",
        logs_dir: Path | None = None,
    ) -> None:
        self.managed = managed
        self.host_skill = host_skill
        self.fail_run = fail_run
        self.stream_output = stream_output
        self.logs_dir = logs_dir
        self.calls: list[dict[str, Any]] = []

    async def exec(self, command: str, **kwargs: Any) -> Any:
        self.calls.append({"command": command, **kwargs})
        stdout = ""
        if "/etc/opencode/opencode.json" in command:
            stdout = self.managed
        elif "SKILL.md" in command and "opencode run" not in command:
            stdout = f"user=agent\npath=/usr/bin\ntmpdir=/tmp\n{self.host_skill}"
        elif "opencode run" in command:
            if self.logs_dir is not None and self.stream_output:
                (self.logs_dir / "opencode.txt").write_text(self.stream_output, encoding="utf-8")
            if self.fail_run:
                raise RuntimeError("container exec interrupted")
        return SimpleNamespace(return_code=0, stdout=stdout, stderr="")

    def commands(self, needle: str) -> list[dict[str, Any]]:
        return [call for call in self.calls if needle in call["command"]]


def _decode_opencode_config(env: OpenCodeEnvironment) -> dict[str, Any]:
    (write_call,) = env.commands("base64 -d > /tmp/opencode-home/config/opencode/opencode.json")
    cmd = write_call["command"]
    encoded = cmd.split("printf %s ", 1)[1].split(" | base64 -d", 1)[0].strip("'")
    result: dict[str, Any] = json.loads(base64.b64decode(encoded).decode("utf-8"))
    return result


@pytest.mark.parametrize("resume", [False, True], ids=["first-turn", "resumed-turn"])
def test_isolated_opencode_runs_with_cqt_config_alias_effort_and_cleanup(
    tmp_path: Path, resume: bool
) -> None:
    env = OpenCodeEnvironment(logs_dir=tmp_path)
    agent = native_agent(
        Harness.OPENCODE,
        tmp_path,
        model_name="local_openai/muse-glimmer-1.5-30b",
        reasoning_effort="medium",
        base_url="http://mac-cf2:8000/v1",
        upstream_model="mlx-community/muse-glimmer-1.5-30b-cqt",
        context_limit=65536,
        output_limit=8192,
        opencode_config={"experimental": {"continue_loop_on_deny": True}},
        instructions="Follow repo rules.\n",
        instructions_path="{home}/AGENTS.md",
    )

    send = agent.resume if resume else agent.run
    asyncio.run(send("solve the task", env, AgentContext()))

    cfg = _decode_opencode_config(env)
    provider = cfg["provider"]["local_openai"]
    assert provider["npm"] == "@ai-sdk/openai-compatible"
    assert provider["options"] == {
        "apiKey": "{env:OPENCODE_API_KEY}",
        "baseURL": "http://mac-cf2:8000/v1",
    }
    model_cfg = provider["models"]["muse-glimmer-1.5-30b"]
    assert model_cfg["id"] == "mlx-community/muse-glimmer-1.5-30b-cqt"
    assert model_cfg["limit"] == {"context": 65536, "output": 8192}
    assert model_cfg["options"] == {"reasoningEffort": "medium"}
    assert model_cfg["variants"] == {"medium": {"reasoningEffort": "medium"}}
    assert cfg["instructions"] == ["/tmp/opencode-home/AGENTS.md"]
    assert cfg["experimental"] == {"continue_loop_on_deny": True}

    (run_call,) = env.commands("opencode run")
    assert "--model=local_openai/muse-glimmer-1.5-30b" in run_call["command"]
    assert ("--continue " in run_call["command"]) is resume
    assert "--variant medium" in run_call["command"]
    assert "--thinking" in run_call["command"]
    assert run_call["env"]["OPENCODE_FAKE_VCS"] == "git"
    assert run_call["env"]["OPENCODE_DISABLE_AUTOUPDATE"] == "true"
    assert run_call["env"]["OPENCODE_API_KEY"] == "local-dummy-key"
    assert run_call["env"]["XDG_CONFIG_HOME"] == "/tmp/opencode-home/config"
    assert run_call["env"]["XDG_DATA_HOME"] == "/logs/agent/opencode/xdg-data"

    assert env.calls[-1]["command"].endswith("rm -rf /tmp/opencode-home")
    assert agent.process_facts() == {"user": "agent", "path": "/usr/bin", "tmpdir": "/tmp"}
    assert agent.harness_isolation is not None
    assert agent.harness_isolation["flags"] == ["--variant=medium"]


def test_isolated_opencode_cleans_up_home_on_failure_and_never_writes_raw_key_to_disk(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    secret_key = "sk-opencode-canary-secret-99887766"
    monkeypatch.setenv("OPENCODE_API_KEY", secret_key)
    env = OpenCodeEnvironment(fail_run=True, logs_dir=tmp_path)
    agent = native_agent(Harness.OPENCODE, tmp_path, reasoning_effort=None)

    with pytest.raises(RuntimeError, match="container exec interrupted"):
        asyncio.run(agent.run("task", env, AgentContext()))

    assert env.calls[-1]["command"].endswith("rm -rf /tmp/opencode-home")
    cfg = _decode_opencode_config(env)
    assert secret_key not in json.dumps(cfg)
    assert cfg["provider"]["local_openai"]["options"]["apiKey"] == "{env:OPENCODE_API_KEY}"


def test_isolated_opencode_refuses_host_leakage_and_invalid_inputs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for key in ENV_KEYS:
        monkeypatch.delenv(key, raising=False)

    with pytest.raises(ValueError, match="provider/model_name"):
        asyncio.run(
            native_agent(Harness.OPENCODE, tmp_path, model_name="bare-model").run(
                "x", OpenCodeEnvironment(), AgentContext()
            )
        )
    with pytest.raises(ValueError, match="provider/model_name"):
        asyncio.run(
            native_agent(Harness.OPENCODE, tmp_path, model_name="/missing-provider").run(
                "x", OpenCodeEnvironment(), AgentContext()
            )
        )
    with pytest.raises(IsolationError, match="OPENCODE_BASE_URL"):
        asyncio.run(
            native_agent(Harness.OPENCODE, tmp_path).run("x", OpenCodeEnvironment(), AgentContext())
        )

    monkeypatch.setenv("OPENCODE_BASE_URL", "http://127.0.0.1:8000/v1")
    with pytest.raises(IsolationError, match="skills_dir"):
        asyncio.run(
            native_agent(Harness.OPENCODE, tmp_path, skills_dir="/skills").run(
                "x", OpenCodeEnvironment(), AgentContext()
            )
        )
    with pytest.raises(IsolationError, match="MCP servers"):
        asyncio.run(
            native_agent(Harness.OPENCODE, tmp_path, mcp_servers=[SimpleNamespace(name="m")]).run(
                "x", OpenCodeEnvironment(), AgentContext()
            )
        )
    with pytest.raises(IsolationError, match="/etc/opencode/opencode.json"):
        asyncio.run(
            native_agent(Harness.OPENCODE, tmp_path).run(
                "x",
                OpenCodeEnvironment(managed="/etc/opencode/opencode.json\n"),
                AgentContext(),
            )
        )
    with pytest.raises(IsolationError, match="host opencode skills"):
        asyncio.run(
            native_agent(Harness.OPENCODE, tmp_path).run(
                "x",
                OpenCodeEnvironment(
                    host_skill="skill=/home/agent/.config/opencode/skills/a/SKILL.md\n"
                ),
                AgentContext(),
            )
        )

    broken = native_agent(Harness.OPENCODE, tmp_path)
    broken.options = None
    with pytest.raises(IsolationError, match="without its options"):
        _ = broken.isolation_options


def test_isolated_opencode_raises_on_error_events(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OPENCODE_BASE_URL", "http://127.0.0.1:8000/v1")
    stream = _lines({"type": "error", "error": {"data": {"message": "upstream 502 bad gateway"}}})
    env = OpenCodeEnvironment(stream_output=stream, logs_dir=tmp_path)
    agent = native_agent(Harness.OPENCODE, tmp_path)

    with pytest.raises(NonZeroAgentExitCodeError, match="upstream 502 bad gateway"):
        asyncio.run(agent.run("solve", env, AgentContext()))


# --- deterministic trace, usage, pricing, audit & error classification -----------------------


def test_opencode_usage_pricing_last_message_and_terminal_event(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stream = _lines(
        {"type": "step_start", "timestamp": 1000},
        {"type": "text", "part": {"type": "text", "text": "first reply"}},
        {
            "type": "step_finish",
            "part": {
                "reason": "tool-calls",
                "cost": 99.99,
                "tokens": {"input": 100, "output": 20, "cache": {"read": 40, "write": 10}},
            },
        },
        {"type": "step_start", "timestamp": 2000},
        {"type": "text", "part": {"type": "text", "text": "final answer"}},
        {
            "type": "step_finish",
            "part": {
                "reason": "stop",
                "cost": 88.88,
                "tokens": {"input": 50, "output": 30, "cache": {"read": 10, "write": 0}},
            },
        },
    )
    (tmp_path / "opencode.txt").write_text(stream, encoding="utf-8")

    # Local MLX provider never prices tokens through paid LiteLLM tables or self-reported cost.
    assert (
        price_tokens(
            "local_openai/muse-glimmer-1.5-30b",
            prompt=100,
            completion=10,
            cache_read=0,
            cache_write=0,
        )
        is None
    )

    local_agent = native_agent(Harness.OPENCODE, tmp_path)
    ctx = AgentContext()
    local_agent.populate_context_post_run(ctx)
    assert (ctx.n_input_tokens, ctx.n_cache_tokens, ctx.n_output_tokens, ctx.cost_usd) == (
        210,
        50,
        50,
        None,
    )
    delta, total = local_agent.accounting(ctx, Tokens(10, 5, 2, None))
    assert delta == Tokens(210, 50, 50, None)
    assert total == Tokens(220, 55, 52, None)
    assert local_agent.last_message(tmp_path) == "final answer"
    assert local_agent.terminal_event(tmp_path) == ("step_finish", "stop")

    # Non-local priced model computes cost via LiteLLM rather than OpenCode's self-reported cost.
    def _stub_cost(**kwargs: Any) -> tuple[float, float]:
        return kwargs["prompt_tokens"] * 0.001, kwargs["completion_tokens"] * 0.002

    monkeypatch.setitem(sys.modules, "litellm", SimpleNamespace(cost_per_token=_stub_cost))
    remote_agent = native_agent(Harness.OPENCODE, tmp_path, model_name="openai/gpt-5.4")
    remote_ctx = AgentContext()
    remote_agent.populate_context_post_run(remote_ctx)
    assert remote_ctx.cost_usd == pytest.approx(210 * 0.001 + 50 * 0.002)


@pytest.mark.parametrize(
    ("content", "expected_tokens"),
    [
        ("", None),
        (_lines({"type": "step_finish", "part": "not-a-dict"}), None),
        (_lines({"type": "step_finish", "part": {"tokens": None}}), None),
        (_lines({"type": "step_finish", "part": {"tokens": {"input": "bad", "output": 1}}}), None),
        (
            _lines(
                {
                    "type": "step_finish",
                    "part": {"tokens": {"input": 1, "output": 1, "cache": {"read": "x"}}},
                }
            ),
            None,
        ),
        (
            _lines({"type": "step_finish", "part": {"tokens": {"input": 0, "output": 0}}}),
            (0, 0, 0, None),
        ),
    ],
)
def test_opencode_usage_distinguishes_unmeasured_from_zero(
    tmp_path: Path, content: str, expected_tokens: tuple[int, int, int, float | None] | None
) -> None:
    (tmp_path / "opencode.txt").write_text(content, encoding="utf-8")
    agent = native_agent(Harness.OPENCODE, tmp_path)
    ctx = AgentContext()
    agent.populate_context_post_run(ctx)
    if expected_tokens is None:
        assert ctx.n_input_tokens is None
    else:
        assert (
            ctx.n_input_tokens,
            ctx.n_cache_tokens,
            ctx.n_output_tokens,
            ctx.cost_usd,
        ) == expected_tokens


def test_opencode_audit_handles_epipe_missing_and_unread_lines(tmp_path: Path) -> None:
    agent = native_agent(Harness.OPENCODE, tmp_path)

    # Missing stream in populate_context_post_run leaves usage None
    missing_ctx = AgentContext()
    native_agent(Harness.OPENCODE, tmp_path / "no-stream").populate_context_post_run(missing_ctx)
    assert missing_ctx.n_input_tokens is None

    # Empty stream + blank lines + non-dict JSON + empty text part edge cases
    edge_dir = tmp_path / "edge"
    edge_dir.mkdir()
    (edge_dir / "opencode.txt").write_text("", encoding="utf-8")
    assert agent.terminal_event(edge_dir) == ("", "")

    (edge_dir / "opencode.txt").write_text(
        "\n" + json.dumps({"type": "text", "part": {"text": ""}}) + "\n[1, 2]\n\n",
        encoding="utf-8",
    )
    assert agent.last_message(edge_dir) is None
    assert agent.terminal_event(edge_dir) == ("text", "")
    assert any("1 line(s)" in item for item in agent.session_audit(edge_dir)["unmeasured"])

    # Missing stream
    missing = tmp_path / "missing"
    assert agent.last_message(missing) is None
    assert agent.provider_failure(missing) is None
    assert agent.terminal_event(missing) == ("", "")
    missing_audit = agent.session_audit(missing)
    assert missing_audit["records"] == 0
    assert missing_audit["unmeasured"] == ["no opencode stream recorded"]

    # Clean stream with benign Bun shutdown EPIPE appended
    epipe_dir = tmp_path / "epipe"
    epipe_dir.mkdir()
    (epipe_dir / "opencode.txt").write_text(
        _lines({"type": "step_start"}, {"type": "step_finish", "part": {"reason": "stop"}})
        + BUN_EPIPE,
        encoding="utf-8",
    )
    audit = agent.session_audit(epipe_dir)
    assert audit["harness"] == "opencode"
    assert audit["records"] == 2
    assert audit["unmeasured"] == []
    assert agent.provider_failure(epipe_dir) is None

    # Sole EPIPE stream reports empty terminal event and no provider failure
    sole_epipe = tmp_path / "sole-epipe"
    sole_epipe.mkdir()
    (sole_epipe / "opencode.txt").write_text(BUN_EPIPE, encoding="utf-8")
    assert agent.terminal_event(sole_epipe) == ("", "")
    assert agent.provider_failure(sole_epipe) is None
    assert "no JSON events" in " ".join(agent.session_audit(sole_epipe)["unmeasured"])

    # Unread JSON lines and unknown types are flagged unmeasured
    noisy = tmp_path / "noisy"
    noisy.mkdir()
    (noisy / "opencode.txt").write_text(
        '{"type": "step_start"}\nnot json\n{"type": "unknown_future"}\n[1, 2]\n',
        encoding="utf-8",
    )
    noisy_audit = agent.session_audit(noisy)
    assert any("3 line(s)" in item for item in noisy_audit["unmeasured"])


def test_opencode_provider_failure_classifies_errors_and_recovery(tmp_path: Path) -> None:
    agent = native_agent(Harness.OPENCODE, tmp_path)

    # Non-JSON terminal event
    plain = tmp_path / "plain"
    plain.mkdir()
    (plain / "opencode.txt").write_text("connection refused\n", encoding="utf-8")
    assert agent.terminal_event(plain) == ("", "")
    assert agent.provider_failure(plain) == {
        "kind": "network",
        "detail": "connection refused",
    }

    # Provider error variants + recovery + agent outcome exclusion
    cases: list[tuple[dict[str, Any], str | None]] = [
        ({"type": "error", "error": {"data": {"message": "401 unauthorized"}}}, "auth"),
        ({"type": "error", "error": {"message": "429 rate limit exceeded"}}, "rate_limit"),
        ({"type": "error", "error": {"name": "ServiceUnavailableError 503"}}, "server_error"),
        ({"type": "error", "error": "ECONNREFUSED mac-cf2:8000"}, "network"),
        ({"type": "error", "error": {}}, "provider_error"),
        ({"type": "error", "error": {"message": "maximum context length exceeded"}}, None),
    ]
    for idx, (event, expected_kind) in enumerate(cases):
        case_dir = tmp_path / f"err-{idx}"
        case_dir.mkdir()
        (case_dir / "opencode.txt").write_text(
            _lines({"type": "text", "part": {"text": "partial"}}, event),
            encoding="utf-8",
        )
        assert agent.last_message(case_dir) is None
        found = agent.provider_failure(case_dir)
        if expected_kind is None:
            assert found is None
        else:
            assert found is not None
            assert found["kind"] == expected_kind

    # Recovered error followed by step_finish is not a provider failure
    recovered = tmp_path / "recovered"
    recovered.mkdir()
    (recovered / "opencode.txt").write_text(
        _lines(
            {"type": "error", "error": {"message": "503 temporary"}},
            {"type": "step_finish", "part": {"reason": "stop"}},
        ),
        encoding="utf-8",
    )
    assert agent.provider_failure(recovered) is None


def test_opencode_credentials_state_paths_and_p6_secret_isolation(tmp_path: Path) -> None:
    assert credentials(Harness.OPENCODE, {}).issue is not None
    assert (
        credentials(Harness.OPENCODE, {"OPENCODE_BASE_URL": "http://mac-cf2:8000/v1"}).issue is None
    )
    assert credentials(Harness.OPENCODE, {"OPENCODE_API_KEY": "k"}).issue is None
    assert any(path.baseline == "opencode-home" for path in state_paths())

    trial = healthy_trial(tmp_path / "p6-ok")
    (trial.trial_dir / "config.json").write_text(
        json.dumps({"agent": {"kwargs": {"inner_agent": {"name": "opencode"}}}}),
        encoding="utf-8",
    )
    (trial.trial_dir / SECRET_ISOLATION_FILE).write_text(
        json.dumps(
            {
                "judge_key_in_sandbox": False,
                "sandbox_env_names": {
                    "persistent": ["PATH", "HOME"],
                    "exec:OPENCODE_API_KEY": ["OPENCODE_API_KEY"],
                },
            }
        ),
        encoding="utf-8",
    )
    audit_ctx = Audit(
        trial.job_dir, trial.trial_dir, trial.record, trial.job(), result=None, ledgers={}
    )
    ok = check_p6(audit_ctx)
    assert ok.status == PASS
    assert ok.evidence["harness"] == "opencode"

    (trial.trial_dir / SECRET_ISOLATION_FILE).write_text(
        json.dumps(
            {
                "judge_key_in_sandbox": False,
                "sandbox_env_names": {"exec:ANTHROPIC_API_KEY": ["ANTHROPIC_API_KEY"]},
            }
        ),
        encoding="utf-8",
    )
    assert check_p6(audit_ctx).status == VIOLATION
