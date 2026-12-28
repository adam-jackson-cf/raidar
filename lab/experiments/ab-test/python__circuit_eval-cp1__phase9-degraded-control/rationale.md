# Phase 9 Degraded Lab Control

- **Question:** Does Raidar's comparative pipeline detect a deliberate regression (`worse`) when contrasting `raidar/degraded-control@1` against `raidar/one-shot@2`?
- **Primary outcome:** `solve_rate` (pre-registered equivalence margin `0.25`; secondary `correctness` margin `0.15`).
- **Attrition guard:** `max_exclusion_difference: 0.2`.
- **Expected verdict:** `worse` across 5 paired attempts on `scb/circuit_eval.checkpoint_1@38d627ecf668`.
