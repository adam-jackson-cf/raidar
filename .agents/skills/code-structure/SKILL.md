---
name: code-structure
description: Use when placing or moving Raidar code, tests, repository tooling, or configuration across capability boundaries.
---

# Raidar repository structure

Read the [implementation roadmap](../../../docs/roadmap.md) before changing workflow, stage, primitive, agent, problem, health, scoring, or identity behavior.

| Location                   | Owns                                                                                              |
| -------------------------- | ------------------------------------------------------------------------------------------------- |
| `orchestrator/src/raidar/` | The CLI and capability packages that plan, run, grade, and review experiments                     |
| `contract/`                | Portable schemas and conformance checks independent of the orchestrator                           |
| `review-surface/`          | The TypeScript review UI and its browser journeys                                                 |
| `lab/`                     | Experiment definitions, problem pins, agent and workflow releases, stage packages, and the ledger |
| `scripts/`                 | Repository checks, setup, and release tooling                                                     |

Put stages under `lab/stages/` and compose them from Raidar-owned primitives. Keep generated data under `var/` or `RAIDAR_VAR`.

Read the named [import-linter contracts](../../../orchestrator/.importlinter) before adding an import across capabilities. The configuration includes 22 contracts, including checks for environment packages, private agent adapters, and the standalone contract. Follow the configured dependency direction, including when moving a module.

Register new maintained files and their capabilities in [repository-owners.json](../../../scripts/checks/repository-owners.json). Review the file-level tier and affected seam mappings when adding or moving test coverage.

Run `make quality` for whole-tree policy, static analysis, and T1. Run `make gate-commit` on staged changes for the offline gate with affected local T2 seams. Run `make gate-ci` for full local T2 and the online dependency audit. See [setup and offline CI](../../../README.md#repository-gates) for provisioning and audit controls.
