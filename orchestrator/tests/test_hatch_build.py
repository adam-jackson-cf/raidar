"""Unit tests for the Hatchling contract bundling build hook."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from hatch_build import ContractBundleHook


def _make_hook(root: Path, target_name: str) -> ContractBundleHook:
    return ContractBundleHook(
        root=str(root),
        config={},
        build_config=None,
        metadata=None,
        directory=str(root / "dist"),
        target_name=target_name,
    )


def _seed_contract(base: Path) -> None:
    (base / "src/raidar_contract").mkdir(parents=True)
    (base / "conformance").mkdir(parents=True)
    (base / "conformance/check.py").write_text("# check\n", encoding="utf-8")
    (base / "conformance/cases.json").write_text("[]\n", encoding="utf-8")


def test_editable_build_leaves_force_include_untouched(tmp_path: Path) -> None:
    root = tmp_path / "orchestrator"
    root.mkdir()
    build_data: dict[str, Any] = {"force_include": {}}
    _make_hook(root, "wheel").initialize("editable", build_data)
    assert build_data["force_include"] == {}


def test_sdist_and_wheel_bundle_contract_from_repo_and_sdist_fallback(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    orchestrator = repo / "orchestrator"
    orchestrator.mkdir(parents=True)
    _seed_contract(repo / "contract")

    sdist_data: dict[str, Any] = {"force_include": {}}
    _make_hook(orchestrator, "sdist").initialize("standard", sdist_data)
    assert sdist_data["force_include"] == {
        str(repo / "contract/src/raidar_contract"): "_bundled_contract/src/raidar_contract",
        str(repo / "contract/conformance/check.py"): "_bundled_contract/conformance/check.py",
        str(repo / "contract/conformance/cases.json"): "_bundled_contract/conformance/cases.json",
    }

    sdist_root = tmp_path / "unpacked-sdist"
    _seed_contract(sdist_root / "_bundled_contract")
    wheel_data: dict[str, Any] = {"force_include": {}}
    _make_hook(sdist_root, "wheel").initialize("standard", wheel_data)
    assert wheel_data["force_include"] == {
        str(sdist_root / "_bundled_contract/src/raidar_contract"): "raidar_contract",
        str(sdist_root / "_bundled_contract/conformance/check.py"): (
            "raidar_contract/conformance/check.py"
        ),
        str(sdist_root / "_bundled_contract/conformance/cases.json"): (
            "raidar_contract/conformance/cases.json"
        ),
    }

    other_data: dict[str, Any] = {"force_include": {}}
    _make_hook(sdist_root, "custom").initialize("standard", other_data)
    assert other_data["force_include"] == {}


def test_missing_contract_source_raises_file_not_found(tmp_path: Path) -> None:
    root = tmp_path / "isolated"
    root.mkdir()
    with pytest.raises(FileNotFoundError, match="raidar_contract source not found"):
        _make_hook(root, "wheel").initialize("standard", {"force_include": {}})
