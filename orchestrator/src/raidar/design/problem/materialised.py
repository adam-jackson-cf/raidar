"""Materialised problem content: verified task, verifier bundle, references, and locks."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from raidar.design.problem.content import content_digest, hidden_content_in_task
from raidar.design.problem.models import ProblemId, ProblemManifest
from raidar.grading.bundle import VerifierBundle, load_bundle
from raidar.grading.dependency_pins import (
    DEPENDENCY_DIR_SUFFIX,
    DependencyLockError,
    DependencyLocks,
)


class ProblemMaterialisationError(ValueError):
    """Materialised problem content is missing, drifted, leaks hidden tests, or has bad locks."""


@dataclass(frozen=True)
class ImportedProblem:
    """A manifest whose materialised content was verified against its digests."""

    manifest: ProblemManifest
    task_dir: Path
    bundle: VerifierBundle
    references_dir: Path

    def reference(self, step: str) -> Path:
        return self.references_dir / step

    @property
    def locks(self) -> DependencyLocks | None:
        """The pin's lock files as carried by the bundle (``None`` for a refused problem)."""
        carried = self.bundle.dependencies
        return None if carried is None else carried.locks


def deps_dir_for(registry_root: Path, problem: ProblemId) -> Path:
    """The generated dependency locks directory, committed beside the manifest."""
    return registry_root / problem.name / f"{problem.version}{DEPENDENCY_DIR_SUFFIX}"


def check_bundle_dependencies(
    problem: ProblemId,
    manifest: ProblemManifest,
    bundle: VerifierBundle,
    deps_dir: Path,
) -> None:
    """Verify the bundle carries the manifest pin's locks and the registry still holds them."""
    pins = manifest.dependencies
    carried = bundle.dependencies
    if pins is None:
        if carried is not None:
            raise ProblemMaterialisationError(
                f"problem {problem} bundle carries unpinned dependencies"
            )
        return
    if carried is None or carried.pins != pins:
        raise ProblemMaterialisationError(
            f"problem {problem} bundle dependencies differ from its pin"
        )
    try:
        DependencyLocks(deps_dir).read_pins(pins)
    except DependencyLockError as exc:
        raise ProblemMaterialisationError(f"problem {problem}: {exc}") from exc


def load_materialised_problem(
    problem: ProblemId,
    manifest: ProblemManifest,
    content_dir: Path,
    deps_dir: Path,
) -> ImportedProblem:
    """Load materialised problem content, refusing drift, dependency mismatch, or hidden leaks."""
    task_dir = content_dir / "task"
    bundle_dir = content_dir / "oracle"
    references = content_dir / "references"
    if not task_dir.is_dir() or not bundle_dir.is_dir():
        raise ProblemMaterialisationError(
            f"problem {problem} is not materialised under {content_dir}; "
            "run `raidar problem import` to regenerate it from the pinned source"
        )
    observed = {
        "task_sha256": content_digest(task_dir),
        "bundle_sha256": content_digest(bundle_dir),
        "references_sha256": content_digest(references),
    }
    drift = [
        f"{key}: manifest {getattr(manifest, key)[:12]} != store {value[:12]}"
        for key, value in observed.items()
        if getattr(manifest, key) != value
    ]
    if drift:
        raise ProblemMaterialisationError(f"problem {problem} content drifted: {'; '.join(drift)}")
    bundle = load_bundle(bundle_dir)
    check_bundle_dependencies(problem, manifest, bundle, deps_dir)
    leaked = hidden_content_in_task(task_dir, bundle)
    if leaked:
        raise ProblemMaterialisationError(
            f"problem {problem} task exposes hidden verifier content: {leaked}"
        )
    return ImportedProblem(
        manifest=manifest, task_dir=task_dir, bundle=bundle, references_dir=references
    )
