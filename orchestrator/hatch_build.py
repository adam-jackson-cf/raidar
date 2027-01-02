"""Hatchling build hook: bundle portable ``raidar_contract`` into sdist and wheel."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

_SDIST_PREFIX = "_bundled_contract"


def _contract_force_include(root: Path, target_name: str, version: str) -> dict[str, str]:
    """Map portable contract sources into Hatchling ``force_include`` entries."""
    if version == "editable":
        return {}
    repo_contract = root.parent / "contract"
    sdist_contract = root / _SDIST_PREFIX
    contract_dir = (
        repo_contract if (repo_contract / "src/raidar_contract").is_dir() else sdist_contract
    )
    if not (contract_dir / "src/raidar_contract").is_dir():
        raise FileNotFoundError(f"raidar_contract source not found under {contract_dir}")
    if target_name == "sdist":
        return {
            str(contract_dir / "src/raidar_contract"): f"{_SDIST_PREFIX}/src/raidar_contract",
            str(contract_dir / "conformance/check.py"): f"{_SDIST_PREFIX}/conformance/check.py",
            str(contract_dir / "conformance/cases.json"): f"{_SDIST_PREFIX}/conformance/cases.json",
        }
    if target_name == "wheel":
        return {
            str(contract_dir / "src/raidar_contract"): "raidar_contract",
            str(contract_dir / "conformance/check.py"): "raidar_contract/conformance/check.py",
            str(contract_dir / "conformance/cases.json"): "raidar_contract/conformance/cases.json",
        }
    return {}


class _FallbackBuildHook:
    root: str
    target_name: str

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        del args
        self.root = str(kwargs.get("root", ""))
        self.target_name = str(kwargs.get("target_name", ""))


if TYPE_CHECKING:
    _BuildHookBase = _FallbackBuildHook
else:
    try:
        from hatchling.builders.hooks.plugin.interface import (
            BuildHookInterface as _BuildHookBase,
        )
    except ModuleNotFoundError:
        _BuildHookBase = _FallbackBuildHook


class ContractBundleHook(_BuildHookBase):
    """Include ``raidar_contract`` from ``../contract`` (repo) or ``_bundled_contract`` (sdist)."""

    def initialize(self, version: str, build_data: dict[str, Any]) -> None:
        build_data["force_include"].update(
            _contract_force_include(Path(self.root), self.target_name, version)
        )
