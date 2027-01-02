"""Fast behavioural proofs for maintained Python inventory coverage."""

from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parents[2]
ROOTS = (
    "orchestrator/src",
    "orchestrator/tests",
    "contract/src",
    "scripts",
    "lab/stages/raidar/verify/tool/src",
    "lab/stages/custom/new/tool/src",
)


def _checker() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "mypy_coverage_proofs", ROOT / "scripts/checks/check-mypy-coverage.py"
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("omitted", ROOTS)
def test_each_omitted_maintained_root_has_one_actionable_finding(omitted: str) -> None:
    findings = _checker().coverage_findings(ROOTS, [root for root in ROOTS if root != omitted])
    assert len(findings) == 1
    assert re.fullmatch(
        rf"{re.escape(omitted)}: MYPY\.package-coverage: [^\r\n;]+; [^\r\n]+",
        findings[0],
    )


def test_package_selection_does_not_hide_a_new_sibling_package() -> None:
    covered = "lab/stages/custom/new/tool/src/existing"
    omitted = "lab/stages/custom/new/tool/src/existing_extra"
    findings = _checker().coverage_findings([covered, omitted, omitted], [covered])
    assert len(findings) == 1
    assert findings[0].startswith(f"{omitted}: MYPY.package-coverage:")
    assert "; " in findings[0]
    assert "\n" not in findings[0]


def test_complete_root_inventory_covers_packages_without_redundant_targets() -> None:
    discovered = [*ROOTS, "orchestrator/src/raidar", "contract/src/raidar_contract"]
    assert _checker().coverage_findings(discovered, ROOTS) == []


def test_nonmaintained_paths_never_create_inventory_drift() -> None:
    excluded = [
        "docs/examples",
        "var/generated/tool/src",
        "orchestrator/tests/fixtures/stages/acme/probe/fixtures/case/state",
        "lab/stages/raidar/verify/fixtures/tool/src",
    ]
    assert _checker().coverage_findings([*ROOTS, *excluded], ROOTS) == []
    assert _checker().coverage_findings(excluded, []) == []


def test_owned_code_beside_fixture_programs_stays_maintained() -> None:
    owned = [
        "orchestrator/tests/fixtures/stages/acme/probe/tool/src/probe",
        "lab/stages/custom/new/tool/src/fixtures",
    ]
    findings = _checker().coverage_findings(owned, [])
    assert [line.split(":", 1)[0] for line in findings] == sorted(owned)


def test_multiple_omissions_are_reported_once_in_stable_order() -> None:
    checker = _checker()
    discovered = ["scripts", "orchestrator/tests", "scripts"]
    findings = checker.coverage_findings(discovered, [])
    assert len(findings) == 2
    assert findings == checker.coverage_findings(list(reversed(discovered)), [])
    assert {line.split(":", 1)[0] for line in findings} == {"scripts", "orchestrator/tests"}


def test_scan_input_validation_rejects_unsafe_roots_configs_and_targets(tmp_path: Path) -> None:
    checker = _checker()
    config = tmp_path / "orchestrator" / "pyproject.toml"
    config.parent.mkdir(parents=True)
    config.write_text('[tool.mypy]\nfiles = ["src"]\n', encoding="utf-8")

    root, resolved_config, targets = checker._resolve_scan_inputs(["--root", str(tmp_path)])
    assert root == tmp_path.resolve()
    assert resolved_config == config.resolve()
    assert targets == ["orchestrator/src"]

    not_a_dir = tmp_path / "file.txt"
    not_a_dir.write_text("x", encoding="utf-8")
    with pytest.raises(ValueError, match="not a directory"):
        checker._validated_root(not_a_dir)
    with pytest.raises(ValueError, match="NUL"):
        checker._validated_root(Path("bad\x00root"))
    with pytest.raises(ValueError, match="NUL"):
        checker._validated_config(Path("bad\x00.toml"), tmp_path)
    with pytest.raises(ValueError, match="invalid mypy config"):
        checker._validated_config(not_a_dir, tmp_path)

    dash_config = tmp_path / "-evil.toml"
    dash_config.write_text("", encoding="utf-8")
    with pytest.raises(ValueError, match="invalid mypy config"):
        checker._validated_config(dash_config, tmp_path)

    with pytest.raises(ValueError, match="list of non-empty strings"):
        checker._validated_targets(tmp_path.resolve(), config.resolve(), "src")
    with pytest.raises(ValueError, match="NUL"):
        checker._validated_targets(tmp_path.resolve(), config.resolve(), ["src\x00"])
    with pytest.raises(ValueError, match="invalid mypy target"):
        checker._validated_targets(tmp_path.resolve(), config.resolve(), ["../-flag"])
    with pytest.raises(ValueError, match="not in the subpath"):
        checker._validated_targets(tmp_path.resolve(), config.resolve(), ["../../outside"])
