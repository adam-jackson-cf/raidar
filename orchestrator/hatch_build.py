"""Hatchling build hook: bundle portable ``raidar_contract`` into sdist and wheel."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from hatchling.builders.hooks.plugin.interface import BuildHookInterface

_SDIST_PREFIX = "_bundled_contract"


class ContractBundleHook(BuildHookInterface[Any]):
    """Include ``raidar_contract`` from ``../contract`` (repo) or ``_bundled_contract`` (sdist)."""

    def initialize(self, version: str, build_data: dict[str, Any]) -> None:
        if version == "editable":
            return
        root = Path(self.root)
        repo_contract = root.parent / "contract"
        sdist_contract = root / _SDIST_PREFIX
        contract_dir = (
            repo_contract if (repo_contract / "src/raidar_contract").is_dir() else sdist_contract
        )
        if not (contract_dir / "src/raidar_contract").is_dir():
            raise FileNotFoundError(f"raidar_contract source not found under {contract_dir}")
        force_include: dict[str, str] = build_data["force_include"]
        if self.target_name == "sdist":
            force_include[str(contract_dir / "src/raidar_contract")] = (
                f"{_SDIST_PREFIX}/src/raidar_contract"
            )
            force_include[str(contract_dir / "conformance/check.py")] = (
                f"{_SDIST_PREFIX}/conformance/check.py"
            )
            force_include[str(contract_dir / "conformance/cases.json")] = (
                f"{_SDIST_PREFIX}/conformance/cases.json"
            )
        elif self.target_name == "wheel":
            force_include[str(contract_dir / "src/raidar_contract")] = "raidar_contract"
            force_include[str(contract_dir / "conformance/check.py")] = (
                "raidar_contract/conformance/check.py"
            )
            force_include[str(contract_dir / "conformance/cases.json")] = (
                "raidar_contract/conformance/cases.json"
            )
