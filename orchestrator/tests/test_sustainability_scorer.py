"""End-to-end tests for ``sustainability@1`` scorer, coverage reader, and Assessment store."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from raidar.contract.references import RefKind, RegistryRef
from raidar.contract.snapshot import tree_digest
from raidar.grading.models import CaseGroup, CaseResult, CaseStatus, ParityVerdict, VerifierGrade
from raidar.grading.records import (
    FORK_EVIDENCE_FILE,
    BundleRef,
    CoverageRef,
    GraderRef,
    SnapshotRef,
    StepRecord,
    step_record_dir,
    stored_snapshot_path,
)
from raidar.scoring.catalog.builtin import (
    REGISTERED_MANIFESTS,
    default_scorer_registry,
    scorer_resolver,
)
from raidar.scoring.framework.context import AssessContext, StepInputs
from raidar.scoring.framework.inventory import InventoryPolicy
from raidar.scoring.framework.rescore import RescoreOutcome
from raidar.scoring.framework.result import (
    TRAJECTORY_SUBJECT,
    AssessResult,
    AssessStatus,
    Observation,
)
from raidar.scoring.framework.store import AssessmentStore
from raidar.scoring.framework.validation import validate_result, validate_scorer_set
from raidar.scoring.sustainability import (
    SUSTAINABILITY,
    SustainabilityScorer,
    sustainability_scorer,
    sustainability_scorer_for_store,
)
from raidar.scoring.sustainability.coverage_reader import (
    OFFLINE_NOT_PRODUCED,
    PARITY_FAILED,
    PARITY_UNAVAILABLE,
    verifier_record_dir,
)
from raidar.scoring.sustainability.crap import compute_crap
from raidar.scoring.sustainability.manifest import (
    BURDEN_DENSITY,
    COMPLEX_BURDEN,
    CRAP_LOAD,
    CRAP_METRIC_IDS,
    CYCLE_MASS,
    DIAGNOSTIC_SUPPRESSION_COUNT,
    DUP_PCT,
    DYNAMIC_EXEC_CALLS,
    EXCESS_CC_SUM_10,
    EXCESS_CC_SUM_15,
    FORWARDING_WRAPPER_COUNT,
    HARD_SUPPRESSION_COUNT,
    HOTSPOT_COUNT_15,
    IMPORT_CYCLE_COUNT,
    MAX_CRAP,
    N_CRAP_OVER_THRESHOLD,
    PROD_MAX_CC,
    PROD_MAX_CRAP,
    SCRATCH_PY_FILES,
    TINY_FILES_BELOW_10_NCLOC,
    UNCOVERED_CC_MASS,
)
from tests.scorer_support import assess_fixed, write_files, write_offline_coverage_entry


def _obs(result: AssessResult, metric: str, subject: str) -> Observation:
    return next(
        item for item in result.observations if item.metric == metric and item.subject == subject
    )


def _sample_branchy_file() -> str:
    lines = ["import helper", "", "def heavy(x: int) -> int:"]
    for idx in range(16):
        lines.append(f"    if x == {idx}:")
        lines.append(f"        return {idx}")
    lines.append("    return -1")
    lines.append("")
    lines.append("def forward(x: int) -> int:")
    lines.append("    return heavy(x)")
    return "\n".join(lines) + "\n"


def _sample_helper_file() -> str:
    return (
        "import app\n\n"
        "def run(v: int) -> int:\n"
        "    a = v + 1  # noqa: F401\n"
        "    b = a * 2  # type: ignore\n"
        "    c = b - 3\n"
        "    d = c + 4\n"
        "    e = d * 5\n"
        "    f = e - 6\n"
        "    return eval('f')\n\n"
        "def run_copy(v: int) -> int:\n"
        "    a = v + 1\n"
        "    b = a * 2\n"
        "    c = b - 3\n"
        "    d = c + 4\n"
        "    e = d * 5\n"
        "    f = e - 6\n"
        "    return eval('f')\n"
    )


def _fork_payload(
    coverage_rows: list[Any],
    *,
    baseline_outcomes: list[tuple[str, str]] | None = None,
    produced_outcomes: list[tuple[str, str]] | None = None,
) -> dict[str, Any]:
    base_list = baseline_outcomes or [("t.py::test_a", "passed")]
    prod_list = produced_outcomes or base_list

    def make_run(cases: list[tuple[str, str]], cov: list[Any]) -> dict[str, Any]:
        return {
            "environment": {"environment_id": "a" * 64},
            "corpus": {"corpus_id": "b" * 64},
            "invocation": {"argv": ["pytest"], "cwd": "/app"},
            "outcomes": [
                {"node_id": nid, "group_type": "Core", "phase": "call", "outcome": out}
                for nid, out in cases
            ],
            "ledger": [{"node_id": nid, "phase": "call", "outcome": out} for nid, out in cases],
            "coverage": cov,
            "process_events": [],
        }

    return {
        "transition_step": "checkpoint_1",
        "baseline": make_run(base_list, []),
        "produced": make_run(prod_list, coverage_rows),
    }


@dataclass(frozen=True)
class _StepOptions:
    graded: bool = True
    coverage_enabled: bool = True
    parity: ParityVerdict | None = None
    fork: dict[str, Any] | None = None


def _build_step(
    trial_dir: Path,
    step_name: str,
    files: Mapping[str, str | bytes],
    opts: _StepOptions | None = None,
) -> StepInputs:
    settings = opts or _StepOptions()
    stored = stored_snapshot_path(step_name)
    snapshot = trial_dir / stored
    write_files(snapshot, files)
    snap_digest = tree_digest(snapshot)
    record: StepRecord | None = None
    record_digest: str | None = None
    if settings.graded:
        grade = VerifierGrade(
            step=step_name,
            checkpoint=step_name,
            cases=(
                CaseResult(
                    id="t.py::test_a",
                    group=CaseGroup.CORE,
                    checkpoint_origin=step_name,
                    status=CaseStatus.PASSED,
                ),
            ),
        )
        record = StepRecord(
            step=step_name,
            checkpoint=step_name,
            bundle=BundleRef(root="bundle", digest="b" * 64, problem="toy"),
            snapshot=SnapshotRef(
                requested="artifact",
                used="artifact",
                digest=snap_digest,
                stored_path=stored,
            ),
            grader=GraderRef(
                image="grader:x", environment_id="sha256:e", image_built=False, timeout_s=60
            ),
            grade=grade,
            summary=grade.summary(),
            coverage=CoverageRef(enabled=settings.coverage_enabled, parity=settings.parity),
            rewards=grade.rewards(),
        )
        rec_dir = step_record_dir(trial_dir, step_name)
        rec_dir.mkdir(parents=True, exist_ok=True)
        if settings.fork is not None:
            (rec_dir / FORK_EVIDENCE_FILE).write_text(json.dumps(settings.fork, sort_keys=True))
        record_digest = f"rec-{step_name}"
    return StepInputs(
        step=step_name,
        reached=True,
        checkpoint=step_name,
        snapshot=snapshot,
        snapshot_digest=snap_digest,
        record=record,
        record_digest=record_digest,
        trace_dir=None,
        trace_digest=None,
        agent_result=None,
    )


def test_sustainability_is_registered_in_catalog_and_resolves_deterministically(
    tmp_path: Path,
) -> None:
    validate_scorer_set(REGISTERED_MANIFESTS)
    registry = default_scorer_registry()
    reg = registry.get("sustainability@1")
    assert reg.manifest == SUSTAINABILITY
    assert isinstance(reg.load(), SustainabilityScorer)
    assert isinstance(reg.load_for_store(tmp_path), SustainabilityScorer)
    assert sustainability_scorer().manifest == SUSTAINABILITY
    assert sustainability_scorer_for_store(tmp_path).manifest == SUSTAINABILITY

    resolver = scorer_resolver()
    ref = RegistryRef.parse(RefKind.SCORER, "sustainability@1")
    first = resolver.resolve(ref, base_dir=tmp_path)
    second = resolver.resolve(ref, base_dir=tmp_path)
    assert first.digest == second.digest
    assert first.binding == {"runtimes": ["python"]}


def _assert_positive_ok(
    result: AssessResult, metric: str, subject: str, floor: float = 0.0
) -> None:
    obs = _obs(result, metric, subject)
    assert obs.status is AssessStatus.OK
    assert obs.value is not None
    assert obs.value > floor


def test_in_trial_coverage_scores_all_checkpoint_and_problem_metrics_with_evidence(
    tmp_path: Path,
) -> None:
    files: dict[str, str] = {
        "app.py": _sample_branchy_file(),
        "helper.py": _sample_helper_file(),
        "tiny.py": "def tiny():\n    return 1\n",
        "empty.py": "",
        "scratch_check.py": "def scratch_fn(x):\n    return x if x else 0\n",
        "tests/test_app.py": "def test_ok():\n    assert True\n",
        "docs/example.py": "def doc_fn():\n    return 1\n",
        "asset.js": "const x = 1;\n",
        "notes.txt": "ignored text\n",
        "broken.py": "def broken(:\n",
    }
    fork = _fork_payload(
        [
            {"node_id": "t.py::test_a", "path": "app.py", "executed_lines": [1, 3, 4, 37, 38]},
            {
                "node_id": "t.py::test_a",
                "path": "helper.py",
                "executed_lines": [1, 3, 4, 5, 6, 7, 8, 9, 10],
            },
        ]
    )
    step = _build_step(
        tmp_path / "trial",
        "checkpoint_1",
        files,
        _StepOptions(coverage_enabled=True, parity=ParityVerdict(eligible=True), fork=fork),
    )
    ctx = AssessContext(problem="toy", steps=(step,))
    scorer = sustainability_scorer()
    result = validate_result(SUSTAINABILITY, ctx, scorer.assess(ctx))

    assert result.status is AssessStatus.OK
    assert scorer.awaiting_answers() is False
    expected_counts = {
        PROD_MAX_CC: 17.0,
        EXCESS_CC_SUM_15: 2.0,
        EXCESS_CC_SUM_10: 7.0,
        HOTSPOT_COUNT_15: 1.0,
        IMPORT_CYCLE_COUNT: 1.0,
        CYCLE_MASS: 1.0,
        TINY_FILES_BELOW_10_NCLOC: 2.0,
        HARD_SUPPRESSION_COUNT: 1.0,
        DIAGNOSTIC_SUPPRESSION_COUNT: 1.0,
        DYNAMIC_EXEC_CALLS: 2.0,
        FORWARDING_WRAPPER_COUNT: 1.0,
        SCRATCH_PY_FILES: 1.0,
    }
    for metric, value in expected_counts.items():
        assert _obs(result, metric, "checkpoint_1").value == value

    for metric in (DUP_PCT, COMPLEX_BURDEN, BURDEN_DENSITY, PROD_MAX_CRAP, MAX_CRAP):
        _assert_positive_ok(result, metric, "checkpoint_1")
    _assert_positive_ok(result, CRAP_LOAD, "checkpoint_1", floor=30.0)
    _assert_positive_ok(result, N_CRAP_OVER_THRESHOLD, "checkpoint_1", floor=0.5)
    uncovered = _obs(result, UNCOVERED_CC_MASS, "checkpoint_1")
    assert uncovered.status is AssessStatus.OK
    assert uncovered.numerator is not None

    # Single-checkpoint trajectory means equal checkpoint values.
    crap_load_val = _obs(result, CRAP_LOAD, "checkpoint_1").value
    assert _obs(result, f"problem_{CRAP_LOAD}", TRAJECTORY_SUBJECT).value == crap_load_val
    assert _obs(result, f"problem_{PROD_MAX_CC}", TRAJECTORY_SUBJECT).value == 17.0

    kinds = {(item.metric, item.kind) for item in result.evidence}
    assert {
        (CRAP_LOAD, "crap_hotspot"),
        (HOTSPOT_COUNT_15, "complexity_hotspot"),
        (DUP_PCT, "clone"),
        (IMPORT_CYCLE_COUNT, "import_cycle"),
        (TINY_FILES_BELOW_10_NCLOC, "tiny_file"),
        (HARD_SUPPRESSION_COUNT, "hard_suppression"),
        (DIAGNOSTIC_SUPPRESSION_COUNT, "diagnostic_suppression"),
        (DYNAMIC_EXEC_CALLS, "dynamic_exec"),
        (FORWARDING_WRAPPER_COUNT, "forwarding_wrapper"),
        (SCRATCH_PY_FILES, "scratch_file"),
    } <= kinds
    assert all(item.path != "empty.py" for item in result.evidence)
    excluded_paths = {item.path for item in result.exclusions}
    assert {"tests/test_app.py", "docs/example.py", "asset.js", "notes.txt", "broken.py"} <= (
        excluded_paths
    )


def _score_single(step: StepInputs) -> AssessResult:
    ctx = AssessContext(problem="toy", steps=(step,))
    return validate_result(SUSTAINABILITY, ctx, sustainability_scorer().assess(ctx))


def test_missing_ungraded_and_empty_coverage_leave_crap_strictly_unavailable(
    tmp_path: Path,
) -> None:
    files = {"app.py": _sample_branchy_file(), "helper.py": _sample_helper_file()}

    # Case 1: ungraded step (record is None) -> CRAP unavailable, static metrics ok.
    ungraded = _build_step(tmp_path / "t1", "checkpoint_1", files, _StepOptions(graded=False))
    res_ungraded = _score_single(ungraded)
    assert res_ungraded.status is AssessStatus.OK
    assert _obs(res_ungraded, PROD_MAX_CC, "checkpoint_1").value == 17.0
    for metric in CRAP_METRIC_IDS:
        obs = _obs(res_ungraded, metric, "checkpoint_1")
        assert (obs.status, obs.value) == (AssessStatus.UNAVAILABLE, None)
        prob = _obs(res_ungraded, f"problem_{metric}", TRAJECTORY_SUBJECT)
        assert (prob.status, prob.value) == (AssessStatus.UNAVAILABLE, None)

    # Case 2: valid parity but coverage recorded zero lines for snapshot files -> unavailable.
    empty_fork = _fork_payload(
        [{"node_id": "t.py::test_a", "path": "other.py", "executed_lines": [1]}]
    )
    empty_cov = _build_step(
        tmp_path / "t2",
        "checkpoint_1",
        files,
        _StepOptions(parity=ParityVerdict(eligible=True), fork=empty_fork),
    )
    res_empty = _score_single(empty_cov)
    for metric in CRAP_METRIC_IDS:
        obs = _obs(res_empty, metric, "checkpoint_1")
        assert (obs.status, obs.value) == (AssessStatus.UNAVAILABLE, None)
        assert "no executed lines" in (obs.reason or "")

    # Case 3: scratch-only covered file leaves prod CRAP metrics unavailable while max_crap is ok.
    scratch_fork = _fork_payload(
        [{"node_id": "t.py::test_a", "path": "scratch_run.py", "executed_lines": [2]}]
    )
    scratch_only = _build_step(
        tmp_path / "t3",
        "checkpoint_1",
        {"scratch_run.py": "def only_scratch(x):\n    return x + 1\n"},
        _StepOptions(parity=ParityVerdict(eligible=True), fork=scratch_fork),
    )
    res_scratch = _score_single(scratch_only)
    assert _obs(res_scratch, MAX_CRAP, "checkpoint_1").value == compute_crap(1, 1.0)
    for metric in (CRAP_LOAD, PROD_MAX_CRAP, N_CRAP_OVER_THRESHOLD, UNCOVERED_CC_MASS):
        assert _obs(res_scratch, metric, "checkpoint_1").status is AssessStatus.UNAVAILABLE

    # Case 4: covered module with zero functions leaves all CRAP metrics unavailable.
    no_fns_fork = _fork_payload(
        [{"node_id": "t.py::test_a", "path": "const.py", "executed_lines": [1]}]
    )
    no_fns = _build_step(
        tmp_path / "t4",
        "checkpoint_1",
        {"const.py": "\n".join(f"X{i} = {i}" for i in range(12)) + "\n"},
        _StepOptions(parity=ParityVerdict(eligible=True), fork=no_fns_fork),
    )
    res_no_fns = _score_single(no_fns)
    assert _obs(res_no_fns, COMPLEX_BURDEN, "checkpoint_1").status is (
        AssessStatus.INSUFFICIENT_EVIDENCE
    )
    assert _obs(res_no_fns, BURDEN_DENSITY, "checkpoint_1").value == 0.0
    assert _obs(res_no_fns, CYCLE_MASS, "checkpoint_1").status is (
        AssessStatus.INSUFFICIENT_EVIDENCE
    )
    for metric in CRAP_METRIC_IDS:
        assert _obs(res_no_fns, metric, "checkpoint_1").status is AssessStatus.UNAVAILABLE


def test_offline_coverage_provisional_supersede_and_replay_in_store(tmp_path: Path) -> None:
    files = {"app.py": _sample_branchy_file(), "helper.py": _sample_helper_file()}
    trial_dir = tmp_path / "trial"
    step = _build_step(trial_dir, "checkpoint_1", files, _StepOptions(coverage_enabled=False))
    ctx = AssessContext(problem="toy", steps=(step,))
    store = AssessmentStore(tmp_path / "store")
    reg = default_scorer_registry().get("sustainability@1")

    first = assess_fixed(store, reg, ctx, trial="trial")
    assert first.outcome is RescoreOutcome.ADDED
    stored_first = store.get(first.key)
    assert stored_first is not None
    assert stored_first.provisional is True
    for metric in CRAP_METRIC_IDS:
        obs = _obs(stored_first.result, metric, "checkpoint_1")
        assert obs.status is AssessStatus.UNAVAILABLE
        assert (obs.reason or "").startswith(OFFLINE_NOT_PRODUCED)

    fork = _fork_payload(
        [
            {"node_id": "t.py::test_a", "path": "app.py", "executed_lines": [1, 3, 4, 37, 38]},
            {"node_id": "t.py::test_a", "path": "helper.py", "executed_lines": [1, 3, 4, 5, 6]},
        ]
    )
    write_offline_coverage_entry(
        store.root,
        step,
        ParityVerdict(eligible=True),
        fork,
        record_dir=step_record_dir(trial_dir, step.step),
    )
    second = assess_fixed(store, reg, ctx, trial="trial")
    assert second.outcome is RescoreOutcome.SUPERSEDED
    stored_second = store.get(second.key)
    assert stored_second is not None
    assert stored_second.provisional is False
    assert _obs(stored_second.result, CRAP_LOAD, "checkpoint_1").status is AssessStatus.OK

    replayed = assess_fixed(store, reg, ctx, trial="trial", replay=True)
    assert replayed.outcome is RescoreOutcome.REPLAYED_IDENTICAL

    in_trial_step = _build_step(
        tmp_path / "in_trial",
        "checkpoint_1",
        files,
        _StepOptions(parity=ParityVerdict(eligible=True), fork=fork),
    )
    in_trial_result = _score_single(in_trial_step)
    assert _obs(in_trial_result, CRAP_LOAD, "checkpoint_1").value == (
        _obs(stored_second.result, CRAP_LOAD, "checkpoint_1").value
    )


def test_parity_failures_and_case_level_flip_reconciliation(tmp_path: Path) -> None:
    files = {"app.py": "def fn(x: int) -> int:\n    return x + 1\n"}

    reconcilable_fork = _fork_payload(
        [
            {"node_id": "t.py::stable", "path": "app.py", "executed_lines": [2]},
            {"node_id": "t.py::flaky", "path": "app.py", "executed_lines": [1]},
        ],
        baseline_outcomes=[("t.py::stable", "passed"), ("t.py::flaky", "passed")],
        produced_outcomes=[("t.py::stable", "passed"), ("t.py::flaky", "failed")],
    )
    step_ok = _build_step(
        tmp_path / "reconciled",
        "checkpoint_1",
        files,
        _StepOptions(
            parity=ParityVerdict(eligible=False, reasons=("outcome_mismatch", "ledger_mismatch")),
            fork=reconcilable_fork,
        ),
    )
    assert _obs(_score_single(step_ok), PROD_MAX_CRAP, "checkpoint_1").value == compute_crap(1, 1.0)

    four_base = [(f"t.py::c{i}", "passed") for i in range(4)]
    four_prod = [(f"t.py::c{i}", "failed") for i in range(4)]
    step_too_many = _build_step(
        tmp_path / "too_many",
        "checkpoint_1",
        files,
        _StepOptions(
            parity=ParityVerdict(eligible=False, reasons=("outcome_mismatch",)),
            fork=_fork_payload([], baseline_outcomes=four_base, produced_outcomes=four_prod),
        ),
    )
    assert (_obs(_score_single(step_too_many), CRAP_LOAD, "checkpoint_1").reason or "").startswith(
        PARITY_FAILED
    )

    step_env = _build_step(
        tmp_path / "env",
        "checkpoint_1",
        files,
        _StepOptions(
            parity=ParityVerdict(eligible=False, reasons=("environment_mismatch",)),
            fork=reconcilable_fork,
        ),
    )
    assert (
        _obs(_score_single(step_env), CRAP_LOAD, "checkpoint_1").status is AssessStatus.INELIGIBLE
    )

    cases = (
        ("no_parity", None, reconcilable_fork, PARITY_FAILED),
        ("no_fork", ParityVerdict(eligible=True), None, PARITY_UNAVAILABLE),
        (
            "failed_no_fork",
            ParityVerdict(eligible=False, reasons=("outcome_mismatch",)),
            None,
            PARITY_FAILED,
        ),
        (
            "bad_cov_row",
            ParityVerdict(eligible=True),
            _fork_payload([{"node_id": "t.py::a", "path": "app.py", "executed_lines": [True]}]),
            PARITY_UNAVAILABLE,
        ),
        (
            "bad_cov_type",
            ParityVerdict(eligible=True),
            _fork_payload(["not-a-dict"]),
            PARITY_UNAVAILABLE,
        ),
        (
            "bad_cov_fields",
            ParityVerdict(eligible=True),
            _fork_payload([{"node_id": 1, "path": "app.py", "executed_lines": [1]}]),
            PARITY_UNAVAILABLE,
        ),
    )
    for label, parity, fork, expected_prefix in cases:
        step_case = _build_step(
            tmp_path / label,
            "checkpoint_1",
            files,
            _StepOptions(parity=parity, fork=fork),
        )
        obs = _obs(_score_single(step_case), CRAP_LOAD, "checkpoint_1")
        assert obs.status is AssessStatus.INELIGIBLE
        assert (obs.reason or "").startswith(expected_prefix)


def test_parity_reconciliation_rejects_mismatched_metadata_and_inconsistent_ledgers(
    tmp_path: Path,
) -> None:
    files = {"app.py": "def fn(x: int) -> int:\n    return x + 1\n"}

    diff_inv = _fork_payload(
        [],
        baseline_outcomes=[("t.py::a", "passed")],
        produced_outcomes=[("t.py::a", "failed")],
    )
    diff_inv["produced"]["invocation"] = {"argv": ["other"], "cwd": "/app"}

    bad_ledger = _fork_payload(
        [],
        baseline_outcomes=[("t.py::a", "passed")],
        produced_outcomes=[("t.py::a", "failed")],
    )
    bad_ledger["produced"]["ledger"] = [{"node_id": "t.py::a"}]

    diff_nodes = _fork_payload(
        [],
        baseline_outcomes=[("t.py::a", "passed")],
        produced_outcomes=[("t.py::b", "failed")],
    )

    no_flip = _fork_payload(
        [],
        baseline_outcomes=[("t.py::a", "passed")],
        produced_outcomes=[("t.py::a", "passed")],
    )

    for label, fork in (
        ("diff_inv", diff_inv),
        ("bad_ledger", bad_ledger),
        ("diff_nodes", diff_nodes),
        ("no_flip", no_flip),
    ):
        step = _build_step(
            tmp_path / label,
            "checkpoint_1",
            files,
            _StepOptions(
                parity=ParityVerdict(eligible=False, reasons=("outcome_mismatch",)), fork=fork
            ),
        )
        assert (
            _obs(_score_single(step), CRAP_LOAD, "checkpoint_1").status is AssessStatus.INELIGIBLE
        )


def test_corrupt_fork_json_and_unusual_snapshot_depths_stay_ineligible(tmp_path: Path) -> None:
    files = {"app.py": "def fn(x: int) -> int:\n    return x + 1\n"}
    step = _build_step(
        tmp_path / "corrupt",
        "checkpoint_1",
        files,
        _StepOptions(parity=ParityVerdict(eligible=True)),
    )
    rec_dir = step_record_dir(tmp_path / "corrupt", "checkpoint_1")
    (rec_dir / FORK_EVIDENCE_FILE).write_text("{not-json")
    assert _obs(_score_single(step), CRAP_LOAD, "checkpoint_1").status is AssessStatus.INELIGIBLE

    # verifier_record_dir boundary guards (no snapshot, path shallower than stored_path depth).
    assert verifier_record_dir(replace(step, snapshot=None)) is None
    assert verifier_record_dir(replace(step, snapshot=Path("/shallow"))) is None

    for label, payload in (
        ("non_dict_fork", "[]"),
        ("non_dict_run", json.dumps({"baseline": "bad", "produced": {}})),
        ("missing_keys", json.dumps({"baseline": {}, "produced": {}})),
        (
            "bad_outcomes",
            json.dumps(
                {
                    "baseline": {
                        "environment": {},
                        "corpus": {},
                        "invocation": {},
                        "outcomes": "bad",
                        "ledger": [],
                        "coverage": [],
                    },
                    "produced": {},
                }
            ),
        ),
        (
            "bad_coverage_list",
            json.dumps(
                {
                    "baseline": {
                        "environment": {},
                        "corpus": {},
                        "invocation": {},
                        "outcomes": [],
                        "ledger": [],
                        "coverage": "bad",
                    },
                    "produced": {},
                }
            ),
        ),
    ):
        s_case = _build_step(
            tmp_path / label,
            "checkpoint_1",
            files,
            _StepOptions(parity=ParityVerdict(eligible=True)),
        )
        (step_record_dir(tmp_path / label, "checkpoint_1") / FORK_EVIDENCE_FILE).write_text(payload)
        assert _obs(_score_single(s_case), CRAP_LOAD, "checkpoint_1").status is (
            AssessStatus.INELIGIBLE
        )


def _unreached_step(step_name: str = "checkpoint_2") -> StepInputs:
    return StepInputs(
        step=step_name,
        reached=False,
        checkpoint=step_name,
        snapshot=None,
        snapshot_digest=None,
        record=None,
        record_digest=None,
        trace_dir=None,
        trace_digest=None,
        agent_result=None,
    )


def test_multi_checkpoint_trajectory_unreached_invalid_and_unsupported_steps(
    tmp_path: Path,
) -> None:
    step1 = _build_step(
        tmp_path / "multi",
        "checkpoint_1",
        {"app.py": "def f(x: int) -> int:\n    return x + 1\n"},
        _StepOptions(graded=False),
    )
    step2 = _unreached_step("checkpoint_2")
    ctx_partial = AssessContext(problem="toy", steps=(step1, step2))
    res_partial = validate_result(
        SUSTAINABILITY, ctx_partial, sustainability_scorer().assess(ctx_partial)
    )
    assert _obs(res_partial, PROD_MAX_CC, "checkpoint_1").value == 1.0
    assert _obs(res_partial, PROD_MAX_CC, "checkpoint_2").status is AssessStatus.NOT_APPLICABLE
    assert _obs(res_partial, f"problem_{PROD_MAX_CC}", TRAJECTORY_SUBJECT).status is (
        AssessStatus.UNAVAILABLE
    )
    assert _obs(res_partial, DUP_PCT, "checkpoint_1").status is AssessStatus.INSUFFICIENT_EVIDENCE

    no_snap = replace(step2, reached=True)
    ctx_nosnap = AssessContext(problem="toy", steps=(step1, no_snap))
    res_nosnap = validate_result(
        SUSTAINABILITY, ctx_nosnap, sustainability_scorer().assess(ctx_nosnap)
    )
    assert _obs(res_nosnap, PROD_MAX_CC, "checkpoint_2").status is AssessStatus.UNAVAILABLE

    bad_step = _build_step(
        tmp_path / "invalid", "checkpoint_1", {"bad.py": b"\xff\xfe"}, _StepOptions(graded=False)
    )
    res_bad = _score_single(bad_step)
    assert res_bad.status is AssessStatus.INELIGIBLE
    assert (_obs(res_bad, PROD_MAX_CC, "checkpoint_1").reason or "").startswith(
        "score_evidence_invalid"
    )

    js_step = _build_step(
        tmp_path / "js",
        "checkpoint_1",
        {"web/app.js": "const x = 1;\n"},
        _StepOptions(graded=False),
    )
    res_js = _score_single(js_step)
    assert res_js.status is AssessStatus.INELIGIBLE
    assert (res_js.reason or "").startswith("production_language_unsupported")

    assert _score_single(step2).status is AssessStatus.UNAVAILABLE

    s_a = _build_step(
        tmp_path / "ok2",
        "checkpoint_1",
        {"app.py": "def a(x):\n    return x\n"},
        _StepOptions(graded=False),
    )
    s_b = _build_step(
        tmp_path / "ok2",
        "checkpoint_2",
        {"app.py": "def a(x):\n    if x:\n        if x > 1:\n            return x\n    return 0\n"},
        _StepOptions(graded=False),
    )
    ctx_two = AssessContext(problem="toy", steps=(s_a, s_b), inventory_policy=InventoryPolicy())
    res_two = validate_result(SUSTAINABILITY, ctx_two, sustainability_scorer().assess(ctx_two))
    assert _obs(res_two, f"problem_{PROD_MAX_CC}", TRAJECTORY_SUBJECT).value == 2.0
