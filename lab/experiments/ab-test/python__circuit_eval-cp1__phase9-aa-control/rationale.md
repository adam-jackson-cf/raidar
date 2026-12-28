# Phase 9 A/A Lab Control

- **Question:** Does Raidar's comparative pipeline report no spurious effect (`equivalent` or `inconclusive`, never `improved` or `worse`) when two arms run identical `codex@3` + `raidar/one-shot@2` definitions?
- **Primary outcome:** `solve_rate` (pre-registered equivalence margin `0.25`; secondary `correctness` margin `0.15`).
- **Attrition guard:** `max_exclusion_difference: 0.2`.
- **Expected verdict:** `equivalent` or `inconclusive` across 5 paired attempts on `scb/circuit_eval.checkpoint_1@38d627ecf668`.
