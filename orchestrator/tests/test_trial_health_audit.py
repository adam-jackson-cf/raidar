"""Health decisions over in-memory evidence; real directory seams live in records-manifest tests."""

from __future__ import annotations

import json
from collections.abc import Callable
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from typing import Any, cast

import pytest

from raidar.contract.activity import (
    ALL_LIMITS,
    HOST_LIMITS,
    PHASE_LIMITS,
    observe_host_activity,
)
from raidar.contract.trial import (
    CheckpointState,
    ExecutionValidity,
    ProgressionRule,
    StepResult,
    TrialRecord,
    ValidityCheck,
)
from raidar.engine.health import audit as checks, signals
from raidar.engine.health.audit import audit_trial, check_h_provider
from raidar.engine.health.base import Audit, step_provider_failure
from raidar.engine.health.fault_candidates import (
    FAULT_CANDIDATES,
    append_fault_candidates,
    candidates,
)
from raidar.engine.health.model import (
    NOT_APPLICABLE,
    PASS,
    UNMEASURED,
    VIOLATION,
    HealthCheck,
    HealthReport,
    load_health,
)
from raidar.engine.trial.collect import (
    TrialEvidence,
    ValidityTerms,
    classify_evidence,
    health_validity,
    validity_from_evidence,
)
from raidar.engine.trial.finish import HEALTH_ERROR_FILE, audit_and_write
from raidar.subject.agent.config import Harness
from raidar.subject.agent.protocol import classify_provider_error, split_stream_lines
from raidar.subject.primitive.site import PackageSite, invoke
from raidar_contract.package.manifest import Call
from tests.execution_support import (
    CLASSIFIED_STEPS,
    StepOutcome,
    _record,
    classification_context,
    trial_evidence,
)
from tests.health_support import LIMITS, STEP, TRIAL_ID, _context, healthy_trial
from tests.native_support import native_agent

LATE = "2026-09-30T14:00:00+00:00"
KILL = {"killed": ["42 1000 S node codex", "43 1000 S sleep 9999"], "residual": [], "error": None}


def _phase(decision: str, **extra: Any) -> dict[str, Any]:
    base = {"step": STEP, "decision": decision, "sample_count": 5, "unmeasured_samples": 0}
    return {**base, "reason": "no output, agent CPU or network for 60s", **extra}


@pytest.fixture
def evidence() -> Audit:
    """An in-memory audit: checks consume real record/ledger models and parsed result data."""
    ledger = _record(STEP, StepOutcome(STEP), Path("/trial"))
    ctx = _context((STEP,))
    step = StepResult(
        trial_id=TRIAL_ID,
        arm="baseline",
        attempt=0,
        problem=ctx.trial.problem,
        index=0,
        step=STEP,
        checkpoint=STEP,
        checkpoint_state=CheckpointState.SOLVED,
        strict_pass_rate=ledger.grade.pass_rate(),
        rewards=ledger.rewards,
    )
    record = TrialRecord(
        experiment="exp",
        job_id="j",
        trial=ctx.trial,
        trial_dir=f"trials/{TRIAL_ID}",
        progression=ctx.rule,
        step_results=(step,),
        reached=(True,),
        reached_source="derived",
        validity=ExecutionValidity(checks=(ValidityCheck(name="trial_completed", passed=True),)),
    )
    span = {"started_at": "2026-09-30T12:00:00+00:00", "finished_at": "2026-09-30T12:00:01+00:00"}
    result = {
        "agent_setup": dict(span),
        "step_results": [
            {"step_name": STEP, "agent_execution": dict(span), "verifier": dict(span)}
        ],
    }
    return Audit(
        Path("/job"),
        Path(f"/job/trials/{TRIAL_ID}"),
        record,
        {
            "runner": {"commit": "abc", "dirty": False},
            "effective_limits": deepcopy(LIMITS),
            "concurrency": 1,
            "execution_target": {"name": "local", "docker": {"ncpu": 4}},
        },
        result=result,
        ledgers={STEP: ledger},
    )


def test_v1_a_timed_out_evaluator_is_never_a_pass(evidence: Audit) -> None:
    ledger = _record(STEP, StepOutcome(STEP, infra="sandbox_timeout"), Path("/trial"))
    evidence.ledgers = {**evidence.ledgers, STEP: ledger}
    evidence.attempted = (
        evidence.attempted[0].model_copy(
            update={
                "checkpoint_state": CheckpointState.INFRA_ERROR,
                "rewards": None,
            }
        ),
    )
    assert checks.check_v1(evidence).status == "pass"
    evidence.attempted = (
        evidence.attempted[0].model_copy(
            update={
                "checkpoint_state": CheckpointState.SOLVED,
            }
        ),
    )
    found = checks.check_v1(evidence)
    assert found.status == "violation"
    assert found.evidence["steps"] == [STEP]


def test_v_checks_without_a_verifier_record_are_unmeasured(evidence: Audit) -> None:
    evidence.ledgers = {**evidence.ledgers, STEP: None}
    assert {
        check(evidence).status for check in (checks.check_v1, checks.check_v2, checks.check_v3)
    } == {"unmeasured"}


def test_v2_case_counts_must_agree_between_ledger_and_record(evidence: Audit) -> None:
    assert checks.check_v2(evidence).status == "pass"
    evidence.attempted = (evidence.attempted[0].model_copy(update={"strict_pass_rate": 0.1}),)
    found = checks.check_v2(evidence)
    assert found.status == "violation"
    assert "strict_pass_rate" in found.evidence["mismatches"][STEP]


def test_h3_effective_limits_must_be_recorded(evidence: Audit) -> None:
    job = cast(dict[str, Any], evidence.job)
    del job["effective_limits"]["verifier_s"]
    assert checks.check_h3(evidence).status == "violation"
    del job["effective_limits"]
    assert checks.check_h3(evidence).status == "unmeasured"
    assert {
        check(evidence).status for check in (checks.check_h4, checks.check_h5, checks.check_h6)
    } == {"unmeasured"}


@pytest.mark.parametrize(
    ("check", "phase"),
    [
        (checks.check_h4, "agent_execution"),
        (checks.check_h5, "agent_setup"),
        (checks.check_h6, "verifier"),
    ],
)
def test_phase_wall_times_stay_within_the_effective_limits(
    evidence: Audit,
    check: Callable[[Audit], HealthCheck],
    phase: str,
) -> None:
    assert check(evidence).status == "pass"
    result = cast(dict[str, Any], evidence.result)
    span = result[phase] if phase == "agent_setup" else evidence.items[STEP][phase]
    span["finished_at"] = LATE
    assert check(evidence).status == "violation"


def test_h4_an_unrecorded_limit_is_unmeasured_not_a_pass(evidence: Audit) -> None:
    cast(dict[str, Any], evidence.job)["effective_limits"]["agent_s"]["baseline"] = None
    assert checks.check_h4(evidence).status == "unmeasured"


def test_h_target_requires_reachability_evidence(evidence: Audit) -> None:
    lost = ValidityCheck(name="target_reachable", passed=False, detail="daemon down")
    evidence.record = evidence.record.model_copy(
        update={"validity": ExecutionValidity(checks=(lost,))}
    )
    assert checks.check_h_target(evidence).status == "violation"
    evidence.record = evidence.record.model_copy(update={"validity": ExecutionValidity(checks=())})
    cast(dict[str, Any], evidence.job).pop("execution_target")
    assert checks.check_h_target(evidence).status == "unmeasured"


def test_l1_and_l2_record_liveness_per_agent_phase(
    evidence: Audit, monkeypatch: pytest.MonkeyPatch
) -> None:
    payload: dict[str, Any] | None = {"phases": [_phase("active")]}
    monkeypatch.setattr(signals, "_load_json", lambda path: payload)
    assert (signals.check_l1(evidence).status, signals.check_l2(evidence).status) == (
        "pass",
        "pass",
    )
    payload = None
    assert (signals.check_l1(evidence).status, signals.check_l2(evidence).status) == (
        "unmeasured",
        "unmeasured",
    )
    payload = {"phases": []}
    assert (signals.check_l1(evidence).status, signals.check_l2(evidence).status) == (
        "unmeasured",
        "unmeasured",
    )


def test_l2_idle_findings_distinguish_observation_kills_and_blindness(
    evidence: Audit,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    phases = [_phase("idle_observed", first_idle_at_s=61.0)]
    monkeypatch.setattr(signals, "_load_json", lambda path: {"phases": phases})
    observed = signals.check_l2(evidence)
    assert observed.status == "pass"
    assert [f["decision"] for f in observed.evidence["findings"]] == ["idle_observed"]
    phases[:] = [_phase("idle_killed", first_idle_at_s=61.0, idle_for_s=600.0, kill=KILL)]
    killed = signals.check_l2(evidence)
    assert killed.status == "pass"
    (finding,) = killed.evidence["findings"]
    assert (finding["decision"], finding["idle_for_s"], finding["killed_pids"]) == (
        "idle_killed",
        600.0,
        ["42", "43"],
    )
    phases[:] = [_phase("kill_failed", kill=KILL)]
    assert signals.check_l2(evidence).status == "violation"
    phases[:] = [_phase("active", sample_count=3, unmeasured_samples=3)]
    assert signals.check_l2(evidence).status == "unmeasured"


def test_comparison_warnings_do_not_invalidate_and_missing_provenance_is_unmeasured(
    evidence: Audit,
) -> None:
    assert signals.check_p3(evidence).status == "pass"
    job = cast(dict[str, Any], evidence.job)
    job["runner"]["dirty"] = True
    job["admission"] = {"overridden": True}
    found = signals.check_p3(evidence)
    assert found.status == "pass"
    assert len(found.evidence["warnings"]) == 2
    del job["runner"]
    assert signals.check_p3(evidence).status == "unmeasured"


def test_tool_integrity_requires_a_measured_baseline_and_complete_unchanged_samples() -> None:
    point = {"present": True, "entries": 3, "measured": True, "step": STEP}
    baseline = {**point, "point": "baseline", "sha256": "a" * 64}
    later = {**point, "point": "after_agent", "sha256": "b" * 64}
    status_, _, detail = signals.tool_status([baseline, later])
    assert status_ == "violation"
    assert detail["steps"] == [STEP]
    blind = {"point": "after_agent", "step": STEP, "measured": False, "unmeasured": "boom"}
    assert signals.tool_status([baseline, blind])[0] == "unmeasured"
    assert signals.tool_status([blind])[0] == "unmeasured"
    absent = {"present": False, "sha256": None, "entries": 0, "measured": True, "step": STEP}
    points = [{**absent, "point": "baseline"}, {**absent, "point": "after_agent"}]
    assert signals.tool_status(points)[0] == "pass"
    points[1] = {**points[1], "present": True, "sha256": "c" * 64}
    assert signals.tool_status(points)[0] == "violation"


def _report(*checks_: tuple[str, str]) -> HealthReport:
    items = [
        HealthCheck(id=i, family=cast(Any, i[0]), status=cast(Any, s), detail=f"{i} {s}")
        for i, s in checks_
    ]
    return HealthReport(trial_id=TRIAL_ID, checks=tuple(items))


def test_violations_map_to_validity_checks_and_nothing_else_invalidates() -> None:
    clean = health_validity(
        _report(
            ("L2", "pass"),
            ("P3", "pass"),
            ("T1", "unmeasured"),
            ("J2", "unmeasured"),
            ("D1", "violation"),
            ("H-target", "violation"),
        )
    )
    assert all(c.passed for c in clean)
    failed = {
        c.name: c
        for c in health_validity(
            _report(
                ("V2", "violation"),
                ("H4", "violation"),
                ("H-provider", "violation"),
                ("T3", "violation"),
                ("L2", "violation"),
                ("P8", "violation"),
                ("J2", "violation"),
                ("W2", "violation"),
            )
        )
    }
    assert not any(c.passed for c in failed.values())
    assert "V2: V2 violation" in failed["health_verdicts"].detail
    assert "H4" in failed["health_budgets"].detail
    assert "H-provider" in failed["health_provider"].detail
    assert "T3" in failed["health_tamper"].detail
    assert "J2" in failed["health_judge"].detail
    assert "W2" in failed["health_evidence"].detail


@pytest.mark.parametrize("decision", ["idle_observed", "idle_killed"])
def test_fault_candidates_retain_idle_findings_once(
    tmp_path: Path,
    evidence: Audit,
    monkeypatch: pytest.MonkeyPatch,
    decision: str,
) -> None:
    phases = [_phase(decision, first_idle_at_s=61.0, idle_for_s=600.0, kill=KILL)]
    monkeypatch.setattr(signals, "_load_json", lambda path: {"phases": phases})
    report = HealthReport(
        trial_id=TRIAL_ID, checks=(signals.check_l2(evidence), *_report(("H5", "violation")).checks)
    )
    written = append_fault_candidates(tmp_path, report)
    lines = [json.loads(x) for x in (tmp_path / FAULT_CANDIDATES).read_text().splitlines()]
    assert lines == written
    by_id = {line["check_id"]: line for line in lines}
    assert set(by_id) == {"H5", "L2"}
    assert by_id["L2"]["status"] == decision
    assert by_id["L2"]["step"] == STEP
    assert by_id["H5"]["status"] == "violation"
    assert {line["state"] for line in lines} == {"provisional"}
    assert all(line["trial"] == TRIAL_ID for line in lines)
    if decision == "idle_killed":
        assert "killed pids ['42', '43']" in by_id["L2"]["detail"]
    assert append_fault_candidates(tmp_path, report) == []
    assert len((tmp_path / FAULT_CANDIDATES).read_text().splitlines()) == 2


@pytest.mark.parametrize("check_id", ["W3", "J2"])
def test_non_liveness_findings_are_retained_as_faults(tmp_path: Path, check_id: str) -> None:
    check = HealthCheck(
        id=check_id,
        family=cast(Any, check_id[0]),
        status="violation",
        detail="the recorded inputs disagree",
        evidence={"findings": ["input mismatch"]},
    )
    (fault,) = append_fault_candidates(tmp_path, HealthReport(trial_id=TRIAL_ID, checks=(check,)))
    assert fault["check_id"] == check_id
    assert fault["status"] == "violation"
    assert fault["evidence"] == {"findings": ["input mismatch"]}


@pytest.mark.parametrize("broken", [False, True], ids=["violations", "audit-error"])
def test_finalization_preserves_health_failures_and_diagnostic_evidence(
    tmp_path: Path,
    evidence: Audit,
    monkeypatch: pytest.MonkeyPatch,
    broken: bool,
) -> None:
    def calculate(*args: Any) -> HealthReport:
        if broken:
            raise RuntimeError("audit bug")
        return _report(("H5", "violation"), ("V2", "pass"))

    monkeypatch.setattr("raidar.engine.trial.finish.audit_trial", calculate)
    found = {c.name: c for c in audit_and_write(tmp_path, tmp_path, evidence.record)}
    if broken:
        assert found["health_audit"].passed is False
        assert "audit bug" in (tmp_path / HEALTH_ERROR_FILE).read_text()
    else:
        assert found["health_budgets"].passed is False
        assert found["health_verdicts"].passed is True
        stored = load_health(tmp_path)
        assert stored is not None
        assert [c.id for c in stored.violations] == ["H5"]
        assert (tmp_path / FAULT_CANDIDATES).is_file()


def _write_text(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _write_json_file(path: Path, payload: Any) -> None:
    _write_text(path, json.dumps(payload))


def test_split_stream_lines_and_classify_provider_error() -> None:
    events, non_json = split_stream_lines(
        '\n{"type": "ok"}\n{not json}\n[1, 2]\nHTTP 401 Unauthorized\n'
    )
    assert events == [{"type": "ok"}]
    assert non_json == ["{not json}", "[1, 2]", "HTTP 401 Unauthorized"]

    assert classify_provider_error("") is None
    assert classify_provider_error("maximum context length exceeded") is None
    assert classify_provider_error("prompt is too long: 210000 tokens") is None
    assert classify_provider_error("401 invalid_api_key")["kind"] == "auth"  # type: ignore[index]
    assert classify_provider_error("insufficient_quota")["kind"] == "quota"  # type: ignore[index]
    assert classify_provider_error("HTTP 429 Too Many Requests")["kind"] == "rate_limit"  # type: ignore[index]
    assert classify_provider_error("502 Bad Gateway")["kind"] == "server_error"  # type: ignore[index]
    assert classify_provider_error("ECONNREFUSED 127.0.0.1")["kind"] == "network"  # type: ignore[index]
    assert classify_provider_error("mystery crash") is None
    assert classify_provider_error("mystery crash", default_kind="provider_error") == {
        "kind": "provider_error",
        "detail": "mystery crash",
    }


def test_codex_provider_failure_cases_and_recovered_reconnect_guard(tmp_path: Path) -> None:
    agent = native_agent(Harness.CODEX_CLI, tmp_path)
    assert agent.provider_failure(tmp_path / "missing") is None

    recovered = tmp_path / "recovered"
    _write_text(
        recovered / "codex.txt",
        "\n".join(
            [
                json.dumps({"type": "error", "message": "Reconnecting... 1/5 (stream closed)"}),
                json.dumps(
                    {
                        "type": "item.completed",
                        "item": {"type": "agent_message", "text": "Implemented the fix."},
                    }
                ),
                json.dumps({"type": "turn.completed"}),
            ]
        ),
    )
    assert agent.provider_failure(recovered) is None

    failed = tmp_path / "failed"
    _write_text(
        failed / "codex.txt",
        json.dumps(
            {"type": "turn.failed", "error": {"message": "401 Unauthorized: invalid_api_key"}}
        ),
    )
    assert agent.provider_failure(failed)["kind"] == "auth"

    unrecovered = tmp_path / "unrecovered"
    _write_text(
        unrecovered / "codex.txt",
        json.dumps({"type": "error", "error": "insufficient_quota: billing balance empty"}),
    )
    assert agent.provider_failure(unrecovered)["kind"] == "quota"

    stderr_only = tmp_path / "stderr_only"
    _write_text(stderr_only / "codex.txt", "Error: HTTP 429 rate_limit exceeded\n")
    assert agent.provider_failure(stderr_only)["kind"] == "rate_limit"

    context_limit = tmp_path / "context_limit"
    _write_text(
        context_limit / "codex.txt",
        json.dumps({"type": "turn.failed", "message": "maximum context length exceeded"}),
    )
    assert agent.provider_failure(context_limit) is None

    clean = tmp_path / "clean"
    _write_text(
        clean / "codex.txt",
        "\n".join(
            [
                json.dumps({"type": "session.started"}),
                json.dumps(
                    {
                        "type": "item.completed",
                        "item": {"type": "agent_message", "text": "All done"},
                    }
                ),
            ]
        ),
    )
    assert agent.provider_failure(clean) is None

    bare = tmp_path / "bare"
    _write_text(bare / "codex.txt", json.dumps({"type": "turn.failed"}))
    assert agent.provider_failure(bare) == {"kind": "provider_error", "detail": "turn.failed"}


def test_claude_provider_failure_cases_and_agent_outcome_exclusions(tmp_path: Path) -> None:
    agent = native_agent(Harness.CLAUDE_CODE, tmp_path)
    assert agent.provider_failure(tmp_path / "missing") is None

    ok = tmp_path / "ok"
    _write_text(
        ok / "claude-code.txt",
        json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": "Done"}),
    )
    assert agent.provider_failure(ok) is None

    for subtype in ("error_max_turns", "error_max_budget_usd"):
        d = tmp_path / subtype
        _write_text(
            d / "claude-code.txt",
            json.dumps({"type": "result", "subtype": subtype, "is_error": True}),
        )
        assert agent.provider_failure(d) is None

    ctx = tmp_path / "ctx"
    _write_text(
        ctx / "claude-code.txt",
        json.dumps(
            {
                "type": "result",
                "subtype": "error_during_execution",
                "is_error": True,
                "result": "API Error: prompt is too long",
            }
        ),
    )
    assert agent.provider_failure(ctx) is None

    auth = tmp_path / "auth"
    _write_text(
        auth / "claude-code.txt",
        json.dumps(
            {
                "type": "result",
                "subtype": "error_during_execution",
                "is_error": True,
                "result": "Invalid API key · 401 Unauthorized",
            }
        ),
    )
    assert agent.provider_failure(auth)["kind"] == "auth"

    errs = tmp_path / "errs"
    _write_text(
        errs / "claude-code.txt",
        json.dumps(
            {
                "type": "result",
                "subtype": "error_during_execution",
                "is_error": True,
                "errors": ["503 Service Unavailable"],
            }
        ),
    )
    assert agent.provider_failure(errs)["kind"] == "server_error"

    bare_res = tmp_path / "bare_res"
    _write_text(
        bare_res / "claude-code.txt",
        json.dumps(
            {
                "type": "result",
                "subtype": "error_during_execution",
                "is_error": True,
                "errors": [],
            }
        ),
    )
    assert agent.provider_failure(bare_res) == {
        "kind": "provider_error",
        "detail": "error_during_execution",
    }

    asst_clean = tmp_path / "asst_clean"
    _write_text(
        asst_clean / "claude-code.txt",
        "\n".join([json.dumps({"type": "system"}), json.dumps({"type": "assistant"})]),
    )
    assert agent.provider_failure(asst_clean) is None

    asst_billing = tmp_path / "asst_billing"
    _write_text(
        asst_billing / "claude-code.txt",
        json.dumps({"type": "assistant", "error": "billing_error"}),
    )
    assert agent.provider_failure(asst_billing) == {"kind": "quota", "detail": "billing_error"}

    asst_max = tmp_path / "asst_max"
    _write_text(
        asst_max / "claude-code.txt",
        json.dumps({"type": "assistant", "error": "max_output_tokens"}),
    )
    assert agent.provider_failure(asst_max) is None

    asst_other = tmp_path / "asst_other"
    _write_text(
        asst_other / "claude-code.txt",
        json.dumps({"type": "assistant", "error": "502 bad gateway"}),
    )
    assert agent.provider_failure(asst_other)["kind"] == "server_error"

    stderr_only = tmp_path / "stderr"
    _write_text(stderr_only / "claude-code.txt", "Error: fetch failed ECONNRESET\n")
    assert agent.provider_failure(stderr_only)["kind"] == "network"


def test_collect_and_health_classify_provider_failure_as_infra_error(tmp_path: Path) -> None:
    assert step_provider_failure(tmp_path, "00") is None
    wf_path = tmp_path / "steps" / "00" / "agent" / "workflow" / "workflow.json"
    _write_text(wf_path, "{bad json")
    assert step_provider_failure(tmp_path, "00") is None
    _write_text(wf_path, json.dumps({"turns": "not-a-list"}))
    assert step_provider_failure(tmp_path, "00") is None
    _write_text(wf_path, json.dumps({"turns": [{"turn": 1, "provider_failure": None}]}))
    assert step_provider_failure(tmp_path, "00") is None

    pf = {"kind": "auth", "detail": "401 Unauthorized: invalid_api_key"}
    _write_text(
        wf_path, json.dumps({"turns": [{"log_dir": "workflow/build-1", "provider_failure": pf}]})
    )
    found = step_provider_failure(tmp_path, "00")
    assert found == {
        "kind": "auth",
        "detail": "401 Unauthorized: invalid_api_key",
        "turn": "workflow/build-1",
    }

    gathered = trial_evidence([StepOutcome(name=CLASSIFIED_STEPS[0], passed=False)])
    with_pf = TrialEvidence(
        gathered.result,
        {
            **gathered.steps,
            CLASSIFIED_STEPS[0]: replace(
                gathered.steps[CLASSIFIED_STEPS[0]], provider_failure=found
            ),
        },
        gathered.seed_parent,
    )
    rule = ProgressionRule(mode="continue", reward_key="strict_pass_rate")
    step_results = classify_evidence(classification_context(CLASSIFIED_STEPS[:1], rule), with_pf)
    assert step_results[0].checkpoint_state is CheckpointState.INFRA_ERROR
    assert "provider_failure:auth" in step_results[0].infra_reasons

    validity = validity_from_evidence(
        with_pf.result, (), step_results, ValidityTerms("0.156.1", rule)
    )
    assert not validity.passed
    agent_infra = next(c for c in validity.checks if c.name == "agent_infra")
    assert not agent_infra.passed
    assert "provider_failure:auth" in agent_infra.detail


def test_health_h_provider_reports_violation_and_fault_candidate(tmp_path: Path) -> None:
    trial = healthy_trial(tmp_path)
    step = trial.record.step_results[0].step
    wf_path = trial.trial_dir / "steps" / step / "agent" / "workflow" / "workflow.json"
    pf = {"kind": "auth", "detail": "401 Unauthorized: invalid_api_key"}
    _write_text(
        wf_path, json.dumps({"turns": [{"log_dir": "workflow/build-1", "provider_failure": pf}]})
    )
    audit = Audit(
        trial.job_dir, trial.trial_dir, trial.record, trial.job(), result=None, ledgers={}
    )
    check = check_h_provider(audit)
    assert check.id == "H-provider"
    assert check.status == VIOLATION
    assert check.evidence["steps"] == [step]
    faults = candidates(HealthReport(trial_id=trial.record.trial.trial_id, checks=(check,)))
    assert len(faults) == 1
    assert faults[0]["check_id"] == "H-provider"
    assert faults[0]["step"] == step

    _write_text(
        wf_path, json.dumps({"turns": [{"log_dir": "workflow/build-1", "provider_failure": None}]})
    )
    assert check_h_provider(audit).status == PASS
    empty_record = trial.record.model_copy(update={"step_results": ()})
    empty_audit = Audit(
        trial.job_dir, trial.trial_dir, empty_record, trial.job(), result=None, ledgers={}
    )
    assert check_h_provider(empty_audit).status == UNMEASURED


def test_not_applicable_property_and_h_provider_override(tmp_path: Path) -> None:
    trial = healthy_trial(tmp_path)
    record = trial.record.model_copy(update={"agent_override": "nop"})
    audit = Audit(trial.job_dir, trial.trial_dir, record, trial.job(), result=None, ledgers={})
    check = check_h_provider(audit)
    assert check.status == NOT_APPLICABLE
    report = HealthReport(trial_id="t0", checks=(check,))
    assert report.not_applicable == (check,)


def test_unified_limit_ids_on_h4_h5_h6_and_l2(tmp_path: Path) -> None:
    assert HOST_LIMITS <= ALL_LIMITS
    assert set(PHASE_LIMITS.values()) <= ALL_LIMITS
    trial = healthy_trial(tmp_path)
    report = audit_trial(trial.job_dir, trial.trial_dir, trial.record, trial.job())
    by_id = {c.id: c for c in report.checks}
    assert by_id["H4"].evidence["limit_id"] == "limit.agent"
    assert by_id["H5"].evidence["limit_id"] == "limit.agent_setup"
    assert by_id["H6"].evidence["limit_id"] == "limit.verifier"
    assert by_id["L2"].evidence["limit_id"] == "limit.idle"


async def test_site_invoke_records_idle_tool_host_window(tmp_path: Path) -> None:
    class _FakeEnv:
        pass

    class _FakeInstalled:
        path = "/usr/bin"

    class _FakeResult:
        integrity_error = None
        bounds_violation = None
        record = {"exit_code": 0}

    class _FakeRunner:
        async def run(self, *args: Any, **kwargs: Any) -> _FakeResult:
            return _FakeResult()

    class _FakeManifest:
        on_stop = None
        gate = ()

    class _FakePackage:
        name = "demo"
        manifest = _FakeManifest()

    env = _FakeEnv()
    ticks = iter([10.0, 12.5])
    activity = observe_host_activity(env, lambda: next(ticks))
    site = PackageSite(
        environment=env,  # type: ignore[arg-type]
        runner=_FakeRunner(),  # type: ignore[arg-type]
        logs_dir=tmp_path,
        package=_FakePackage(),  # type: ignore[arg-type]
        reference="raidar/demo",
        installed=_FakeInstalled(),  # type: ignore[arg-type]
        task="solve",
    )
    await invoke(site, "setup/1", Call(run=("demo",), timeout_s=45), {}, label="setup")
    assert len(activity.windows) == 1
    assert activity.windows[0]["limit"] == "idle.tool"
    assert activity.windows[0]["limit_s"] == 45
    assert activity.windows[0]["seconds"] == 2.5


def test_sole_validity_producer_emits_e1_to_e9_and_reads_target_reap_file(tmp_path: Path) -> None:
    trial = healthy_trial(tmp_path)
    _write_json_file(
        trial.trial_dir / "config.json",
        {"agent": {"kwargs": {"inner_agent": {"kwargs": {"version": "0.156.1"}}}}},
    )
    report = audit_trial(trial.job_dir, trial.trial_dir, trial.record, trial.job())
    by_id = {c.id: c for c in report.checks}
    assert {f"E{n}" for n in range(1, 10)} <= set(by_id)
    assert by_id["E9"].status == PASS

    projected = health_validity(report)
    names = [c.name for c in projected]
    assert "lab_checks" in names
    assert "trial_completed" in names
    assert "agent_version" in names
    assert "health_provider" in names

    _write_json_file(
        trial.trial_dir / "raidar-target-reap.json",
        {"trial": trial.record.trial.trial_id, "docker_context": "mbp", "detail": "mbp went down"},
    )
    reaped_report = audit_trial(trial.job_dir, trial.trial_dir, trial.record, trial.job())
    h_target = next(c for c in reaped_report.checks if c.id == "H-target")
    assert h_target.status == VIOLATION
    assert "mbp went down" in h_target.detail

    (trial.trial_dir / "raidar-target-reap.json").write_text("{bad")
    assert (
        next(
            c
            for c in audit_trial(trial.job_dir, trial.trial_dir, trial.record, trial.job()).checks
            if c.id == "H-target"
        ).status
        == PASS
    )
    _write_json_file(trial.trial_dir / "raidar-target-reap.json", ["not-a-dict"])
    assert (
        next(
            c
            for c in audit_trial(trial.job_dir, trial.trial_dir, trial.record, trial.job()).checks
            if c.id == "H-target"
        ).status
        == PASS
    )
    _write_json_file(trial.trial_dir / "raidar-target-reap.json", {"docker_context": "mbp"})
    assert (
        next(
            c
            for c in audit_trial(trial.job_dir, trial.trial_dir, trial.record, trial.job()).checks
            if c.id == "H-target"
        ).status
        == VIOLATION
    )

    # _pinned_harness_version edge cases: override, missing/corrupt/kwargs-less config.json
    override_rec = trial.record.model_copy(update={"agent_override": "nop"})
    assert (
        next(
            c
            for c in audit_trial(trial.job_dir, trial.trial_dir, override_rec, trial.job()).checks
            if c.id == "E9"
        ).status
        == NOT_APPLICABLE
    )
    (trial.trial_dir / "config.json").unlink()
    assert (
        next(
            c
            for c in audit_trial(trial.job_dir, trial.trial_dir, trial.record, trial.job()).checks
            if c.id == "E9"
        ).status
        == NOT_APPLICABLE
    )
    (trial.trial_dir / "config.json").write_text("{bad")
    assert (
        next(
            c
            for c in audit_trial(trial.job_dir, trial.trial_dir, trial.record, trial.job()).checks
            if c.id == "E9"
        ).status
        == NOT_APPLICABLE
    )
    _write_json_file(trial.trial_dir / "config.json", {"agent": {"name": "custom"}})
    assert (
        next(
            c
            for c in audit_trial(trial.job_dir, trial.trial_dir, trial.record, trial.job()).checks
            if c.id == "E9"
        ).status
        == NOT_APPLICABLE
    )
    _write_json_file(trial.trial_dir / "config.json", {"agent": {"kwargs": {}}})
    assert (
        next(
            c
            for c in audit_trial(trial.job_dir, trial.trial_dir, trial.record, trial.job()).checks
            if c.id == "E9"
        ).status
        == NOT_APPLICABLE
    )
