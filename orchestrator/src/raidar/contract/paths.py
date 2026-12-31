"""Repository layout: tracked ``lab/`` definitions and the generated ``var/`` root.

``lab/`` holds the run-time data the code loads, each tree at one explicit path below: the
experiments, the problem pins, the ledger, the agent definitions (``lab/agents/``), the workflow
definitions (``lab/workflows/``) with their release register (``lab/releases.yaml``), the
runtime-pack recipes (``lab/environments/``), judge policies (``lab/judge/``) and reviewed
stage-check evidence (``lab/stage-checks/``).

``var/`` holds generated execution data (jobs, Assessment stores, analysis output,
imported problem content and scratch logs); it is git-ignored. ``RAIDAR_VAR`` relocates
it; unset, it is ``<repo>/var``.
"""

from __future__ import annotations

import os
from pathlib import Path

VAR_ENV = "RAIDAR_VAR"
LAB_DIR = "lab"
VAR_DIR = "var"


def _detect_repo_root(source_file: Path | None = None, *, cwd: Path | None = None) -> Path:
    """Locate the Raidar lab root: source checkout first, else nearest ancestor with ``lab/``."""
    anchor = Path(__file__) if source_file is None else source_file
    candidate = anchor.resolve().parents[4]
    if (candidate / LAB_DIR).is_dir():
        return candidate
    start = (Path.cwd() if cwd is None else cwd).resolve()
    for ancestor in (start, *start.parents):
        if (ancestor / LAB_DIR).is_dir():
            return ancestor
    return start


REPO_ROOT = _detect_repo_root(Path(__file__))
ORCHESTRATOR_ROOT = REPO_ROOT / "orchestrator"


def var_root(repo_root: Path = REPO_ROOT) -> Path:
    """The generated-data root: ``$RAIDAR_VAR`` when set, else ``<repo_root>/var``."""
    override = os.environ.get(VAR_ENV)
    return Path(override).resolve() if override else repo_root / VAR_DIR


def jobs_root() -> Path:
    return var_root() / "jobs"


def tmp_root() -> Path:
    return var_root() / "tmp"


def stage_checks_root(repo_root: Path = REPO_ROOT) -> Path:
    """Reviewed stage-check records, tracked outside the stage package trees."""
    return lab_root(repo_root) / "stage-checks"


def stages_root(repo_root: Path = REPO_ROOT) -> Path:
    """Stage packages: ``lab/stages/<ns>/<name>/``."""
    return lab_root(repo_root) / "stages"


def lab_root(repo_root: Path = REPO_ROOT) -> Path:
    return repo_root / LAB_DIR


def agents_root(repo_root: Path = REPO_ROOT) -> Path:
    """Agent definitions: ``lab/agents/<name>.yaml``."""
    return lab_root(repo_root) / "agents"


def workflows_root(repo_root: Path = REPO_ROOT) -> Path:
    """Workflow definitions: ``lab/workflows/<ns>/<name>/workflow.yaml``."""
    return lab_root(repo_root) / "workflows"


def releases_file(repo_root: Path = REPO_ROOT) -> Path:
    """The release register of agents, workflows and stages (``name@N`` -> content hash)."""
    return lab_root(repo_root) / "releases.yaml"


def problems_root(repo_root: Path = REPO_ROOT) -> Path:
    """Committed problem pins and manifests: ``lab/problems/``."""
    return lab_root(repo_root) / "problems"


def environments_root(repo_root: Path = REPO_ROOT) -> Path:
    """Run-time data of the runtime packs: ``lab/environments/<runtime>/``."""
    return lab_root(repo_root) / "environments"


def judge_root(repo_root: Path = REPO_ROOT) -> Path:
    """Judge policies and question sets: ``lab/judge/``."""
    return lab_root(repo_root) / "judge"
