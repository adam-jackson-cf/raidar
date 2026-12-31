"""End-to-end wheel build and isolated fresh-venv installation without Harbor or LiteLLM."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from raidar.contract.paths import REPO_ROOT
from raidar.contract.uv import locked_uv

pytestmark = pytest.mark.slow


def _run(
    argv: list[str], *, cwd: Path = REPO_ROOT, env: dict[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        argv,
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


def _build_and_install_wheel(tmp_path: Path, env: dict[str, str]) -> tuple[Path, Path]:
    uv = str(locked_uv())
    dist_dir = tmp_path / "dist"
    venv_dir = tmp_path / "venv"
    offline = env.get("UV_OFFLINE") == "1" or env.get("CI_GATE_OFFLINE") == "1"
    build_cmd = [uv, "build", "orchestrator", "--wheel", "--out-dir", str(dist_dir)]
    if offline:
        build_cmd.insert(2, "--offline")
    built = _run(build_cmd, env=env)
    assert built.returncode == 0, built.stderr + built.stdout
    wheels = list(dist_dir.glob("raidar-*.whl"))
    assert len(wheels) == 1

    created = _run([uv, "venv", str(venv_dir), "--python", sys.executable], env=env)
    assert created.returncode == 0, created.stderr + created.stdout
    python_bin = venv_dir / "bin" / "python"
    install_cmd = [uv, "pip", "install", "--python", str(python_bin), str(wheels[0])]
    if offline:
        install_cmd.insert(3, "--offline")
    installed = _run(install_cmd, env=env)
    assert installed.returncode == 0, installed.stderr + installed.stdout
    return python_bin, venv_dir / "bin" / "raidar"


def test_wheel_installs_cleanly_in_isolated_venv_without_harbor_or_litellm(
    tmp_path: Path,
) -> None:
    env = dict(os.environ)
    env.setdefault("UV_CACHE_DIR", str(REPO_ROOT / ".cache" / "uv"))
    python_bin, raidar_bin = _build_and_install_wheel(tmp_path, env)

    # Confirm neither harbor nor litellm is installed, and core imports/CLI succeed.
    probe_script = "\n".join(
        [
            "import importlib.util",
            "assert importlib.util.find_spec('harbor') is None",
            "assert importlib.util.find_spec('litellm') is None",
            "import raidar, raidar_contract",
            "from raidar.contract.harbor_backend import (",
            "    HarborUnavailableError, is_harbor_available, require_harbor",
            ")",
            "assert is_harbor_available() is False",
            "try:",
            "    require_harbor('wheel-probe')",
            "except HarborUnavailableError as exc:",
            "    assert 'raidar[harbor]' in str(exc)",
            "else:",
            "    raise AssertionError('expected HarborUnavailableError')",
        ]
    )
    probe = _run([str(python_bin), "-c", probe_script], env=env)
    assert probe.returncode == 0, probe.stderr + probe.stdout

    conformance = _run([str(python_bin), "-m", "raidar_contract.conformance.check"], env=env)
    assert conformance.returncode == 0, conformance.stderr + conformance.stdout
    assert "conformance cases passed" in conformance.stdout

    for args in (
        ["--version"],
        ["--help"],
        ["agent", "list"],
        ["ledger", "check"],
        ["releases", "check"],
        [
            "validate",
            "lab/experiments/smoke/python__circuit_eval-cp1__agent-health/experiment.yaml",
        ],
    ):
        result = _run([str(raidar_bin), *args], env=env)
        assert result.returncode == 0, f"raidar {args} failed: {result.stderr}{result.stdout}"
