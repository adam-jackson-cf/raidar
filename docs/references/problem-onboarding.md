# Problem onboarding

A reference-based admission process that pins usable checkpoint tests before an experiment runs.

| Does                                                                                                                             | Does not                                                                                                                                          |
| -------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Admission:** import, validate and bind pinned SCB tasks.<br/>**Scoring basis:** retain repeat-stable reference-solvable cases. | **Meaning:** reference-solvable success is not specification compliance.<br/>**Repeatability:** no variation observed does not prove determinism. |

## 1 · Import to binding

_Commit generated problem pins and validation reports; keep materialized content outside tracked definitions._

```bash
make problem-list SOURCE=scb@38d627ecf668
make problem-import SOURCE=scb@38d627ecf668 PROBLEMS=dag_execution,log_query
make problem-validate PROBLEMS=dag_execution,log_query REPEATS=5 TARGET=mbp
make problem-list
make pack-build
```

- **Discovery:** `problem-info SOURCE=scb@<commit> PROBLEM=<ref>` inspects a candidate; without `SOURCE`, `problem-list` reports registered verdicts, solvable sizes and varying-case counts.
- **Records:** commit generated manifests, dependency locks and validation records under `lab/problems/registry/`; content stays under `var/`.
- **Task text:** retain pinned `checkpoint_N.md`, including its canary; substitute only entry-command and entry-file tokens. `instruction_sha256` hashes rendered text.

Use [the runtime-pack contract](../../lab/environments/README.md) for another runtime; Python is the supported runtime today.

## 2 · Select scoreable cases

_Validation excludes unusable checkpoints without discarding their usable neighbours._

```mermaid
flowchart LR
C["<b>Checkpoint</b>"]:::store --> G{"<b>Grade evidence?</b>"}:::det
  G -->|Yes| N{"<b>Stable new case?</b>"}:::det -->|Yes| S{"<b>Solvable set?</b>"}:::det
  G -->|No| I["<b>Infrastructure</b>"]:::block
  N -->|No| X["<b>Exclude checkpoint</b>"]:::block
  S -->|No| X
  S -->|Yes| A["<b>Use set</b>"]:::gate
  classDef det fill:#d0f0ea,stroke:#16796b,color:#18202b
  classDef gate fill:#dcefd3,stroke:#467b32,color:#18202b
  classDef block fill:#ffdddd,stroke:#b73d42,color:#18202b
  classDef store fill:#e6e9ee,stroke:#687382,color:#18202b
```

- **Solvable set:** cases passed by the checkpoint’s reference in every repeat, including regression cases; default `REPEATS=5`.
- **New evidence:** each checkpoint must add a previously uncollected test its own reference always passes; otherwise only that checkpoint is excluded as `no_new_scoreable_tests`.
- **Pooling:** byte-identical reference trees pool positive and negative repeats by test id; a varying case is removed wherever it appears.
- **Earlier reference:** the previous-reference comparison is a reading, not an exclusion; identical adjacent references are `not_informative`.

| Check             | Establishes                                                           | Does not establish                                                                 |
| ----------------- | --------------------------------------------------------------------- | ---------------------------------------------------------------------------------- |
| Reference repeats | “No variation observed in N runs” for this reference and environment. | A deterministic case; agent submissions are graded once.                           |
| Native parity     | Case-by-case agreement with SCB’s native runner when supplied.        | Full validation when parity did not run: missing checks yield `validated_partial`. |

For outcome interpretation and audit coverage, see [scoring](scoring.md#3--separate-outcome-from-headline).

## 3 · Pin dependencies

_Reference validation and agent grading use the same declared-wheels policy._

| Policy     | Bound / behaviour                                                                                                                    | Failure meaning                                                                                                  |
| ---------- | ------------------------------------------------------------------------------------------------------------------------------------ | ---------------------------------------------------------------------------------------------------------------- |
| Resolution | Python 3.12; PyPI only; wheels only; both `x86_64-manylinux_2_28` and `aarch64-manylinux_2_28`; UTC import cutoff.                   | Unresolvable reference set or architecture-version divergence excludes the problem as `dependency_unresolvable`. |
| Caps       | 200 packages; 1 GiB wheels; 120 seconds per attempt per declared set and architecture.                                               | One immediate identical timeout retry only; second timeout is `dependency_resolver_unavailable` infrastructure.  |
| Agent seed | Resolve only `test_dependencies`, never reference dependency sets; seeded project plus uv/pip enforce cutoff and wheels-only policy. | Reference packages must not hint at the solution.                                                                |
| Regrades   | Reinstall the recorded dependency lock, never resolve again.                                                                         | Resolver / PyPI outages are infrastructure, never an agent score.                                                |

<details>
<summary>Submission dependency refusals</summary>

- **Submission declarations:** reuse the pin when the declared package set matches; otherwise resolve under the pinned policy and caps. Unsupported declarations report `no-wheel`, `after-cutoff`, `unresolvable`, `direct-reference`, `unparseable` or `cap-exceeded`.
- **Dependency updates:** changed manifest dependency records must pass validation before relocking and rerunning affected experiments.

</details>

**D1 / D2:** `unprovided` and `undeclared_import` are descriptive readings, not trial invalidity; the import reading is heuristic. Analysis reports affected-step shares per arm.

## 4 · Keep grader pins current

_If a Raidar upgrade changes the grader and triggers `RT7`, re-validate affected problems, relock with `make experiment-lock`, and rerun._

> [!IMPORTANT]
> **RT7:** validation pins the grader image and implementation digest; lock-time and grading checks refuse mismatches. Never hand-edit problem pins or experiment locks.

- **Crash attribution:** a grading crash or timeout runs a starter canary in the same sandbox. A passing canary attributes the failure to the submission; a failed canary marks it as infrastructure.

## 5 · Bind the intended checkpoints

_Checkpoint scope belongs in the experiment lock's problem binding, not a late run-time filter._

```yaml
problems:
  - ref: scb/dag_execution@38d627ecf668
    checkpoints: 2
```

- **Prefix:** first `k` checkpoints form one task with a persistent workspace; Assessment and analysis follow the retained bound plan.
- **One-shot:** `scb/circuit_eval.checkpoint_1@38d627ecf668` binds one checkpoint alone.
- **Override:** `MAX_CHECKPOINTS` is smoke/dev-only; later planned checkpoints become `not_attempted`, not removed. Other kinds must bind their prefix.

Continue with the [experiment workflow](experiment-workflow.md); consult [scoring](scoring.md) for outcome interpretation.
