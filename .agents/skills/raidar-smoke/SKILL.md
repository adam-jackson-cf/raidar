---
name: "raidar-smoke"
description: "Use when validating Raidar agent health or run mechanics with smoke trials."
---

# Task

## Select and run

- Check the selected Docker target and credentials through the public make targets.
- Default single trial: `make orchestrator-smoke TARGET=<name>`.
- Explicit agent release: `make agent-smoke TARGET=<name> RELEASE=codex@3 MODEL=gpt-6-luna REASONING_EFFORT=low`
  (`RELEASE` must be registered in `lab/releases.yaml` with a tool pin matching the Python pack;
  an empty `REASONING_EFFORT=` unsets the field, while `''` is an empty string).
- Validate any agent/provider/model pairing and host credentials first with
  `make agent-validate AGENT=<agent> PROVIDER=<provider> MODEL=<model> [REASONING_EFFORT=<level>]`.
- Every released smoke arm: `make smoke-agents TARGET=<name>` (`SMOKE_ARM=codex` selects the shipped arm).
- Use the experiment-execution procedure for a directly executed multi-checkpoint mechanics smoke.
- Do not set implementation environment variables to reproduce smoke-target internals.
  Agent versions default to pack pins.

## Validation and output

- Require valid trials, no health violations and /app changes at every executed step before calling a smoke clean.
- Report job path, selected agent/model/effort, target and terminal outcome.
- Label all smoke results operational and not citable.
