"""``raidar validate`` and ``raidar lock`` for ``experiment.yaml`` files."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, TypedDict, Unpack

import click

from raidar.contract.paths import tmp_root
from raidar.contract.references import RefKind
from raidar.design.experiment.loader import LoadedExperiment, load_experiment, overrides_from_cli
from raidar.design.experiment.lock import (
    LockError,
    StaleLockError,
    build_lock,
    check_lock_file,
    default_lock_path,
    default_resolvers,
    render_lock,
)
from raidar.design.experiment.validation import SpecValidationError, spec_warnings
from raidar.subject.draft import draft_resolution


def register(main: click.Group) -> None:
    main.add_command(validate_command)
    main.add_command(lock_command)


def _override_options(command: Callable[..., Any]) -> Callable[..., Any]:
    decorators = [
        click.argument("experiment", type=click.Path(exists=True, dir_okay=False, path_type=Path)),
        click.option("--attempts", type=int, default=None, help="Override analysis.attempts."),
        click.option("--seed", type=int, default=None, help="Override analysis.seed."),
        click.option(
            "--set",
            "assignments",
            multiple=True,
            metavar="KEY=VALUE",
            help="Dotted-path override; wins over flags, which win over the file.",
        ),
    ]
    for decorator in reversed(decorators):
        command = decorator(command)
    return command


def load_cli_experiment(
    experiment: Path,
    attempts: int | None,
    seed: int | None,
    assignments: Sequence[str],
) -> LoadedExperiment:
    overrides = overrides_from_cli(attempts=attempts, seed=seed, assignments=assignments)
    try:
        loaded = load_experiment(experiment, overrides)
    except SpecValidationError as exc:
        raise click.ClickException(str(exc)) from exc
    for warning in spec_warnings(loaded.spec):
        click.echo(f"warning: {warning.render()}", err=True)
    return loaded


@click.command("validate")
@_override_options
def validate_command(
    experiment: Path,
    attempts: int | None,
    seed: int | None,
    assignments: tuple[str, ...],
) -> None:
    """Validate an experiment.yaml (schema, releases, kind and naming rules)."""
    loaded = load_cli_experiment(experiment, attempts, seed, assignments)
    spec = loaded.spec
    available = default_resolvers().available_kinds()
    click.echo("Experiment validation passed.")
    click.echo(f"  id: {spec.id}  kind: {spec.kind}  runtime: {spec.runtime}")
    click.echo(f"  problems: {len(spec.problems)}")
    arms = (f"{arm.id} ({spec.agent(arm.agent).release}, {arm.workflow})" for arm in spec.arms)
    click.echo(f"  arms: {', '.join(arms)}")
    click.echo(f"  baseline_arm: {spec.analysis.baseline_arm}")
    click.echo(f"  attempts: {spec.analysis.attempts}  concurrency: {spec.analysis.concurrency}")
    click.echo(f"  metric: {spec.assessment.metric or 'default by K (at lock)'}")
    for kind, refs in spec.references().items():
        if not refs:
            continue
        state = "resolver available" if RefKind(kind) in available else "resolver pending"
        click.echo(f"  {kind} references: {len(refs)} ({state})")


class _LockOptions(TypedDict):
    experiments: tuple[Path, ...]
    attempts: int | None
    seed: int | None
    assignments: tuple[str, ...]
    output: Path | None
    check: bool
    ignore_host_python: bool
    draft: bool


@click.command("lock")
@click.argument(
    "experiments",
    nargs=-1,
    required=True,
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
)
@click.option("--attempts", type=int, default=None, help="Override analysis.attempts.")
@click.option("--seed", type=int, default=None, help="Override analysis.seed.")
@click.option(
    "--set",
    "assignments",
    multiple=True,
    metavar="KEY=VALUE",
    help="Dotted-path override; wins over flags, which win over the file.",
)
@click.option(
    "--output",
    type=click.Path(dir_okay=False, path_type=Path),
    default=None,
    help="Lock file path (default: <experiment name>.lock.json next to the experiment).",
)
@click.option(
    "--check",
    is_flag=True,
    help="Fail if the existing lock differs, naming each stale section; write nothing.",
)
@click.option(
    "--ignore-host-python",
    is_flag=True,
    help="With --check: accept a different host Python patch in toolchain.python only.",
)
@click.option(
    "--draft",
    is_flag=True,
    help="Smoke experiments only: resolve unregistered packages and workflows from the working "
    "tree and write the lock under var/tmp/drafts (a dev job; never admits a measured run).",
)
def lock_command(**options: Unpack[_LockOptions]) -> None:
    """Resolve one or more experiments to content hashes and pinned versions.

    ``lock_sha256`` is the digest of the execution section only: relocking
    after a scorer, metric, threshold or toolchain change keeps it, so jobs
    executed under the earlier lock still match.
    """
    experiments = options["experiments"]
    check = options["check"]
    draft = options["draft"]
    output = options["output"]
    _reject_combinations(
        check, draft, options["ignore_host_python"], output, count=len(experiments)
    )
    for experiment in experiments:
        _lock_one(experiment, options)


def _lock_one(experiment: Path, options: _LockOptions) -> None:
    check = options["check"]
    draft = options["draft"]
    output = options["output"]
    with draft_resolution(draft):
        loaded = load_cli_experiment(
            experiment, options["attempts"], options["seed"], options["assignments"]
        )
    lock_path = output or _default_target(loaded, draft)
    lock, note = _resolve(loaded, lock_path, draft, check, options["ignore_host_python"])
    summary = f"{lock_path} (lock_sha256 {str(lock['lock_sha256'])[:12]})"
    if check:
        if note:
            click.echo(f"Note: {note}")
        click.echo(f"Lock is current: {summary}")
        return
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    lock_path.write_bytes(render_lock(lock))
    click.echo(f"Wrote {summary}")
    if draft:
        click.echo(f"draft lock: a dev job; run it with `--lock {lock_path}`, never measured.")


def _reject_combinations(
    check: bool,
    draft: bool,
    ignore_host_python: bool,
    output: Path | None,
    *,
    count: int = 1,
) -> None:
    if count > 1 and not check:
        raise click.UsageError("Multiple experiments are only supported with --check")
    if count > 1 and output is not None:
        raise click.UsageError("--output cannot be combined with multiple experiments")
    if ignore_host_python and not check:
        raise click.UsageError("--ignore-host-python needs --check")
    if draft and check:
        raise click.UsageError("--draft writes a lock; it cannot be combined with --check")
    if draft and output is not None:
        raise click.UsageError("--draft chooses its output under var/tmp; do not pass --output")


def _resolve(
    loaded: LoadedExperiment, lock_path: Path, draft: bool, check: bool, ignore_host_python: bool
) -> tuple[dict[str, object], str | None]:
    """The lock, and with ``check`` the note of comparing it to the file on disk."""
    try:
        lock = build_lock(loaded, lock_path=lock_path, draft=draft)
        if not check:
            return lock, None
        return lock, check_lock_file(lock_path, lock, ignore_host_python=ignore_host_python)
    except (LockError, StaleLockError) as exc:
        raise click.ClickException(str(exc)) from exc


def _default_target(loaded: LoadedExperiment, draft: bool) -> Path:
    """Next to the experiment, or in its own ``var/tmp/drafts/<id>`` folder."""
    target = default_lock_path(loaded.path)
    return tmp_root() / "drafts" / loaded.spec.id / target.name if draft else target
