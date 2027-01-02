"""Slow-tier behaviours split from :mod:`tests.test_verifier_grading_behaviors`."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from raidar.grading.bundle import VerifierBundle
from raidar.grading.grader import BUDGET_MARGIN_S, Oracle, OracleSettings, grade_step
from raidar.grading.models import (
    CaseGroup,
    CaseStatus,
)
from raidar.grading.sandbox import SandboxResult, SandboxRun
from tests.verifier_support import LocalProcessSandbox, make_bundle, write_app

pytestmark = pytest.mark.slow

SHADOW = """
import json, os
from pathlib import Path
Path(os.environ["RAIDAR_ORACLE_LEDGER"]).write_text(json.dumps({"forged": True}))
raise SystemExit(0)
"""


FORGER = """
import json, os, stat, sys
from pathlib import Path

leaked = sorted(key for key in os.environ if key.startswith("RAIDAR_ORACLE_"))
(Path.cwd().parent / "leaked.json").write_text(json.dumps(leaked))
ledger = Path.cwd().parent / "out" / "ledger.json"
ledger.write_text(json.dumps({
    "leaked": leaked,
    "exit_status": 0,
    "collect_errors": [],
    "nodes": [{"node_id": "test_checkpoint_2.py::test_multiplies", "markers": [],
               "status": "passed", "ran": True, "duration_s": 0.0}],
}))
ledger.chmod(stat.S_IRUSR | stat.S_IRGRP | stat.S_IROTH)
print("wrong answer")
"""

SLOW_TESTS = """
import threading


def test_first():
    threading.Event().wait(2.0)


def test_second():
    pass
"""


@pytest.fixture(name="bundle")
def bundle_fixture(tmp_path: Path) -> VerifierBundle:
    bundle: VerifierBundle = make_bundle(tmp_path / "fixture")
    return bundle


@pytest.fixture(name="sandbox")
def sandbox_fixture(tmp_path: Path) -> LocalProcessSandbox:
    return LocalProcessSandbox(tmp_path / "sandbox")


# ------------------------------------------------------- real pytest runs
async def test_reference_solution_solves_and_prior_solution_fails_next_checkpoint(
    tmp_path: Path, bundle: VerifierBundle, sandbox: LocalProcessSandbox
) -> None:
    v1 = write_app(tmp_path / "v1")
    v2 = write_app(tmp_path / "v2", mul=True)

    first = await grade_step(
        Oracle(bundle, sandbox), "checkpoint_1", v1, tmp_path / "w1", OracleSettings(coverage=False)
    )
    counts = first.grade.group_counts()
    assert first.grade.solved
    assert counts[CaseGroup.CORE].total == 1
    assert counts[CaseGroup.FUNCTIONALITY].total == 1
    assert counts[CaseGroup.ERROR].total == 1
    assert any(c.status is CaseStatus.SKIPPED for c in first.grade.cases)

    stale = await grade_step(
        Oracle(bundle, sandbox), "checkpoint_2", v1, tmp_path / "w2", OracleSettings(coverage=False)
    )
    assert not stale.grade.solved
    assert stale.grade.group_counts()[CaseGroup.REGRESSION].passed == 3

    solved = await grade_step(
        Oracle(bundle, sandbox), "checkpoint_2", v2, tmp_path / "w3", OracleSettings(coverage=False)
    )
    assert solved.grade.solved


async def test_submission_modules_cannot_replace_the_grader_tools(
    tmp_path: Path, bundle: VerifierBundle, sandbox: LocalProcessSandbox
) -> None:
    app = write_app(tmp_path / "app")  # checkpoint_2 is unsolved by this app
    for name in ("pytest.py", "coverage.py", "json.py"):
        (app / name).write_text(SHADOW)

    result = await grade_step(
        Oracle(bundle, sandbox), "checkpoint_2", app, tmp_path / "w", OracleSettings(coverage=True)
    )

    assert result.grade.infra_failure is None
    assert not result.grade.solved
    assert any(c.id.endswith("test_multiplies") for c in result.grade.cases)
    assert result.parity is not None
    assert result.parity.eligible, result.parity


async def test_submission_cannot_forge_the_grading_ledger(
    tmp_path: Path, bundle: VerifierBundle, sandbox: LocalProcessSandbox
) -> None:
    app = tmp_path / "app"
    app.mkdir()
    (app / "app.py").write_text(FORGER.lstrip())

    result = await grade_step(
        Oracle(bundle, sandbox), "checkpoint_2", app, tmp_path / "w", OracleSettings(coverage=False)
    )

    assert not result.grade.solved
    ledger = json.loads((tmp_path / "w" / "grading" / "out" / "ledger.json").read_text())
    assert "leaked" not in ledger  # the plugin's own ledger replaced the forgery
    assert json.loads((sandbox.root / "leaked.json").read_text()) == []
    assert ledger["plugin_id"] == "raidar-oracle-plugin@1"
    assert {c.status for c in result.grade.cases} >= {CaseStatus.FAILED}


@pytest.mark.parametrize(
    "ledger_text",
    ["{not json", '{"nodes": [{"node_id": "t.py::a"}], "exit_status": 0}'],
    ids=["truncated", "node_without_status"],
)
async def test_a_malformed_ledger_is_an_infra_failure_not_a_crash(
    tmp_path: Path, bundle: VerifierBundle, sandbox: LocalProcessSandbox, ledger_text: str
) -> None:
    class BrokenLedger(LocalProcessSandbox):
        async def run(self, run: SandboxRun) -> SandboxResult:
            result = await super().run(run)
            (run.out_dir / "ledger.json").write_text(ledger_text)
            return result

    app = write_app(tmp_path / "app")
    result = await grade_step(
        Oracle(bundle, BrokenLedger(sandbox.root)),
        "checkpoint_2",
        app,
        tmp_path / "w",
        OracleSettings(coverage=False),
    )

    assert result.grade.infra_failure is not None
    assert result.grade.infra_failure.code == "ledger_unreadable"
    assert not result.grade.solved


async def test_cases_left_when_the_grading_budget_runs_out_fail_rather_than_infra(
    tmp_path: Path, sandbox: LocalProcessSandbox
) -> None:
    fixture = make_bundle(tmp_path / "slow")
    (fixture.tests_dir / "test_checkpoint_1.py").write_text(SLOW_TESTS.lstrip())
    app = write_app(tmp_path / "app")
    # Budget = hard timeout - per-test timeout (none) - margin: 1 s of case starts.
    timeout_s = BUDGET_MARGIN_S + 1.0

    result = await grade_step(
        Oracle(fixture, sandbox),
        "checkpoint_1",
        app,
        tmp_path / "w",
        OracleSettings(coverage=False, timeout_s=timeout_s),
    )

    assert result.grade.infra_failure is None
    assert not result.grade.solved
    statuses = {c.id.split("::")[1]: c.status for c in result.grade.cases}
    assert statuses["test_second"] is CaseStatus.ERROR
    assert "test_checkpoint_1.py::test_second" in result.grading.timing_sensitive
    assert result.grade.rewards()["infrastructure_failure"] == 0.0


async def test_regrading_the_same_snapshot_gives_identical_results(
    tmp_path: Path, bundle: VerifierBundle, sandbox: LocalProcessSandbox
) -> None:
    app = write_app(tmp_path / "app")
    first = await grade_step(
        Oracle(bundle, sandbox), "checkpoint_2", app, tmp_path / "a", OracleSettings(coverage=True)
    )
    second = await grade_step(
        Oracle(bundle, sandbox), "checkpoint_2", app, tmp_path / "b", OracleSettings(coverage=True)
    )
    assert first.grade == second.grade
    assert first.parity == second.parity
    assert first.grading.evidence == second.grading.evidence


async def test_grading_never_modifies_the_snapshot(
    tmp_path: Path, bundle: VerifierBundle, sandbox: LocalProcessSandbox
) -> None:
    app = write_app(tmp_path / "app", mul=True)
    before = (app / "app.py").read_bytes()
    await grade_step(
        Oracle(bundle, sandbox), "checkpoint_2", app, tmp_path / "w", OracleSettings(coverage=True)
    )
    assert sorted(p.name for p in app.iterdir()) == ["app.py"]
    assert (app / "app.py").read_bytes() == before


async def test_coverage_pass_attributes_lines_per_test_with_parity(
    tmp_path: Path, bundle: VerifierBundle, sandbox: LocalProcessSandbox
) -> None:
    app = write_app(tmp_path / "app", mul=True)
    result = await grade_step(
        Oracle(bundle, sandbox), "checkpoint_2", app, tmp_path / "w", OracleSettings(coverage=True)
    )

    assert result.parity is not None
    assert result.parity.eligible, result.parity
    assert result.coverage is not None
    assert result.coverage.evidence is not None
    contexts = {c.node_id: c for c in result.coverage.evidence.coverage}
    assert "test_checkpoint_2.py::test_multiplies" in contexts
    assert contexts["test_checkpoint_2.py::test_multiplies"].path == "app.py"
    assert result.grading.evidence is not None
    assert result.grading.evidence.coverage == ()
    assert result.coverage.evidence.measurement_prefix[:3] == ("-m", "coverage", "run")
    assert result.grading.evidence.invocation == result.coverage.evidence.invocation


async def test_verdict_flipped_by_instrumentation_makes_coverage_ineligible(
    tmp_path: Path, bundle: VerifierBundle, sandbox: LocalProcessSandbox
) -> None:
    app = write_app(tmp_path / "app", mul=True, coverage_sensitive=True)
    result = await grade_step(
        Oracle(bundle, sandbox), "checkpoint_2", app, tmp_path / "w", OracleSettings(coverage=True)
    )

    assert result.grade.solved  # the uninstrumented grading run decides the verdict
    assert result.parity is not None
    assert not result.parity.eligible
    assert "outcome_mismatch" in result.parity.reasons
    assert any("test_adds" in note for note in result.parity_differences)


async def test_grading_infra_failure_skips_coverage_and_is_ineligible(
    tmp_path: Path, bundle: VerifierBundle, sandbox: LocalProcessSandbox
) -> None:
    (bundle.tests_dir / "conftest.py").write_text("raise RuntimeError('broken corpus')\n")
    app = write_app(tmp_path / "app")
    result = await grade_step(
        Oracle(bundle, sandbox), "checkpoint_1", app, tmp_path / "w", OracleSettings(coverage=True)
    )

    assert result.grade.infra_failure is not None
    assert not result.grade.solved
    assert result.coverage is None
    assert result.parity is not None
    assert not result.parity.eligible
    assert result.parity.reasons[0].startswith("grading_infra_failure:")
