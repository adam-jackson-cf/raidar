# experiment-observations

## Overview

Reports what a completed Raidar experiment observed. It validates the jobs'
provenance against their lock, recomputes per-arm outcomes from verifier records
and the Assessment store, reads verdicts from `analysis.json`, reconciles failure
evidence through `fault-catalog`, and writes a traceable observations report. It
gives no recommendations and no model-selection advice.

Ported from `slop-code-bench/.agents/skills/experiment-observations` (SCB) and
adapted to Raidar's jobs, trials, step results, attempts, arms, verifier
rewards, ATIF trajectories, Assessment store and `analysis.json`.

## When to use it

- Report one completed experiment (an ab-test or a benchmark).
- Explain an arm difference with evidence, before proposing a revision.
- Publish reconciled fault evidence for a job.

## Example prompts

- "Report what job <job> of <experiment> observed."
- "Reconcile the observed faults and give me the concise view."

## References

- [Validate and analyse](references/validate-and-analyze-workflow.md)
- [Reconcile observed faults](references/reconcile-faults-workflow.md)
- [Finalise the report](references/finalize-report-workflow.md)

## Current limitations

- **Report location.** `var/analysis/<experiment-id>/` is gitignored, so reports are
  local unless the user asks for a tracked copy.
- **Per-case failure matrix.** No public `make` target computes the per-case failure
  matrix; Step 1 reads `record.json` and `grading.log` directly.
- **Benchmark kind.** The concise template is written for ab-tests; benchmark
  reports should include the ranking view (mean ± CI, pass@k, cost) from `analysis.json`.
