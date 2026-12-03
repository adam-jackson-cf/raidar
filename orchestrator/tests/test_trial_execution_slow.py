"""Running a job's trials: start order, concurrency, guard wiring, job directory records."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import tomllib
from collections.abc import Sequence
from dataclasses import dataclass, fields, replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import yaml
from click.testing import CliRunner
from harbor.models.trial.config import TrialConfig
from harbor.models.trial.paths import TrialPaths
from harbor.trial.hooks import TrialEvent
from harbor.trial.trial import TrialHookCallback

from raidar.cli import main
from raidar.contract.trial import TrialRecord
from raidar.design.experiment.lock import lock_integrity_issues, spec_source_digest
from raidar.design.experiment.schema import ProtocolSpec
from raidar.design.problem.rewrite import VERIFIER_IMPORT_PATH
from raidar.design.problem.store import ROOT_ENV
from raidar.engine.health.liveness import LIVENESS_REPORT, idle_killed_steps
from raidar.engine.health.reaper import ReapReport, reap_infra_reason, write_reap_report
from raidar.engine.health.records_manifest import RECORDS_MANIFEST, tamper_findings
from raidar.engine.job.provenance import execution_source_digest
from raidar.engine.job.run import execute, load_problems
from raidar.engine.target.config import Selection
from raidar.engine.target.guard import REAP_FILE, TargetGuard, TargetLostError
from raidar.engine.target.health import TargetUnavailableError
from raidar.engine.target.job import JobTarget
from raidar.engine.trial.collect import (
    TrialEvidence,
    ValidityTerms,
    classify_evidence,
    classify_trial,
    execution_validity,
    harness_installs,
)
from raidar.engine.trial.config import TrialSite, harbor_trial_config
from raidar.engine.trial.context import JobContext
from raidar.engine.trial.driver import TrialRun
from raidar.engine.trial.environment import RUN_SCOPED_DOCKER_IMPORT_PATH, run_scope
from raidar.engine.trial.materialise import MaterialiseError, materialise_task
from raidar.engine.trial.plan import PlanOptions, build_plan
from raidar.engine.trial.progression import progression_rule
from raidar.engine.trial.provision import TrialProvision
from raidar.engine.trial.workspace import SEED_SLUG
from raidar.grading.guard import install_leak_guard
from raidar.grading.records import load_pre_agent_leak, step_record_dir
from raidar.grading.step import VerifierSettings
from raidar.subject.environment.python.pack_definition import load_pack_spec
from raidar.subject.workflow.runner import WorkflowRunner
from tests.execution_support import (
    ImportedFixture,
    StepOutcome,
    classification_context,
    fake_engine_target,
    locked_experiment,
    trial_evidence,
    validated_fixture,
    write_trial,
)
from tests.health_support import write_agent_session
from tests.verifier_support import FakeAgentEnvironment

pytestmark = pytest.mark.slow

SELECTION = Selection.of(fake_engine_target("orbstack"))


def _no_reap(trial_id: str, trials_dir: Path) -> dict[str, Any]:
    return {}


def _stub_docker_image(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, present: bool) -> None:
    docker = tmp_path / "docker"
    response = """printf '%s\\n' '[{"Id":"sha256:fixture"}]'\n""" if present else "exit 1\n"
    docker.write_text(
        '#!/bin/sh\n[ "$#" -eq 3 ] && [ "$1 $2" = "image inspect" ] || exit 2\n' + response
    )
    docker.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path), prepend=os.pathsep)


@pytest.fixture(scope="module")
def fixture_problem(tmp_path_factory: pytest.TempPathFactory) -> ImportedFixture:
    return validated_fixture(tmp_path_factory.mktemp("problems"))


def _plan(tmp_path: Path, fixture: ImportedFixture, **changes: Any) -> Any:
    loaded, lock, _ = locked_experiment(
        tmp_path / "exp",
        fixture.ref,
        environment={"compose_init": False},
        assessment={
            "scorers": ["correctness@10"],
            "inventory_policy": {"generated_globs": ["gen/**"]},
        },
        **changes,
    )
    return build_plan(
        loaded,
        lock,
        store=fixture.store,
        pack=load_pack_spec(),
        options=PlanOptions(attempts=(0,)),
    )


@pytest.mark.parametrize(
    ("protocol", "verifier"),
    [({}, (True, 2 * 900 + 600)), ({"verifier_coverage": "offline"}, (False, 900 + 600))],
)
def test_the_verifier_runs_the_coverage_pass_unless_the_protocol_defers_it(
    tmp_path: Path,
    fixture_problem: ImportedFixture,
    monkeypatch: pytest.MonkeyPatch,
    protocol: dict[str, str],
    verifier: tuple[bool, int],
) -> None:
    coverage, timeout = verifier
    monkeypatch.setenv(ROOT_ENV, str(fixture_problem.store.root))
    monkeypatch.setattr("raidar.engine.trial.config.with_host_auth", lambda config, harness: config)
    plan = _plan(tmp_path, fixture_problem, protocol=protocol)

    config = harbor_trial_config(
        plan,
        plan.selected_trials()[0],
        tmp_path / "task",
        site=TrialSite(
            trials_dir=tmp_path / "trials",
            bundle_root=tmp_path / "bundle",
            docker_context="orbstack",
        ),
    )

    assert config.verifier.kwargs["coverage"] is coverage
    assert config.verifier.override_timeout_sec == timeout


def _recorded_trial(config: TrialConfig, outcomes: Sequence[StepOutcome]) -> TrialRun:
    trial_dir = write_trial(config.trials_dir / config.trial_name, outcomes, seeded=True)
    (trial_dir / "config.json").write_text(config.model_dump_json())
    for outcome in outcomes:
        write_agent_session(trial_dir, outcome.name)
    return TrialRun(trial_dir, None)


@dataclass
class _GuardedTrial:
    """The parts of a Harbor trial the leak guard uses."""

    paths: TrialPaths
    agent_environment: FakeAgentEnvironment
    hooks: dict[TrialEvent, list[Any]]

    def add_hook(self, event: TrialEvent, hook: TrialHookCallback) -> None:
        self.hooks.setdefault(event, []).append(hook)


async def _recorded_guarded_trial(
    config: TrialConfig, outcomes: Sequence[StepOutcome], bundle_root: Path, leaked: bool
) -> TrialRun:
    outcome = _recorded_trial(config, outcomes)
    hooks: dict[TrialEvent, list[Any]] = {}
    planted = "TESTS\t/tests/private.py\n" if leaked else ""
    trial = _GuardedTrial(
        TrialPaths(outcome.trial_dir),
        FakeAgentEnvironment(leak_stdout=planted + "RAIDAR_LEAK_SCAN_DONE\n"),
        hooks,
    )
    install_leak_guard(trial, bundle_root)
    event = SimpleNamespace(
        result=SimpleNamespace(step_results=[SimpleNamespace(step_name="checkpoint_1")])
    )
    for hook in hooks[TrialEvent.AGENT_START]:
        await hook(event)
    return outcome


@pytest.mark.parametrize("leaked", [False, True])
def test_a_run_materialises_each_trial_and_writes_step_results(
    tmp_path: Path, fixture_problem: ImportedFixture, monkeypatch: pytest.MonkeyPatch, leaked: bool
) -> None:
    monkeypatch.setenv(ROOT_ENV, str(fixture_problem.store.root))
    _stub_docker_image(tmp_path, monkeypatch, present=True)
    monkeypatch.setattr("raidar.engine.trial.config.with_host_auth", lambda config, harness: config)
    protocol = {"progression": "halt_on_failure", "min_reward": 1.0}
    plan = _plan(tmp_path, fixture_problem, protocol=protocol)
    seen: list[TrialConfig] = []
    provided: list[Sequence[TrialProvision]] = []

    async def fake_runner(
        config: TrialConfig, bundle_root: Path, provisions: Sequence[TrialProvision] = ()
    ) -> TrialRun:
        seen.append(config)
        provided.append(provisions)
        outcomes = [StepOutcome("checkpoint_1", passed=False)]  # halts after checkpoint 1
        return await _recorded_guarded_trial(config, outcomes, bundle_root, leaked)

    ctx = JobContext(
        plan=plan,
        job_dir=tmp_path / "jobs" / plan.experiment_id / "r1",
        job_id="r1",
        problems=load_problems(plan, fixture_problem.store),
        target=JobTarget(SELECTION),
        runner=fake_runner,
    )
    records = asyncio.run(execute(ctx))
    assert [r.trial.trial_id for r in records] == [t.trial_id for t in plan.selected_trials()]
    if leaked:
        _assert_hidden_inputs_blocked(ctx, records)
        return
    config = seen[0]
    assert config.verifier.import_path == VERIFIER_IMPORT_PATH
    kwargs = config.verifier.kwargs
    assert kwargs["oracle_bundle"] == str(ctx.problems[0].bundle.root)
    assert kwargs["snapshot_source"] == "artifact"
    assert kwargs["docker_context"] == "orbstack"
    # The Compose project is scoped to this job directory (no cross-run collision).
    assert (config.environment.import_path, config.environment.kwargs) == (
        RUN_SCOPED_DOCKER_IMPORT_PATH,
        {"run_scope": run_scope(ctx.trials_dir)},
    )
    # The verifier kwargs are ones the Raidar verifier accepts.
    assert set(kwargs) <= {item.name for item in fields(VerifierSettings)}
    assert config.agent.import_path == WorkflowRunner.import_path()
    assert config.agent.kwargs["inner_agent"]["kwargs"]["version"] == "0.156.1"
    task = Path(config.task.path or "")
    toml = tomllib.loads((task / "task.toml").read_text())
    assert [s["min_reward"] for s in toml["steps"]] == [{"halt_gate": 1.0}] * 2
    assert (task / "steps" / "checkpoint_1" / "workdir" / "setup.sh").is_file()
    assert [[p.slug for p in given] for given in provided] == [[SEED_SLUG]] * len(records)
    record = next(r for r in records if r.trial.arm == "baseline")
    assert [a.checkpoint_state.value for a in record.step_results] == ["failed", "not_attempted"]
    assert record.reached == (True, False)
    assert record.reached_source == "executed"
    assert record.valid
    phases = {p.phase for p in record.phases}
    assert {"arm_apply", "per_step_reset", "raidar_result_write"} <= phases
    job_dir = ctx.job_dir
    stored = json.loads((job_dir / "trial-records" / f"{record.trial.trial_id}.json").read_text())
    assert stored["step_results"][0]["checkpoint_state"] == "failed"
    manifest = json.loads((job_dir / "job.json").read_text())
    assert (manifest["partial"], manifest["summary"]["valid"]) == (True, len(records))
    _assert_provenance(manifest, plan.concurrency)
    _assert_job_provenance(manifest, job_dir)
    assert json.loads((job_dir / "plan.json").read_text())["lock_sha256"] == plan.lock_sha256
    _assert_run_keeps_its_lock_and_settings(job_dir, plan.lock_sha256)
    with pytest.raises(FileExistsError):
        asyncio.run(execute(ctx))


def _assert_hidden_inputs_blocked(ctx: JobContext, records: Sequence[TrialRecord]) -> None:
    for record in records:
        assert not record.valid
        assert record.trial_exception == "LeakScanError"
        assert record.step_results[0].infra_reasons == ("runner_exception:LeakScanError",)
        stored = json.loads(
            (ctx.job_dir / "trial-records" / f"{record.trial.trial_id}.json").read_text()
        )
        assert stored["trial_exception"] == "LeakScanError"
        report = load_pre_agent_leak(
            step_record_dir(ctx.trials_dir / record.trial.trial_id, "checkpoint_1")
        )
        assert report is not None
        assert report.clean is False
        assert report.tests_dir_entries == ("/tests/private.py",)


def _assert_job_provenance(manifest: dict[str, Any], job_dir: Path) -> None:
    runner = manifest["runner"]
    assert set(runner) == {"commit", "dirty", "toolchain_sha256", "execution_sha256"}
    assert runner["toolchain_sha256"] == spec_source_digest()
    assert runner["execution_sha256"] == execution_source_digest()
    assert set(manifest["recipes"]) == {"pack", "graders"}
    assert all(len(digest) == 16 for digest in manifest["recipes"]["graders"].values())
    limits = manifest["effective_limits"]
    assert limits["agent_s"] == {"baseline": 1800.0, "guided": 1800.0}
    assert limits["verifier_s"] == 2 * 900 + 600
    assert limits["multipliers"]["timeout_multiplier"] == 1.0
    sealed = manifest["records_manifests"]
    assert set(sealed) == set(manifest["selected"])
    for trial, digest in sealed.items():
        trial_dir = job_dir / "trials" / trial
        assert hashlib.sha256((trial_dir / RECORDS_MANIFEST).read_bytes()).hexdigest() == digest
        files = json.loads((trial_dir / RECORDS_MANIFEST).read_text())["files"]
        assert f"trial-records/{trial}.json" in files
        assert all(not name.endswith(RECORDS_MANIFEST) for name in files)
        assert (
            tamper_findings(trial_dir, job_dir / "trial-records" / f"{trial}.json", job_dir, digest)
            == []
        )


def _assert_provenance(manifest: dict[str, Any], concurrency: int) -> None:
    assert manifest["mechanics_epoch"] == "mechanics-v1"
    assert "docker_context" not in manifest
    assert manifest["execution_target"] == {
        "name": "test",
        "kind": "docker",
        "docker_context": "orbstack",
        "trusted": True,
        "transport": None,
        "max_concurrency": None,
        "effective_concurrency": concurrency,
        "docker": None,
        "grader": {"name": "test", "docker_context": "orbstack"},
    }


def test_a_lost_target_marks_the_trial_and_aborts_the_job_before_the_next_trial(
    tmp_path: Path, fixture_problem: ImportedFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(ROOT_ENV, str(fixture_problem.store.root))
    _stub_docker_image(tmp_path, monkeypatch, present=True)
    monkeypatch.setattr("raidar.engine.trial.config.with_host_auth", lambda config, harness: config)
    loaded, lock, _ = locked_experiment(
        tmp_path / "exp",
        fixture_problem.ref,
        kind="smoke",
        environment={"compose_init": False},
        analysis={"baseline_arm": "baseline", "attempts": 2, "seed": 1, "concurrency": 1},
    )
    plan = build_plan(
        loaded,
        lock,
        store=fixture_problem.store,
        pack=load_pack_spec(),
        options=PlanOptions(arms=("baseline",), max_checkpoints=1),
    )
    first, second = (t.trial_id for t in plan.selected_trials())
    up = [True]
    started: list[str] = []

    def ensure(timeout_s: float) -> None:
        if not up[0]:
            raise TargetUnavailableError("daemon down")

    async def fake_runner(
        config: TrialConfig, bundle_root: Path, provisions: Sequence[TrialProvision] = ()
    ) -> TrialRun:
        started.append(config.trial_name)
        up[0] = False  # the daemon goes away during the first trial
        raise RuntimeError("compose up failed: cannot connect to the Docker daemon")

    guard = TargetGuard(
        target=SELECTION.trial,
        healthy=lambda: up[0],
        ensure=ensure,
        reap=_no_reap,
        reconnect_s=0.0,
    )
    ctx = JobContext(
        plan=plan,
        job_dir=tmp_path / "run",
        job_id="r",
        problems=load_problems(plan, fixture_problem.store),
        target=JobTarget(SELECTION, None, guard),
        runner=fake_runner,
    )

    with pytest.raises(TargetLostError):
        asyncio.run(execute(ctx))

    assert started == [first]  # nothing more was scheduled
    stored = json.loads((ctx.job_dir / "trial-records" / f"{first}.json").read_text())
    checks = {check["name"]: check for check in stored["validity"]["checks"]}
    assert checks["target_reachable"]["passed"] is False
    assert "agent_idle" not in checks  # an idle kill is classified like an agent timeout
    assert json.loads((ctx.trials_dir / first / REAP_FILE).read_text())["reconnected"] is False
    assert not (ctx.job_dir / "trial-records" / f"{second}.json").exists()
    assert json.loads((ctx.job_dir / "job.json").read_text())["aborted"] == "TargetLostError"


def _assert_run_keeps_its_lock_and_settings(job_dir: Path, lock_sha256: str) -> None:
    """The run keeps the lock it executed under, so review/analysis still find it
    after the experiment's lock is relocked or overwritten, and its assessor settings."""
    kept = json.loads((job_dir / "job.lock.json").read_text())
    assert kept["lock_sha256"] == lock_sha256
    assert not lock_integrity_issues(kept)
    assessment = yaml.safe_load((job_dir / "assessment-config.yaml").read_text())
    assert assessment["inventory_policy"]["generated_globs"] == ["gen/**"]


def test_a_trial_that_raises_is_recorded_as_infra_and_the_run_completes(
    tmp_path: Path, fixture_problem: ImportedFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(ROOT_ENV, str(fixture_problem.store.root))
    _stub_docker_image(tmp_path, monkeypatch, present=True)
    monkeypatch.setattr("raidar.engine.trial.config.with_host_auth", lambda config, harness: config)
    loaded, lock, _ = locked_experiment(
        tmp_path / "exp",
        fixture_problem.ref,
        kind="smoke",
        environment={"compose_init": False},
        analysis={"baseline_arm": "baseline", "attempts": 2, "seed": 1, "concurrency": 2},
    )
    plan = build_plan(
        loaded,
        lock,
        store=fixture_problem.store,
        pack=load_pack_spec(),
        options=PlanOptions(arms=("baseline",), max_checkpoints=1),
    )
    failing = plan.selected_trials()[0].trial_id

    async def fake_runner(
        config: TrialConfig, bundle_root: Path, provisions: Sequence[TrialProvision] = ()
    ) -> TrialRun:
        if config.trial_name == failing:
            raise RuntimeError("Trial.create: docker unreachable")
        await asyncio.sleep(0)  # yield: the sibling runs while the failure is handled
        outcomes = [StepOutcome("checkpoint_1")]
        return _recorded_trial(config, outcomes)

    ctx = JobContext(
        plan=plan,
        job_dir=tmp_path / "run",
        job_id="r",
        problems=load_problems(plan, fixture_problem.store),
        target=JobTarget(SELECTION),
        runner=fake_runner,
    )
    records = {r.trial.trial_id: r for r in asyncio.run(execute(ctx))}
    assert set(records) == {t.trial_id for t in plan.selected_trials()}
    broken = records.pop(failing)
    assert [a.checkpoint_state.value for a in broken.step_results] == [
        "infra_error",
        "not_attempted",
    ]
    assert broken.step_results[0].infra_reasons == ("runner_exception:RuntimeError",)
    assert broken.trial_exception == "RuntimeError"
    assert not broken.valid
    assert "docker unreachable" in broken.validity.checks[0].detail
    assert (ctx.trials_dir / failing / "raidar-runner-error.txt").is_file()
    assert (ctx.job_dir / "trial-records" / f"{failing}.json").is_file()
    (sibling,) = records.values()
    assert sibling.valid
    manifest = json.loads((ctx.job_dir / "job.json").read_text())
    assert manifest["finished_at"]
    assert "aborted" not in manifest
    assert manifest["summary"]["trials"] == 2
    assert manifest["summary"]["valid"] == 1


def test_verifier_override_carries_reference_solutions_only_then(
    tmp_path: Path, fixture_problem: ImportedFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(ROOT_ENV, str(fixture_problem.store.root))
    _stub_docker_image(tmp_path, monkeypatch, present=False)
    loaded, lock, _ = locked_experiment(
        tmp_path / "exp", fixture_problem.ref, kind="smoke", environment={"compose_init": False}
    )
    plan = build_plan(
        loaded,
        lock,
        store=fixture_problem.store,
        pack=load_pack_spec(),
        options=PlanOptions(
            arms=("baseline",), attempts=(0,), max_checkpoints=1, agent_override="oracle"
        ),
    )
    tasks: list[Path] = []

    async def fake_runner(
        config: TrialConfig, bundle_root: Path, provisions: Sequence[TrialProvision] = ()
    ) -> TrialRun:
        tasks.append(Path(config.task.path or ""))
        assert config.agent.name == "oracle"
        return TrialRun(
            write_trial(
                config.trials_dir / config.trial_name, [StepOutcome("checkpoint_1")], seeded=True
            ),
            None,
        )

    ctx = JobContext(
        plan=plan,
        job_dir=tmp_path / "run",
        job_id="r",
        problems=load_problems(plan, fixture_problem.store),
        target=JobTarget(SELECTION),
        runner=fake_runner,
    )
    (record,) = asyncio.run(execute(ctx))
    assert (tasks[0] / "steps/checkpoint_1/solution/solve.sh").is_file()
    assert not (tasks[0] / "steps/checkpoint_2").exists()
    assert record.agent_override == "oracle"
    assert record.truncated_to == 1
    assert record.reached == (True, False)
    assert next(p for p in record.phases if p.phase == "environment_start").condition == "cold"


def test_materialising_refuses_drift_reuse_and_a_compose_mismatch(
    tmp_path: Path, fixture_problem: ImportedFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(ROOT_ENV, str(fixture_problem.store.root))
    plan = _plan(tmp_path, fixture_problem)
    trial = plan.selected_trials()[0]
    source = fixture_problem.store.load(plan.problems[0].ref).task_dir
    arguments = {"steps": trial.steps, "rule": plan.rule}
    with pytest.raises(MaterialiseError, match="planned"):
        materialise_task(
            source, tmp_path / "a", arm=(plan.loaded, trial.arm, "0" * 64), **arguments
        )
    with pytest.raises(MaterialiseError, match="never reused"):
        materialise_task(
            source, tmp_path / "a", arm=(plan.loaded, trial.arm, "0" * 64), **arguments
        )
    with pytest.raises(MaterialiseError, match="no steps"):
        materialise_task(
            source,
            tmp_path / "b",
            arm=(plan.loaded, trial.arm, trial.hashes.arm),
            steps=("checkpoint_9",),
            rule=plan.rule,
        )
    init_loaded, _, _ = locked_experiment(tmp_path / "init", fixture_problem.ref)
    with pytest.raises(MaterialiseError, match="compose init"):
        materialise_task(source, tmp_path / "c", arm=(init_loaded, trial.arm, "x"), **arguments)


def test_materialised_tasks_enforce_network_without_rewriting_the_pinned_source(
    tmp_path: Path, fixture_problem: ImportedFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(ROOT_ENV, str(fixture_problem.store.root))
    plan = _plan(tmp_path, fixture_problem)
    trial = plan.selected_trials()[0]
    source = fixture_problem.store.load(plan.problems[0].ref).task_dir
    original = (source / "task.toml").read_bytes()

    materialised = materialise_task(
        source,
        tmp_path / "task",
        arm=(plan.loaded, trial.arm, trial.hashes.arm),
        steps=trial.steps,
        rule=plan.rule,
    )

    task = tomllib.loads((materialised.path / "task.toml").read_text())
    assert task["environment"]["network_mode"] == "allowlist"
    assert "api.openai.com" in task["environment"]["allowed_hosts"]
    assert all(step["agent"]["network_mode"] == "allowlist" for step in task["steps"])
    assert (source / "task.toml").read_bytes() == original


def test_run_command_runs_the_selection_into_the_runs_dir(
    tmp_path: Path, fixture_problem: ImportedFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(ROOT_ENV, str(fixture_problem.store.root))
    # API-key auth with a placeholder so the credential preflight never depends on the host.
    monkeypatch.setenv("CODEX_AUTH_MODE", "api")
    monkeypatch.setenv("OPENAI_API_KEY", "x" * 24)
    loaded, _, _ = locked_experiment(
        tmp_path / "exp", fixture_problem.ref, environment={"compose_init": False}
    )
    contexts: list[JobContext] = []

    async def fake_execute(ctx: JobContext) -> list[Any]:
        contexts.append(ctx)
        return []

    seen_names: list[str | None] = []

    def fake_job_target(name: str | None) -> JobTarget:
        seen_names.append(name)
        return JobTarget(SELECTION, None, TargetGuard.for_target(SELECTION.trial, reap=_no_reap))

    monkeypatch.setattr("raidar.cli.execution.execute", fake_execute)
    monkeypatch.setattr("raidar.cli.execution.job_target", fake_job_target)
    runner = CliRunner()
    arguments = ["run", str(loaded.path), "--arm", "baseline", "--attempt", "1", "--target", "t"]
    jobs = ["--jobs-dir", str(tmp_path / "jobs"), "--job-id", "x"]
    refused = runner.invoke(main, [*arguments, *jobs])
    assert refused.exit_code != 0
    assert "no clean smoke job matches this ab-test experiment" in refused.output
    assert not contexts
    result = runner.invoke(main, [*arguments, *jobs, "--allow-unsmoked"])
    assert result.exit_code == 0, result.output
    (ctx,) = contexts
    assert ctx.admission is not None
    assert ctx.admission["overridden"] is True
    assert seen_names == ["t", "t"]
    assert ctx.target.selection is SELECTION
    assert ctx.job_dir == (tmp_path / "jobs" / loaded.spec.id / "x").resolve()
    assert [t.trial_id for t in ctx.plan.selected_trials()] == ["b01-p0-baseline"]
    assert set(ctx.problems) == {0}
    none = runner.invoke(main, ["run", str(loaded.path), "--arm", "baseline", "--attempt", "7"])
    assert none.exit_code != 0


def test_the_trial_directory_reader_yields_the_evidence_classification_decides_on(
    tmp_path: Path,
) -> None:
    steps = tuple(f"checkpoint_{k}" for k in range(1, 4))
    outcomes = [
        StepOutcome("checkpoint_1", passed=False, exception="NonZeroAgentExitCodeError"),
        StepOutcome("checkpoint_2"),
        StepOutcome("checkpoint_3", passed=None),
    ]
    trial_dir = write_trial(tmp_path / "trial", outcomes)
    (trial_dir / LIVENESS_REPORT).write_text(
        json.dumps({"phases": [{"step": "checkpoint_1", "decision": "idle_killed"}]})
    )
    (trial_dir / "trial.log").write_text("Running command: npm install -g @openai/codex@0.157.0\n")
    residual = ReapReport("agent", (), ("42 sleep",), None)
    write_reap_report(step_record_dir(trial_dir, "checkpoint_2"), residual)
    reap = reap_infra_reason(residual.as_json())
    assert reap is not None
    task_dir = tmp_path / "task"
    (task_dir / "steps" / "checkpoint_1").mkdir(parents=True)
    (task_dir / "steps" / "checkpoint_1" / "instruction.md").write_bytes(b"do it")

    read = classify_trial(trial_dir, classification_context(steps, task_dir=task_dir))

    memory = trial_evidence(outcomes, idle_killed=("checkpoint_1",))
    reaped = replace(memory.steps["checkpoint_2"], reap=reap)
    evidence = TrialEvidence(memory.result, {**memory.steps, "checkpoint_2": reaped}, None)
    expected = classify_evidence(classification_context(steps), evidence)
    assert read[0].instruction_sha256 == hashlib.sha256(b"do it").hexdigest()
    assert [r.model_copy(update={"instruction_sha256": None}) for r in read] == list(expected)
    assert read[1].infra_reasons == (reap,)
    assert idle_killed_steps(trial_dir) == {"checkpoint_1"}
    assert harness_installs(trial_dir) == ["0.157.0"]
    rule = progression_rule(ProtocolSpec())
    checks = execution_validity(trial_dir, read, ValidityTerms("0.156.1", rule)).checks
    assert not next(c for c in checks if c.name == "agent_version").passed
    never_started = tmp_path / "never-started"
    never_started.mkdir()
    unstarted = classify_trial(never_started, classification_context(steps))
    assert unstarted[0].infra_reasons == ("not_started:no_result",)
