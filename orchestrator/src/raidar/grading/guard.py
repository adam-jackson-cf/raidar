"""Pre-agent leak check: the half of the leak assertion ``verify()`` cannot do.

In Harbor 0.23's shared multi-step mode, Harbor empties ``/tests`` right
before it calls ``verify()``, so a hidden test baked into the agent image (or
placed by a step's setup) is gone by then, even though the agent could read
it. ``install_leak_guard`` adds an ``AGENT_START`` hook that runs the same scan
immediately before each agent phase and stores the report host-side, where
``RaidarVerifier`` requires it (fail closed) and folds it into the step's
leak verdict. A scan that cannot complete raises, so the agent phase never
starts on an unchecked environment.

Usage (trial runner)::

    trial = await Trial.create(config)
    install_leak_guard(trial, oracle_bundle)
    await trial.run()
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Protocol

from raidar.contract.sandbox import Shell

if TYPE_CHECKING:
    from harbor.models.task.config import TaskConfig
    from harbor.models.trial.paths import TrialPaths
    from harbor.trial.hooks import TrialEvent, TrialHookEvent
    from harbor.trial.trial import TrialHookCallback
from raidar.grading.bundle import VerifierBundle, load_bundle
from raidar.grading.leak import LeakScanError, scan_agent_environment
from raidar.grading.records import step_record_dir, write_pre_agent_leak


def current_step(event: TrialHookEvent, bundle: VerifierBundle) -> str:
    """The step whose agent phase is starting (Harbor appends its StepResult first)."""
    steps = event.result.step_results
    return bundle.resolve_step(steps[-1].step_name if steps else None)


class GuardedTrial(Protocol):
    """What the leak guard and the trial's other hooks need of a Harbor ``Trial``."""

    @property
    def paths(self) -> TrialPaths: ...

    @property
    def agent_environment(self) -> Shell: ...

    def add_hook(self, event: TrialEvent, hook: TrialHookCallback) -> None: ...


class TrialTask(Protocol):
    """What Raidar's hooks read of a Harbor ``Task``: its configuration."""

    @property
    def config(self) -> TaskConfig: ...


class AgentTrial(GuardedTrial, Protocol):
    """A trial whose hooks act as the task's agent user."""

    @property
    def task(self) -> TrialTask: ...


def install_leak_guard(trial: GuardedTrial, oracle_bundle: str | Path) -> None:
    from harbor.trial.hooks import TrialEvent

    bundle = load_bundle(Path(oracle_bundle))

    async def before_agent(event: TrialHookEvent) -> None:
        step = current_step(event, bundle)
        report = await scan_agent_environment(trial.agent_environment, bundle)
        write_pre_agent_leak(step_record_dir(trial.paths.trial_dir, step), report)
        if not report.clean:
            raise LeakScanError(f"hidden verifier tests detected before agent step {step!r}")

    trial.add_hook(TrialEvent.AGENT_START, before_agent)
