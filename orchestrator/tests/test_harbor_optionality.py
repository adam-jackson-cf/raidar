"""Optional Harbor backend seam, standalone ATIF models, and no-Harbor execution proofs."""

from __future__ import annotations

import asyncio
import builtins
import importlib
import importlib.metadata
import importlib.util
import json
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from importlib.metadata import PackageNotFoundError
from pathlib import Path
from typing import Any, cast

import pytest
from click.testing import CliRunner
from pydantic import ValidationError

from raidar.cli import main
from raidar.contract import harbor_backend, paths as paths_module
from raidar.contract.atif import (
    Agent,
    AudioSource,
    ContentPart,
    ImageSource,
    Metrics,
    Observation,
    ObservationResult,
    Step,
    SubagentTrajectoryRef,
    ToolCall,
    Trajectory,
)
from raidar.contract.harbor_backend import (
    HARBOR_BACKEND_NAME,
    HARBOR_EXTRA_INSTALL,
    HarborExecutionBackend,
    HarborUnavailableError,
    available_execution_backends,
    get_execution_backend,
    harbor_version,
    is_harbor_available,
    register_execution_backend,
    require_harbor,
)
from raidar.contract.sandbox import ExecResult
from raidar.design.problem import harbor_engine, rewrite
from raidar.design.problem.models import ProblemId
from raidar.design.problem.validator import ValidateOptions, validate_problem
from raidar.engine.job import provenance
from raidar.engine.trial import (
    agent_config,
    config as trial_config_module,
    driver,
    network,
    task_config,
)
from raidar.evaluation.review.projection.atif import project_trajectory
from raidar.evaluation.review.projection.spans import SpanBuilder
from raidar.scoring.framework.atif import load_trajectory
from raidar.subject.agent import native as native_module, pricing
from raidar.subject.agent.config import Harness
from raidar.subject.agent.native import native_agent_class
from raidar.subject.environment.python import harness as pack_harness
from raidar.subject.environment.python.pack_definition import HarnessPin


@contextmanager
def _block_packages(
    monkeypatch: pytest.MonkeyPatch, blocked: frozenset[str] = frozenset({"harbor", "litellm"})
) -> Iterator[None]:
    """Block imports and find_spec for ``blocked`` packages without mutating host state."""
    real_import = builtins.__import__
    saved = {name: mod for name, mod in list(sys.modules.items()) if name.split(".")[0] in blocked}
    for name in saved:
        monkeypatch.delitem(sys.modules, name, raising=False)

    def guarded_import(
        name: str,
        globals_: dict[str, Any] | None = None,
        locals_: dict[str, Any] | None = None,
        fromlist: tuple[str, ...] = (),
        level: int = 0,
    ) -> Any:
        top = name.split(".")[0]
        if level == 0 and top in blocked:
            raise ModuleNotFoundError(f"No module named {top!r}", name=top)
        return real_import(name, globals_, locals_, fromlist, level)

    monkeypatch.setattr(builtins, "__import__", guarded_import)
    orig_find_spec = importlib.util.find_spec
    monkeypatch.setattr(
        importlib.util,
        "find_spec",
        lambda name: None if name.split(".")[0] in blocked else orig_find_spec(name),
    )
    try:
        yield
    finally:
        sys.modules.update(saved)


# --- harbor_backend seam --------------------------------------------------------------------


def test_harbor_backend_registry_and_unavailable_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    backend = get_execution_backend(HARBOR_BACKEND_NAME)
    assert isinstance(backend, HarborExecutionBackend)
    assert backend.name == HARBOR_BACKEND_NAME
    assert backend.is_available() is is_harbor_available()
    assert HARBOR_BACKEND_NAME in available_execution_backends()

    with pytest.raises(ValueError, match="Unknown execution backend 'missing'"):
        get_execution_backend("missing")

    class _CustomBackend:
        @property
        def name(self) -> str:
            return "custom-local"

        def is_available(self) -> bool:
            return True

        def require_available(self, feature: str | None = None) -> None:
            del feature

    monkeypatch.setitem(harbor_backend._BACKENDS, "custom-local", _CustomBackend())
    register_execution_backend(_CustomBackend())
    assert get_execution_backend("custom-local").is_available() is True
    assert "custom-local" in available_execution_backends()


def test_harbor_unavailable_error_and_version_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    assert harbor_version() != "not-installed"
    monkeypatch.setattr(
        importlib.metadata,
        "version",
        lambda _name: (_ for _ in ()).throw(PackageNotFoundError("harbor")),
    )
    assert harbor_version() == "not-installed"

    with _block_packages(monkeypatch):
        assert is_harbor_available() is False
        assert HARBOR_BACKEND_NAME not in available_execution_backends()
        with pytest.raises(HarborUnavailableError, match=r"raidar\[harbor\]") as exc_info:
            require_harbor("Harbor trial run")
        assert "Harbor trial run requires" in str(exc_info.value)
        assert HARBOR_EXTRA_INSTALL in str(exc_info.value)

        with pytest.raises(HarborUnavailableError, match="This operation requires"):
            require_harbor()

    def raise_other(name: str, *_args: object, **_kwargs: object) -> Any:
        if name == "harbor":
            raise ModuleNotFoundError("No module named 'other_dep'", name="other_dep")
        raise AssertionError(name)

    monkeypatch.setattr(builtins, "__import__", raise_other)
    with pytest.raises(ModuleNotFoundError, match="other_dep"):
        require_harbor("unrelated missing dep")


def test_standalone_exec_result_and_repo_root_detection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    result = ExecResult(return_code=0, stdout="ok", stderr="")
    assert (result.return_code, result.stdout, result.stderr) == (0, "ok", "")

    fake_file = tmp_path / "site-packages" / "raidar" / "contract" / "paths.py"
    fake_file.parent.mkdir(parents=True)
    fake_file.write_text("")
    project = tmp_path / "workspace"
    (project / "lab").mkdir(parents=True)
    nested = project / "sub" / "dir"
    nested.mkdir(parents=True)

    assert paths_module._detect_repo_root(fake_file, cwd=nested) == project.resolve()
    assert paths_module._detect_repo_root(fake_file, cwd=Path("/")) == Path("/")

    from raidar.engine.trial.cleanup import trial_project_name

    assert trial_project_name("_Leading!Name", tmp_path).startswith("0_leading-name__env-")


# --- standalone ATIF validation -------------------------------------------------------------


def _minimal_trajectory(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "schema_version": "ATIF-v1.8",
        "session_id": "s1",
        "agent": {"name": "codex", "version": "0.156.1", "model_name": "gpt-6-luna"},
        "steps": [
            {"step_id": 1, "source": "user", "message": "solve it"},
            {
                "step_id": 2,
                "source": "agent",
                "llm_call_count": 0,
                "message": "deterministic dispatch",
            },
            {
                "step_id": 3,
                "source": "agent",
                "timestamp": "2026-10-01T00:00:00Z",
                "message": [
                    {"type": "text", "text": "running tests"},
                    {"type": "image", "source": {"media_type": "image/png", "path": "a.png"}},
                    {
                        "type": "audio",
                        "source": {"media_type": "audio/mp3", "path": "a.mp3", "duration_sec": 1.2},
                    },
                ],
                "tool_calls": [
                    {"tool_call_id": "c1", "function_name": "shell", "arguments": {"cmd": "pytest"}}
                ],
                "observation": {
                    "results": [
                        {
                            "source_call_id": "c1",
                            "content": "Script completed",
                            "subagent_trajectory_ref": [{"trajectory_id": "sub1"}],
                        }
                    ]
                },
                "metrics": {"prompt_tokens": 10, "completion_tokens": 5},
            },
        ],
        "subagent_trajectories": [
            {
                "schema_version": "ATIF-v1.8",
                "trajectory_id": "sub1",
                "agent": {"name": "helper", "version": "1.0"},
                "steps": [{"step_id": 1, "source": "agent", "message": "done"}],
            }
        ],
    }
    base.update(overrides)
    return base


def test_atif_models_validate_multimodal_and_subagents_without_harbor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    payload = _minimal_trajectory()
    with _block_packages(monkeypatch):
        doc = Trajectory.model_validate(payload)
        audio = doc.steps[2].message[2]
        assert isinstance(audio, ContentPart)
        assert isinstance(audio.source, AudioSource)
        assert audio.source.media_type == "audio/mpeg"

        trace_dir = tmp_path / "trace"
        trace_dir.mkdir()
        (trace_dir / "trajectory.json").write_text(json.dumps(payload), encoding="utf-8")

        loaded = load_trajectory(trace_dir)
        assert loaded is not None
        assert loaded.agent_turns == 2

        builder = SpanBuilder("trial-1")
        root = builder.add(_span_spec("checkpoint_1"))
        project_trajectory(
            builder,
            trace_dir,
            root,
            first_checkpoint=True,
            read=lambda p: p.read_text(encoding="utf-8"),
        )
        assert any(span.span_type == "TOOL_CALL" for span in builder.spans)
        assert Step(step_id=1, source="user", message="hi", timestamp=None).timestamp is None


def test_warm_agent_imports_is_idempotent_and_workflow_runner_validates_options(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from types import ModuleType

    from raidar.engine.trial.environment import LAZY_AGENT_IMPORTS, warm_agent_imports
    from raidar.subject.workflow.runner import WorkflowRunner

    for name in LAZY_AGENT_IMPORTS:
        monkeypatch.setitem(sys.modules, name, ModuleType(name))
    asyncio.run(warm_agent_imports())

    assert WorkflowRunner.name() == "raidar-workflow"
    runner = WorkflowRunner.__new__(WorkflowRunner)
    runner.options = None
    with pytest.raises(TypeError, match="without its options"):
        _ = runner.runner_options


def _span_spec(name: str) -> Any:
    from raidar.evaluation.review.projection.spans import SpanSpec

    return SpanSpec(name=name, span_type="AGENT_ROOT", status="OK")


@pytest.mark.parametrize(
    "case",
    [
        lambda: ContentPart(type="text"),
        lambda: ContentPart(
            type="text", text="x", source=ImageSource(media_type="image/png", path="a.png")
        ),
        lambda: ContentPart(type="image"),
        lambda: ContentPart(
            type="image", text="no", source=ImageSource(media_type="image/png", path="a.png")
        ),
        lambda: ContentPart(type="image", source=AudioSource(media_type="audio/wav", path="a.wav")),
        lambda: AudioSource.model_validate({"media_type": 123, "path": "a.wav"}),
        lambda: SubagentTrajectoryRef(),
        lambda: Step(step_id=1, source="user", message="hi", timestamp="not-a-timestamp"),
        lambda: Step(step_id=1, source="user", message="hi", model_name="gpt"),
        lambda: Step(step_id=1, source="agent", message="hi", llm_call_count=0, metrics=Metrics()),
        lambda: Trajectory(
            agent=Agent(name="a", version="1"),
            steps=[Step(step_id=2, source="user", message="bad id")],
        ),
        lambda: Trajectory(
            agent=Agent(name="a", version="1"),
            steps=[Step(step_id=1, source="user", message="ok")],
            subagent_trajectories=[
                Trajectory(
                    agent=Agent(name="sub", version="1"),
                    steps=[Step(step_id=1, source="user", message="no id")],
                )
            ],
        ),
        lambda: Trajectory(
            agent=Agent(name="a", version="1"),
            steps=[Step(step_id=1, source="user", message="ok")],
            subagent_trajectories=[
                Trajectory(
                    trajectory_id="dup",
                    agent=Agent(name="sub", version="1"),
                    steps=[Step(step_id=1, source="user", message="1")],
                ),
                Trajectory(
                    trajectory_id="dup",
                    agent=Agent(name="sub", version="1"),
                    steps=[Step(step_id=1, source="user", message="2")],
                ),
            ],
        ),
        lambda: Trajectory(
            agent=Agent(name="a", version="1"),
            steps=[
                Step(
                    step_id=1,
                    source="agent",
                    message="call",
                    tool_calls=[ToolCall(tool_call_id="c1", function_name="f", arguments={})],
                    observation=Observation(
                        results=[ObservationResult(source_call_id="missing", content="x")]
                    ),
                )
            ],
        ),
    ],
)
def test_atif_models_reject_invalid_documents(case: Any) -> None:
    with pytest.raises(ValidationError):
        case()


# --- Core CLI and Harbor-only route checks without Harbor/LiteLLM ---------------------------


def test_core_cli_and_pricing_run_without_harbor_or_litellm(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runner = CliRunner()
    with _block_packages(monkeypatch):
        assert (
            pricing.price_tokens(
                "gpt-6-luna", prompt=100, completion=50, cache_read=0, cache_write=0
            )
            is None
        )

        help_res = runner.invoke(main, ["--help"])
        assert help_res.exit_code == 0, help_res.output
        assert "validate" in help_res.output

        agents_res = runner.invoke(main, ["agent", "list"])
        assert agents_res.exit_code == 0, agents_res.output
        assert "codex" in agents_res.output

        ledger_res = runner.invoke(main, ["ledger", "check"])
        assert ledger_res.exit_code == 0, ledger_res.output


def test_harbor_only_routes_fail_with_actionable_error_without_harbor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pin = HarnessPin(
        npm_package="@openai/codex", version="0.156.1", executable="codex", harbor_agent="codex"
    )
    with _block_packages(monkeypatch):
        with pytest.raises(HarborUnavailableError, match=r"raidar\[harbor\]"):
            agent_config.effective_agent_timeout_s(60)
        with pytest.raises(HarborUnavailableError, match=r"raidar\[harbor\]"):
            provenance.setup_limit(None)
        placeholder: Any = cast(Any, None)
        with pytest.raises(HarborUnavailableError, match=r"raidar\[harbor\]"):
            provenance.effective_limits(placeholder)
        with pytest.raises(HarborUnavailableError, match=r"raidar\[harbor\]"):
            network.restrict_trial_network(tmp_path, runtime="python", provider="openai")
        with pytest.raises(HarborUnavailableError, match=r"raidar\[harbor\]"):
            task_config.configure_trial_task(
                tmp_path, ("checkpoint_1",), placeholder, runtime="python", provider="openai"
            )
        with pytest.raises(HarborUnavailableError, match=r"raidar\[harbor\]"):
            trial_config_module.harbor_trial_config(
                placeholder, placeholder, tmp_path, site=placeholder
            )
        with pytest.raises(HarborUnavailableError, match=r"raidar\[harbor\]"):
            asyncio.run(driver.run_harbor_trial(placeholder, tmp_path))
        with pytest.raises(HarborUnavailableError, match=r"raidar\[harbor\]"):
            harbor_engine.trial_config(tmp_path, tmp_path, "t1", tmp_path, placeholder)
        with pytest.raises(HarborUnavailableError, match=r"raidar\[harbor\]"):
            asyncio.run(harbor_engine._run_trial(placeholder, tmp_path))
        with pytest.raises(HarborUnavailableError, match=r"raidar\[harbor\]"):
            rewrite.converted_steps(tmp_path)
        with pytest.raises(HarborUnavailableError, match=r"raidar\[harbor\]"):
            rewrite.render_task(tmp_path, tmp_path / "out", placeholder, {})
        with pytest.raises(HarborUnavailableError, match=r"raidar\[harbor\]"):
            pack_harness.harbor_version_command(pin)
        with pytest.raises(HarborUnavailableError, match=r"raidar\[harbor\]"):
            native_agent_class(Harness.CODEX_CLI)
        with pytest.raises(HarborUnavailableError, match=r"raidar\[harbor\]"):
            native_agent_class(Harness.CLAUDE_CODE)
        with pytest.raises(HarborUnavailableError, match=r"raidar\[harbor\]"):
            native_agent_class(Harness.OPENCODE)
        with pytest.raises(HarborUnavailableError, match=r"raidar\[harbor\]"):
            _ = native_module.IsolatedCodex
        with pytest.raises(AttributeError, match="no attribute 'NoSuchSymbol'"):
            _ = native_module.NoSuchSymbol

        class _FakeStore:
            def load(self, _pid: ProblemId) -> Any:
                return type(
                    "_P",
                    (),
                    {
                        "manifest": type(
                            "_M",
                            (),
                            {
                                "dependency_refusal": None,
                                "pack": type("_Pack", (), {"image": "raidar/pack-python:test"})(),
                            },
                        )()
                    },
                )()

        problem_id = ProblemId.parse("scb/circuit_eval.checkpoint_1@38d627ecf668")
        with pytest.raises(HarborUnavailableError, match=r"raidar\[harbor\]"):
            asyncio.run(
                validate_problem(
                    cast(Any, _FakeStore()),
                    problem_id,
                    ValidateOptions(docker_context="default", engine="harbor"),
                )
            )


def test_registry_harbor_native_agents_follows_harbor_availability(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    registry_mod: Any = sys.modules["raidar.subject.agent.adapters.registry"]
    orig_registry = registry_mod.registry
    try:
        with monkeypatch.context() as blocked_mp, _block_packages(blocked_mp):
            importlib.reload(registry_mod)
            assert registry_mod._HARBOR_NATIVE_AGENTS == {}
        importlib.reload(registry_mod)
        assert set(registry_mod._HARBOR_NATIVE_AGENTS) == {
            Harness.CLAUDE_CODE,
            Harness.CODEX_CLI,
            Harness.OPENCODE,
        }
    finally:
        registry_mod.registry = orig_registry
