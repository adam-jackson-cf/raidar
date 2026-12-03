---
name: testing-approach
description: Use when adding, reviewing, debugging, or maintaining tests in Raidar.
---

# Raidar testing approach

Place tests by the behavior owner. Follow [test placement guidance](../../../orchestrator/tests/AGENTS.md) and declare each new test file and its markers in [repository-owners.json](../../../scripts/checks/repository-owners.json).

| Tier | Scope                                                                                   | Command                                                       |
| ---- | --------------------------------------------------------------------------------------- | ------------------------------------------------------------- |
| T1   | Fast local behavior using temporary paths and injected process or network collaborators | `make test-fast`                                              |
| T2   | Real local processes, Git, or repository-wide policy canaries                           | `make test-slow`, `make test-quality`                         |
| T3   | Docker integration, security, and performance                                           | `make test-docker`, `make security-gate`, `make perf-fixture` |

Use file-level markers from [pyproject.toml](../../../orchestrator/pyproject.toml). Every tier gets a temporary HOME and XDG directories. T1 guards also reject real child processes and network calls. Use the [repository gates](../../../README.md#repository-gates) to validate changes.

- [Writing tests](references/writing-tests.md) for placement, names, assertions, and fixtures.
- [Boundary tests](references/boundary-tests.md) for choosing between injected collaborators and real integration.
- [Flaky tests](references/flaky-tests.md) for isolating nondeterminism and keeping failures visible.
- [Suite maintenance](references/suite-maintenance.md) for selecting tiers and checking ownership.
- [Golden files](references/golden-files.md) for intentional changes to expected outputs.
