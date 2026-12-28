"""The analysis command retains registered evidence and labels an unmodified locked decision."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest
from click.testing import CliRunner

import raidar.cli.analyze as analyze_cli
from raidar.evaluation.analysis.outcomes import PoolFinding, PoolingReport
from tests.analysis_support import analysis_lock, inputs, paired_arms


def test_locked_defaults_preserve_pins_without_claiming_thresholds_changed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    lock = analysis_lock(
        ["correctness@10"],
        min_pairs=5,
        max_exclusion_fraction=0.2,
        alpha=0.05,
        min_effects={},
    )
    loaded = replace(
        inputs(paired_arms("solve_rate", [0.0, 0.0], [1.0, 1.0]), 2),
        primary_outcome="solve_rate",
        errata={"toy@1": {"sha256": "a" * 64, "exclude_from_solved": []}},
        solvable={"toy@1": {"sha256": "b" * 64, "cases": {"checkpoint_1": 1}}},
        pooling=PoolingReport(findings=(PoolFinding(field="subject", message="different arms"),)),
    )
    job, store = tmp_path / "job", tmp_path / "store"
    job.mkdir()
    store.mkdir()
    monkeypatch.setattr(analyze_cli, "load_inputs", lambda request: (loaded, lock))
    output = tmp_path / "output"
    result = CliRunner().invoke(
        analyze_cli.analyze,
        [str(job), "--store", str(store), "--output", str(output)],
    )
    assert result.exit_code == 0, result.output
    report = json.loads((output / "analysis.json").read_text())
    assert loaded.errata is not None
    assert loaded.solvable is not None
    assert report["errata"] == dict(loaded.errata)
    assert report["solvable"] == dict(loaded.solvable)
    assert report["settings"]["pinned_by_lock"]
    assert report["settings"]["changed_from_defaults"] == []
    assert "settings changed from defaults" not in result.output
    assert "records integrity unmeasured" not in result.output
    assert "pooling override subject" in result.output
    assert "raw solve_rate" not in result.output


def test_range_audit_command_reads_dirs_and_files_and_rejects_bad_inputs(tmp_path: Path) -> None:
    report_dir = tmp_path / "run-a"
    report_dir.mkdir()
    sample = {
        "kind": "raidar-analysis-report",
        "discrimination": [
            {
                "arm": "baseline",
                "problem": "scb/toy@1",
                "basis": "solved_solvable",
                "checkpoints": 1,
                "measured": 1,
                "discriminating": 1,
                "ceiling": 0,
                "wall": 0,
                "underpowered": 0,
                "share": 1.0,
                "flag": None,
                "steps": [
                    {
                        "step": "checkpoint_1",
                        "n": 5,
                        "solved": 3,
                        "rate": 0.6,
                        "classification": "discriminating",
                    }
                ],
            }
        ],
    }
    report_file = report_dir / "analysis.json"
    report_file.write_text(json.dumps(sample), encoding="utf-8")
    out_dir = tmp_path / "audit-out"
    md_res = CliRunner().invoke(
        analyze_cli.range_audit, [str(report_dir), "--output", str(out_dir)]
    )
    assert md_res.exit_code == 0, md_res.output
    assert "scb/toy@1" in md_res.output
    assert (out_dir / "range-audit.md").is_file()
    assert json.loads((out_dir / "range-audit.json").read_text())["problems"][0]["status"] == (
        "discriminating"
    )

    json_res = CliRunner().invoke(analyze_cli.range_audit, [str(report_file), "--json"])
    assert json_res.exit_code == 0, json_res.output
    assert json.loads(json_res.output)["kind"] == "raidar-range-audit"

    missing_dir = tmp_path / "empty"
    missing_dir.mkdir()
    assert CliRunner().invoke(analyze_cli.range_audit, [str(missing_dir)]).exit_code != 0

    bad_json = tmp_path / "bad.json"
    bad_json.write_text("{broken", encoding="utf-8")
    assert CliRunner().invoke(analyze_cli.range_audit, [str(bad_json)]).exit_code != 0

    wrong_kind = tmp_path / "wrong.json"
    wrong_kind.write_text(json.dumps({"kind": "other"}), encoding="utf-8")
    assert CliRunner().invoke(analyze_cli.range_audit, [str(wrong_kind)]).exit_code != 0
