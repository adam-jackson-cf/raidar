# Raidar Implementation & Roadmap

**Objective:** Test whether a coding agent plus a workflow does better than another, on the same fixed problems — reproducibly, cleanly, and with honest statistical verdicts.

This document is the single source of truth for Raidar's binding architectural boundaries, remaining workflow-reboot implementation work, and post-reboot roadmap. Human operational guides live under [docs/references/](references/experiment-workflow.md), stage-package and runtime-pack contracts live in [lab/stages/README.md](../lab/stages/README.md) and [lab/environments/README.md](../lab/environments/README.md), and the verification feature map lives under [docs/features/](features/README.md).

---

## 1. Current State & Binding Boundaries

### Completed Baseline

The Harbor-kernel reboot, Mechanics v1, repository structure reset, and **workflow-reboot Phases 0–5** are complete on `main`:

- **Portable contract:** `contract/` (`raidar-contract==2.0.0`, 63 shared conformance cases, zero orchestrator/Harbor imports).
- **Stage packages & primitives:** `stage/1` packages under `lab/stages/raidar/{define,verify,docs-check}/` running on Raidar-owned primitives (`frame/1`, `install/1`, `setup/1`, `gate/1`, `stop/1`, `outputs/1`, `acceptance-reply/1`, `jev-judge/1`) with canary attribution, bounded replay, and tracked `lab/stage-checks/` evidence.
- **Shipped workflows:** schema-2 workflows under `lab/workflows/raidar/{one-shot,one-shot-verify,define-build-verify,docs-fix-smoke}/`, plus `make stage-import` / `make workflow-import` (`lab/imports.yaml`).
- **Agents & problems:** `codex` and `claude-code` native adapters; `uv==0.13.7` locked toolchain; 9 SCB problems imported and validated (`validated_partial`, pending external SCB native parity) with `declared-wheels/1` dependency pinning and `checkpoints: k` binding.
- **Scoring & analysis:** `correctness@10`, `code-quality@9`, `resource-usage@8`, `verification-effort@1` (with offline pre-fix grading), `definition-coverage@6`, `test-coverage@6`, exact McNemar / exact sign-flip tests, solvable-set primary outcomes, and pre-registered `analysis.max_exclusion_difference` per-arm attrition checks.
- **Quality gates:** Ruff, strict mypy, import-linter, analyzer-scope, structure/ownership, test-integrity, feature-map, dependency-audit, tiered pre-commit/CI gates, and 99%+ line/branch coverage floors.

### Binding Architectural Rules

- **Stages stay data packages:** Stages live under `lab/stages/<ns>/<name>/` on Raidar-owned primitives; never add a stage type in `orchestrator/src`.
- **Namespace ownership:** `raidar/*` stages and workflows are baselines and controls (changed only for contract cutovers, recorded `tool_bug` fixes, or port parity). External methods are imported byte-identical under their own namespace (e.g. `fxl/*`) via `make stage-import` / `make workflow-import`.
- **Contract governance:** `raidar-contract` stays in `contract/`. Clarifications that leave acceptance, behaviour, and digests unchanged take a PATCH bump; changes to manifest keys, call protocol, context, digests, or refusals require a MAJOR contract cutover (`stage/2`) migrating all active in-tree and imported packages together with no dual-contract runtime.
- **In-place releases:** `lab/releases.yaml` maps `ns/name@N` (or `name@N` for agents) to its current digest; edits update the existing `@N` digest in place, followed by relocking and fresh runs.
- **Lab comparison rules:** Same-agent workflow A/Bs use `varies: []` and hold agent, model, reasoning, adapter, executor, problem, toolchain, budget, and hidden grader fixed. Every comparative experiment pre-registers its primary outcome, `analysis.max_exclusion_difference`, and (once implemented) equivalence margin `δ`.
- **Accepted performance budgets:** Owned in code at [orchestrator/src/raidar/engine/perf/budgets.py](../orchestrator/src/raidar/engine/perf/budgets.py) (`N1` reference and `mbp` target sets). Never rebaseline budgets to make a failing check pass; budget changes require an explicit owner decision.

---

## 2. Validation Notes on the Remaining Reboot Plan

Reviewing the original post-Phase-5 plan (Phases 6–10 plus open operational items) against `HEAD` and Raidar's core objective surfaced four key adjustments that shape the revised plan below:

1. **Same-agent workflow A/Bs already run mechanically today (`varies: []`).** What actually blocks *citable* workflow A/B verdicts is **not** `varies` or Docker image layering — it is (a) missing equivalence testing (TOST) + lab controls (Phase 9), (b) unclassified provider failures and dual validity paths (Phase 6), and (c) having a real workflow lever to test (`raidar/test-evidence`, Phase 10a).
2. **Pull Phase 9's statistical core and Phase 8's Wilson 95% CIs forward ahead of everything else.** Pure stdlib/Python work with zero LLM spend and zero RT7 impact; directly unlocks citable A/B verdicts once controls run.
3. **Avoid an unplanned 6-hour RT7 problem revalidation on `contract/uv.py`.** `grading/resolver.py` imports `locked_uv` from `raidar.contract.uv`, so editing `contract/uv.py` changes `grader_implementation_sha256` and invalidates all 9 problem pins. Batch that fix into the next planned revalidation (Workstream 6), rather than triggering an isolated revalidation now.
4. **Drop or defer low-ROI / obsoleted ceremony from original Phases 7 & 8:**
   - **Drop the Phase 8 ceremonial `@1` version reset** — obsoleted by in-place `@N` digest updates (`5c4d9324`) and dropped execution-identity tracking (`759491f6`); fights `releases-check` for purely cosmetic version numbers.
   - **Defer the Phase 8 Markdown → JSONL ledger rewrite** — `lab/ledger/` holds 4 faults and 1 remedy and already accepts `FXL-*` IDs; keep Markdown until experiment volume warrants an append-only event store.
   - **Defer the Phase 7 3-layer Docker image split** — with only 2 agents (`codex`, `claude-code`) and fast runtime `install/1` already installing stage tools from host wheel caches, baking agent × stage-set Docker layers fights Harbor's single-image model and multiplies `stage-check` matrices with no scientific gain. Revisit per-agent multi-target images only at ≥4 harnesses (keeping `install/1` owning stage tools).
   - **Defer Phase 7 warm-start micro-profiling, dead `varies` enum values (`driver`/`executor`), and SDK adapter assessment** — `make perf-gate TARGET=mbp` already passes every budget, and neither a second driver nor an opaque executor exists yet.

---

## 3. Active Implementation Plan — Completing the Workflow Reboot

Ordered by impact on citable workflow comparisons and dependency safety.

### Workstream 1 — Hygiene & Ledger Reconciliation (No LLM spend, no RT7 impact)

- [ ] **Close `umask 022;` test gap:** Stop stripping `"umask 022; "` in unit fakes (`orchestrator/tests/test_trial_provisioning.py`, `test_trial_provision_outcomes.py`), assert the prefix explicitly, and add a `security-gate` Docker check asserting provisioned trees in `engine/trial/provision.py` have `(mode & 0o002) == 0`.
- [ ] **Reconcile tracked ledger records:**
  - Update [lab/ledger/remedies/M-001.md](../lab/ledger/remedies/M-001.md) (`home` → `raidar/test-evidence@1`, contrast against `raidar/verify` with no coverage minimum).
  - Reconcile [lab/ledger/faults/FCR-004.md](../lab/ledger/faults/FCR-004.md) (addressed by `declared-wheels/1`) once verified on a trial, and refresh stale `docs/reboot/` citation strings in `lab/ledger/` to archive/commit references.

### Workstream 2 — Statistical Core & Lab Control Specs (No LLM spend, no RT7 impact)

*Pulled forward from original Phases 8 & 9 to unblock citable workflow verdicts:*

- [ ] **Wilson 95% confidence intervals** for single-arm solve rates in `orchestrator/src/raidar/evaluation/analysis/stats.py` and report rendering.
- [ ] **Equivalence testing (TOST) + `equivalent` verdict:** Add pre-registered equivalence margin `δ` to `AnalysisSpec` (`design/experiment/schema.py`), compute TOST in `evaluation/analysis/stats.py` and `effects.py`, and render `equivalent` alongside `improved`, `worse`, `inconclusive`, and `insufficient` in `markdown.py`.
- [ ] **Discrimination reading:** Report per-problem/per-agent share of checkpoints strictly between 10% and 90% solve rate in `evaluation/analysis/report.py` and `markdown.py`, flagging ceiling and wall problems.
- [ ] **Range audit helper:** Compute observed solvable-set solve-rate range and variance from stored validation/job oracle records so experiment `attempts` and margins are sized from evidence.
- [ ] **Control experiment definitions:** Add `lab/workflows/raidar/degraded-control/` (deliberately degraded build prompt) and locked A/A control + degraded control `ab-test` specs on clean problems (excluding `mocked_http`/`datagate` until Workstream 6).

### Workstream 3 — Health Unification (Streamlined Phase 6; No LLM spend, no RT7 impact)

- [ ] **Explicit `not_applicable` health status:** Add `not_applicable` to `HealthStatus` (`engine/health/model.py`) and emit it in `engine/health/evidence.py` for un-locked primitives instead of `pass` with `"not applicable: ..."` detail.
- [ ] **Sole validity producer:** Fold `engine/trial/collect.py`'s 9 `ExecutionValidity` checks into `engine/health/audit.py` so `health.json` is the single validity producer and `ExecutionValidity` is a pure projection of `HealthReport` (review-surface consumes only `run.valid` / `validity_rate`, so UI contracts stay intact).
- [ ] **Unified `L` limit registry & `P6`:** Unify `HOST_LIMITS` (`contract/activity.py`) with `agent_s`, `agent_setup_s`, `verifier_s`, and `idle_s` so every kill/timeout cites a registered limit ID; add `P6` over `RunScopedDockerEnvironment._sandbox_env_names` to verify no secret/proxy var names enter sandbox records.
- [ ] **Structured provider-failure classification (no retry):** Add a narrow `provider_failure(turn_dir)` hook on the native agent protocol (`subject/agent/protocol.py`, `codex_audit.py`, `claude_audit.py`) parsing structured error envelopes (`type == "error"` / `is_error` with HTTP/auth/quota/rate-limit codes) alongside Harbor step exceptions, backed by captured failure fixtures. Classify as infrastructure failure (excluded within the 20% cap + per-arm exclusion-difference bound), never as a silent score `0`.
- [ ] **Retire `process-compliance@12` scorer into health readings:**
  - Decide whether `evaluation/analysis/manipulation.py` drops `tests_run_before_finish` / `plan_written` (keeping `verification-effort`'s `gate_clean_at_step_end`) or reads them from health readings.
  - Move process-check metrics into health readings, delete `scoring/process_checks/` and its registry entries, and update/relock the 6 `lab/experiments/smoke/python__forge__*/` specs in the same cutover.
- *(Note: per-arm exclusion reporting and `max_exclusion_difference` refusal are already implemented; avoid cosmetic W3–W10 → G/S check-ID churn unless adding missing coverage such as G bypass/protected-path integrity checks.)*

### Workstream 4 — `raidar/test-evidence` Stage Package (Phase 10a; No LLM spend, no RT7 impact)

- [ ] **Author `lab/stages/raidar/test-evidence/`** as a pure `stage/1` package (`requires: {gate: gate/1}`, using existing root-owned `base` in `RAIDAR_STAGE_CONTEXT`, zero `orchestrator/src` or `raidar-contract` changes):
  - Port changed-line coverage (`changed-lines`) and hollow-test refusal (`hollow-tests`) from FXL `ac5db0f`.
  - Provide deterministic passing/refusing fixtures, register in `lab/releases.yaml`, and pass `make stage-check NAME=raidar/test-evidence TARGET=mbp`.
  - Watch the 300 s per-check `stage/1` cap when running coverage pytest after `raidar/verify`.
- [ ] **Author comparison workflow** composing `raidar/verify` + `raidar/test-evidence` so `verify` remains the clean control (per M-001).

### Workstream 5 — Real-Model Smokes & Lab Controls (Gated on Owner Approval & Provider Spend)

*Run on `mbp` only after Workstreams 1–4 land and owner approves model spend:*

- [ ] **Re-verify AT1 & AT2 smokes** (`phase5-at1`, `phase5-at2`) — and AT-N1 (`python__onboarding__need-one`) if desired — confirming post-Workstream-3 health and `uv==0.13.7` / `umask 022` primitives.
- [ ] **Run Phase 9 A/A and degraded controls** (Codex `gpt-6-luna`):
  - A/A control must report `equivalent` or `inconclusive` (never `improved` or `worse`).
  - Degraded control must report `worse`.
- [ ] **Milestone unlocked:** Citable Codex workflow A/B experiments (e.g., `raidar/one-shot` vs `raidar/one-shot-verify` vs `verify + test-evidence`).

### Workstream 6 — External-Dependency & Batched RT7 Items

- [ ] **`mocked_http` varying hidden test:** Investigate the varying test across checkpoints 3–6 and 8 before any measured experiment binds `mocked_http` or `datagate`.
- [ ] **Native SCB parity (`validated_partial` → `validated`) + batched `contract/uv.py` fix:**
  - Fix the external `slop-code-bench` runner interpreter-identity check (`collection.py:190-198`) on `mbp`.
  - Batch the `orchestrator/src/raidar/contract/uv.py` (`locked_uv()`) strict venv enforcement (removing silent fallback to `~/.local/bin/uv`) into that same single revalidation pass across all 9 problems so RT7 is paid once.
- [ ] **Import `fxl/*` stages & workflows (Phase 10b):** Once `factory-x-loops` exports `stage/1` packages (list rule, golden/example probes), import via `make stage-import` / `make workflow-import`, run `make stage-check`, and re-register FXL iteration 2 (`FXL-E-011`, `FXL-Q-009`) with new locks, TOST margins, and `max_exclusion_difference`.
- [ ] **Enable Claude Code arms (when needed for cross-harness comparisons):** Provision `CLAUDE_CODE_OAUTH_TOKEN` in Infisical + credits, raise `lab/agents/claude-code.yaml` `isolation_proof` from `partial` to `full`, and run cross-harness robustness checks.
- [ ] **Judge calibration (only if citing judge/coverage quality claims):** Validate `definition-coverage` / `test-coverage` against held-out independent blind labels (arm- and verdict-blind) with pre-registered agreement thresholds before promoting coverage readings from diagnostic to citable claims.

---

## 4. Post-Reboot Feature Roadmap (Later / Deferred)

Ideas and capabilities intentionally deferred until the core workflow-comparison loop is proven in use:

| Area | Scope & Trigger to Revisit |
|---|---|
| **Isolated sessions (`stage/2`)** | Raidar-owned `isolated-session/1` primitive (e.g. independent review stage) once context, workspace, budget, accounting, provenance, and failure semantics are specified and a registered question requires it. |
| **Opaque (black-box) arms** | Complete-system benchmarking of pinned external systems inside the trial container (external deadline, hidden grading, `not_applicable` primitive health, never pooled with composed arms). |
| **Additional runtime packs** | Node/TS, Go, Rust, Java, .NET — each supplying all 6 capabilities in [lab/environments/README.md](../lab/environments/README.md) plus a language verify stage package. |
| **Cloud sandbox targets** | Harbor cloud environments (`daytona`, `modal`, `HarborEnvSandbox`) keeping hidden tests and grading on owned hosts by default. |
| **Interactive mode evaluation** | Driving interactive TUI/plan-mode/clarification/approval workflows via a deterministic fixed-response PTY/tmux controller first (recording transcripts under `/logs/agent/`; deferring model-powered user simulators to an explicit experiment dimension). |
| **Stage-package ecosystem** | Agent skill generator for tier 2/3 packages; remote package transports (git/OCI) & cryptographic signing; separate OS user for stage calls (isolating `CODEX_HOME/auth.json`); simultaneous multi-version package resolution. |
| **`research-loop` experiment kind** | Automated fault-analysis → remedy proposal → candidate A/B confirmation loop (`kind: research-loop` is reserved in schema). |
| **Jev un-parking & calibration** | Dormant since 2026-10-04 (`off`). Revisit only for a measure that cannot be made deterministic, with ≥30 blind labels (≥5 minority), frozen threshold, and wiring `scoring/judge/gating.py` into production analysis. |
| **Additional agent adapters & SDKs** | E.g. `opencode` for same-model cross-harness robustness, or SDK-based drivers (subject to CLI-vs-SDK equivalence proof and adding `driver` to `varies`). |
| **Per-agent Docker image targets** | Revisit splitting `lab/environments/python/image/Dockerfile` into `base-toolchain` + per-agent targets only at ≥4 harnesses; keep `install/1` owning stage tools. |
| **Append-only JSONL ledger** | Migrate `lab/ledger/` from Markdown to append-only JSONL (with run availability, excerpts, and FXL journal history import) once experiment volume outgrows Markdown files. |
| **Legacy test-integrity waiver burn-down** | Burn down the 128 legacy waivers in [scripts/checks/test-integrity-exceptions.json](../scripts/checks/test-integrity-exceptions.json) (97 `TEST.no-self-mocking`, 12 legacy `TEST.no-test-hooks`, plus evaluating whether the 8 `TEST.no-evasion` host skips should become readiness failures). |
| **Perf budget scaling & re-baseline** | Add size-scaling term (`a + b·MB`) for `artifact_collection` / `snapshot_transfer` / `step_archive_gap` on realistic `/app` trees, and re-baseline scorer orchestration with real scorers. |
| **Upstream SCB issue filing** | Optionally file the 25 unspecified `forge` assertions (documented in `lab/problems/registry/scb/forge/38d627ecf668.errata.yaml`) and `mocked_http` findings with `gabeorlanski/scb-problems`. |
