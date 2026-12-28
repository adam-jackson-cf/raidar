"""The manipulation checks and the scorer refs that report each (G5).

``gate_clean_at_step_end`` comes from ``verification-effort``. Analysis reads this table to find
each check's results (``raidar.evaluation.analysis.manipulation``).
"""

from __future__ import annotations

from raidar.scoring.catalog.outcomes import VERIFICATION_EFFORT_REF

GATE_CLEAN = "gate_clean_at_step_end"
DEFAULT_CHECKS = (GATE_CLEAN,)
VERIFICATION_EFFORT_REFS = (VERIFICATION_EFFORT_REF,)
GATE_SOURCE = "verification-effort"
CHECK_SCORERS: dict[str, tuple[str, tuple[str, ...]]] = {
    GATE_CLEAN: (GATE_SOURCE, VERIFICATION_EFFORT_REFS),
}
"""``{check: (result source, scorer refs that report it)}``."""
