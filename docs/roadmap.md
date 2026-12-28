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
- **Scoring & analysis:** `correctness@10`, `code-quality@9`, `resource-usage@8`, `verification-effort@1` (with offline pre-fix grading), `definition-coverage@6`, `test-coverage@6`, Wilson 95% CIs for single-arm binary proportions, exact McNemar / exact sign-flip tests, pre-registered TOST equivalence (`equivalent` verdict), solvable-set primary outcomes, checkpoint discrimination readings (10%–90%), and pre-registered `analysis.max_exclusion_difference` per-arm attrition checks.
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

1. **Same-agent workflow A/Bs already run mechanically today (`varies: []`).** What actually blocks _citable_ workflow A/B verdicts is **not** `varies` or Docker image layering — it is (a) missing equivalence testing (TOST) + lab controls (Phase 9), (b) unclassified provider failures and dual validity paths (Phase 6), and (c) having a real workflow lever to test (`raidar/test-evidence`, Phase 10a).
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

### Workstream 1 — Hygiene & Ledger Reconciliation (Complete — No LLM spend, no RT7 impact)

- [x] **Close `umask 022;` test gap:** Stopped stripping `"umask 022; "` in unit fakes (`orchestrator/tests/test_trial_provisioning.py`, `test_trial_provision_outcomes.py`), asserted the prefix explicitly, and added a `security-gate` Docker check asserting provisioned trees in `engine/trial/provision.py` have `(mode & 0o002) == 0`.
- [x] **Reconcile tracked ledger records & stale citations:**
  - Updated [lab/ledger/remedies/M-001.md](../lab/ledger/remedies/M-001.md) (`home` → `raidar/test-evidence@1`, contrast against `raidar/verify` with no coverage minimum) and relaxed `RemedyRecord.home` to accept `<ns>/<name>@<N>`.
  - Transitioned [lab/ledger/faults/FCR-004.md](../lab/ledger/faults/FCR-004.md) to `targeted` (`declared-wheels/1`, awaiting live trial verification), regenerated `lab/ledger/README.md`, and refreshed all stale `docs/reboot/*` and `split-design.md` citations to `raidar@c673718f:...`.

### Workstream 2 — Statistical Core & Phase 9 Controls (Complete — No LLM spend, no RT7 impact)

_Pulled forward from original Phases 8 & 9 to unblock citable workflow verdicts:_

- [x] **Wilson 95% confidence intervals** for independent per-trial single-arm binary proportions (`stats.py`, `curves.py`, `ranking.py`).
- [x] **Equivalence testing (TOST) + `equivalent` verdict:** Pre-registered per-metric `equivalence_margins` in `AnalysisSpec` (`design/experiment/schema.py`, CLI `--equivalence-margin`), Newcombe-Wilson paired CI for binary outcomes and paired Student-t (with `SE == 0` guard) for continuous/aggregate outcomes (`stats.py`, `effects.py`), rendering `equivalent` in `markdown.py` and `review-surface`.
- [x] **Discrimination reading:** Per-problem solvable-set checkpoint solve-rate share strictly between 10% and 90% (`curves.py`, `report.py`, `markdown.py`), flagging ceiling/wall problems and suppressing `<5` trials as underpowered.
- [x] **Control experiment definitions:** Authored and registered `lab/workflows/raidar/degraded-control/` (`raidar/degraded-control@1`) and locked Phase 9 A/A (`lab/experiments/ab-test/python__circuit_eval-cp1__phase9-aa-control/`, 5 attempts) and degraded control (`lab/experiments/ab-test/python__circuit_eval-cp1__phase9-degraded-control/`, 10 attempts, `min_pairs: 6` so exact McNemar/sign-flip can reach `p ≤ 0.05`) specs with pre-registered `primary_outcome: solve_rate`, `max_exclusion_difference: 0.2`, and TOST `equivalence_margins` (`solve_rate: 0.25`, `correctness: 0.15`).
- [x] **Range audit helper:** Added `problem_range_audit` / `render_range_audit_markdown` (`curves.py`), `raidar range-audit` (`cli/analyze.py`), and `make problem-range-audit` to aggregate per-problem 10%–90% discriminating operating-range status across stored `analysis.json` reports; verified on real WS5 Phase 9 reports (`scb/circuit_eval.checkpoint_1@38d627ecf668` → `discriminating`, 2/4 observations in range).

### Workstream 3 — Health Unification (Complete — No LLM spend, no RT7 impact)

- [x] **Explicit `not_applicable` health status:** Added `not_applicable` to `HealthStatus` (`engine/health/model.py`), emitted it in `engine/health/evidence.py`, `check_p8`, and `check_h_provider`, and widened `raidar health` output.
- [x] **Sole validity producer:** Folded `collect.py`'s 9 `ExecutionValidity` checks into `engine/health/base.py` (`E1`–`E9`, projected via `validity_from_health` while keeping `lab_checks` for `evaluation/review/projection/gates.py` and `runner_exception`/`target_reachable`/`health_audit` fallback); broke the `TargetGuard.review` ↔ `check_h_target` cycle via `raidar-target-reap.json`.
- [x] **Unified `L` limit registry, wired `host_window` calls, & `P6`:** Unified `HOST_LIMITS` and `PHASE_LIMITS` (`limit.agent`, `limit.agent_setup`, `limit.verifier`, `limit.idle`) in `contract/activity.py` (preserving `job.json["effective_limits"]` keys), wired the missing `host_window` calls (`idle.install`, `idle.tool`, `idle.gate`) in `subject/primitive/{install,site,gate}.py`, and added `P6` over `raidar-secret-isolation.json` (wired into `health_isolation`).
- [x] **Structured provider-failure classification (no retry):** Added `provider_failure(turn_dir)` across `NativeAgent`, `codex_audit.py` (with recovered-reconnect guard), `claude_audit.py` (excluding agent outcomes `error_max_turns` / `error_max_budget_usd` / context limits), `WorkflowRunner` (short-circuiting on dead provider), `collect.py`, and `H-provider` health check / fault candidates.
- [x] **Retired `process-compliance@12`:** Deleted `scoring/process_checks/`, kept `evaluation/analysis/manipulation.py` backed by `verification-effort@1` (`gate_clean_at_step_end`), moved the v1 Jev shadow manifest fixture into tests, and updated/relocked the 6 `lab/experiments/smoke/python__forge__*/` specs.

### Workstream 4 — `raidar/test-evidence` Stage Package (Complete — No LLM spend, no RT7 impact)

- [x] **Added optional `fixtures/<case>/base/` support to `stage_check.py`** so gate fixtures can prepare on a populated `base` commit and seal on modified `state/` files with zero `raidar-contract` changes.
- [x] **Authored `lab/stages/raidar/test-evidence/`** as a pure `stage/1` package (`requires: {gate: gate/1}`, using existing root-owned `base` in `RAIDAR_STAGE_CONTEXT`, zero stage types in `orchestrator/src`):
  - Ported changed-line coverage (`changed-lines`, running `coverage run -m pytest` in `$TMPDIR` with short-circuit when zero production lines changed and pragma/exclusion-evasion checks) and hollow-test refusal (`hollow-tests`) from FXL `ac5db0f`.
  - Added 7 deterministic passing/refusing fixtures, locked Linux 3.12 wheels (`coverage==7.13.4`, `pytest==9.1.1`), registered `raidar/test-evidence@1` in `lab/releases.yaml`, and passed `make stage-check NAME=raidar/test-evidence TARGET=mbp` (installed-tree evidence tracked in `lab/stage-checks/`).
- [x] **Authored comparison workflow** `lab/workflows/raidar/one-shot-verify-test-evidence/` (`raidar/one-shot-verify-test-evidence@1`) composing `raidar/verify@1` + `raidar/test-evidence@1` so `raidar/verify` remains the clean control (per M-001).

### Workstream 5 — Real-Model Smokes & Lab Controls (Complete on `mbp`, `codex@3` `gpt-6-luna` `low`)

_Verified on `mbp` after Workstreams 1–4 landed (`make perf-gate TARGET=mbp` also passed strictly at concurrency 1 and 3):_

- [x] **Re-verified AT1 & AT2 smokes** (`ws5-at1`, `ws5-at2`, plus admission smokes `ws5-oneshot-smoke*` and `ws5-degraded-smoke*`): all valid with 0 health violations (confirming post-WS3 `E1`–`E9`, `P6`, `H-provider`, `not_applicable`, `uv==0.13.7`, and `umask 022`) and `verification-effort@1` offline pre-fix grading verified on AT1 (`35/36 → 36/36`, `+0.0278` correctness delta).
- [x] **Ran Phase 9 A/A and degraded controls** (Codex `gpt-6-luna` `low`, 0 health violations across all 30 control trials):
  - **A/A control (`ws5-aa-01`, 10/10 valid):** primary `solve_rate` `inconclusive` (Δ `-0.2`, exact McNemar `p=1`), `correctness` **`equivalent`** (Δ `-0.0056`, TOST within `±0.15`) — zero false positives.
  - **Degraded control (`ws5-degraded-02`, 20/20 valid, 10 attempts):** primary `solve_rate` **`worse`** (baseline `6/10` vs degraded `0/10`, Δ `-0.6`, exact McNemar `p=0.03125 ≤ 0.05`) and `correctness` **`worse`** (Δ `-0.9444`, exact sign-flip `p=0.00195`).
- [x] **Milestone unlocked:** Citable Codex workflow A/B experiments (e.g., `raidar/one-shot` vs `raidar/one-shot-verify` vs `raidar/one-shot-verify-test-evidence`).

### Workstream 6 — External-Dependency & Batched RT7 Items

- [x] **`mocked_http` / `datagate` varying hidden tests diagnosed:** Confirmed `mocked_http`'s sole varying test is `checkpoint_5::test_delete_fs_only_key_returns_404` (1/5 negative repeat on `checkpoint_8`, already excluded from `solvable` across checkpoints 5–8; `checkpoint_7` excluded for `no_new_scoreable_tests`; `checkpoint_1` also has 2 `spec_determinacy` sensitivities needing errata review before measured runs) and `datagate`'s is `checkpoint_6::TestCore::test_allowlist_blocks_upload_export` (1/5 positive repeat on cp6–cp7, already excluded from `solvable` and flagged `neutral_error_text`-sensitive).
- [ ] **Native SCB parity (`validated_partial` → `validated`) + batched `contract/uv.py` fix:**
  - Fix the external `slop-code-bench` runner interpreter-identity check (`collection.py:190-198`) on `mbp` (currently calls `session.exec(command="python -c ...")` with container-vs-host path assumptions).
  - Batch the `orchestrator/src/raidar/contract/uv.py` (`locked_uv()`) strict venv enforcement (removing silent fallback to `~/.local/bin/uv`) into that same single revalidation pass across all 9 problems (~6 hours, zero LLM spend) so RT7 is paid once.
- [ ] **Import `fxl/*` stages & workflows (Phase 10b):** Blocked externally — `/Users/adamjackson/Projects/work/factory-x-loops` currently contains no `stage.yaml` or `workflow.yaml` `stage/1` exports (`HEAD` `1db2a4e`). Once exported, import via `make stage-import` / `make workflow-import`, run `make stage-check`, and re-register FXL iteration 2 (`FXL-E-011`, `FXL-Q-009`) with new locks, TOST margins, and `max_exclusion_difference`.
- [ ] **Enable Claude Code arms (when needed for cross-harness comparisons):** Provision `CLAUDE_CODE_OAUTH_TOKEN` in Infisical + credits, raise `lab/agents/claude-code.yaml` `isolation_proof` from `partial` to `full`, and run cross-harness robustness checks.
- [ ] **Judge calibration (only if citing judge/coverage quality claims):** Validate `definition-coverage` / `test-coverage` against held-out independent blind labels (arm- and verdict-blind) with pre-registered agreement thresholds before promoting coverage readings from diagnostic to citable claims.

---

## 4. Post-Reboot Feature Roadmap (Later / Deferred)

Ideas and capabilities intentionally deferred until the core workflow-comparison loop is proven in use:

| Area                                       | Scope & Trigger to Revisit                                                                                                                                                                                                                                                        |
| ------------------------------------------ | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Isolated sessions (`stage/2`)**          | Raidar-owned `isolated-session/1` primitive (e.g. independent review stage) once context, workspace, budget, accounting, provenance, and failure semantics are specified and a registered question requires it.                                                                   |
| **Opaque (black-box) arms**                | Complete-system benchmarking of pinned external systems inside the trial container (external deadline, hidden grading, `not_applicable` primitive health, never pooled with composed arms).                                                                                       |
| **Additional runtime packs**               | Node/TS, Go, Rust, Java, .NET — each supplying all 6 capabilities in [lab/environments/README.md](../lab/environments/README.md) plus a language verify stage package.                                                                                                            |
| **Cloud sandbox targets**                  | Harbor cloud environments (`daytona`, `modal`, `HarborEnvSandbox`) keeping hidden tests and grading on owned hosts by default.                                                                                                                                                    |
| **Interactive mode evaluation**            | Driving interactive TUI/plan-mode/clarification/approval workflows via a deterministic fixed-response PTY/tmux controller first (recording transcripts under `/logs/agent/`; deferring model-powered user simulators to an explicit experiment dimension).                        |
| **Stage-package ecosystem**                | Agent skill generator for tier 2/3 packages; remote package transports (git/OCI) & cryptographic signing; separate OS user for stage calls (isolating `CODEX_HOME/auth.json`); simultaneous multi-version package resolution.                                                     |
| **`research-loop` experiment kind**        | Automated fault-analysis → remedy proposal → candidate A/B confirmation loop (`kind: research-loop` is reserved in schema).                                                                                                                                                       |
| **Jev un-parking & calibration**           | Dormant since 2026-10-04 (`off`). Revisit only for a measure that cannot be made deterministic, with ≥30 blind labels (≥5 minority), frozen threshold, and wiring `scoring/judge/gating.py` into production analysis.                                                             |
| **Additional agent adapters & SDKs**       | E.g. `opencode` for same-model cross-harness robustness, or SDK-based drivers (subject to CLI-vs-SDK equivalence proof and adding `driver` to `varies`).                                                                                                                          |
| **Per-agent Docker image targets**         | Revisit splitting `lab/environments/python/image/Dockerfile` into `base-toolchain` + per-agent targets only at ≥4 harnesses; keep `install/1` owning stage tools.                                                                                                                 |
| **Append-only JSONL ledger**               | Migrate `lab/ledger/` from Markdown to append-only JSONL (with run availability, excerpts, and FXL journal history import) once experiment volume outgrows Markdown files.                                                                                                        |
| **Legacy test-integrity waiver burn-down** | Burn down the 125 waivers in [scripts/checks/test-integrity-exceptions.json](../scripts/checks/test-integrity-exceptions.json) (96 `TEST.no-self-mocking`, 21 `TEST.no-test-hooks`, plus evaluating whether the 8 `TEST.no-evasion` host skips should become readiness failures). |
| **Perf budget scaling & re-baseline**      | Add size-scaling term (`a + b·MB`) for `artifact_collection` / `snapshot_transfer` / `step_archive_gap` on realistic `/app` trees, and re-baseline scorer orchestration with real scorers.                                                                                        |
| **Upstream SCB issue filing**              | Optionally file the 25 unspecified `forge` assertions (documented in `lab/problems/registry/scb/forge/38d627ecf668.errata.yaml`) and `mocked_http` findings with `gabeorlanski/scb-problems`.                                                                                     |
