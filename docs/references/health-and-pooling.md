# Health and pooling

Operational evidence for deciding whether trials count and jobs can be compared.

| Does                                                                      | Does not                                                                                                           |
| ------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------ |
| **Checks:** trial validity, comparable provenance and retained integrity. | turn an operational smoke into effectiveness evidence.<br/>make a real-job performance warning a validity verdict. |

## 1 · Keep the gates separate

_Admission, validity, comparability and overhead are independent decisions._

```mermaid
flowchart LR
T[("<b>Executed trial</b>")]:::store --> V{"<b>Trial valid?</b>"}:::det
  V -->|No| X["<b>Exclude invalid trial</b><br/>Keep diagnostic evidence"]:::block
  V -->|Yes| P{"<b>Pool compatible?</b>"}:::det
  P -->|No| R["<b>Refuse pool</b><br/>Only named lifts allowed"]:::block
  P -->|Yes| A["<b>Analyze</b><br/>Not itself an effect claim"]:::gate
  classDef det fill:#d0f0ea,stroke:#16796b,color:#18202b
  classDef gate fill:#dcefd3,stroke:#467b32,color:#18202b
  classDef block fill:#ffdddd,stroke:#b73d42,color:#18202b
  classDef store fill:#e6e9ee,stroke:#687382,color:#18202b
```

| Check                | What it establishes                                            | What failure means                                                          |
| -------------------- | -------------------------------------------------------------- | --------------------------------------------------------------------------- |
| Trial health         | Retained records support valid execution and grading.          | Validity violations exclude a trial; missing evidence is not a pass.        |
| Pooling              | Provenance, immutable identities and parity permit comparison. | Blocks analysis of incompatible jobs; some named differences can be lifted. |
| Real-job performance | Observed overhead against accepted target budgets.             | Advisory warnings; strict mode makes breaches fail.                         |

Smoke admission is a separate pre-execution gate: see [experiment workflow](experiment-workflow.md#3--pass-admission).

## 2 · Read health before scores

_Missing evidence is unmeasured unless a required primitive obligation makes it a validity violation._

```mermaid
flowchart LR
E["<b>Required evidence or integrity</b><br/>Missing record or tamper"]:::det -->|Validity violation| I["<b>Invalid trial</b><br/>Exclude"]:::block
  D["<b>Dependency or hook readings</b><br/>D1-D2, W5 hook-log,<br/>hook_log findings"]:::store -->|Never validity| F["<b>Diagnostic finding</b><br/>Not an exclusion"]:::warn
  A["<b>Idle kill or gate refusal</b><br/>Required evidence complete"]:::det -->|Retain and grade| F
  classDef det fill:#d0f0ea,stroke:#16796b,color:#18202b
  classDef block fill:#ffdddd,stroke:#b73d42,color:#18202b
  classDef warn fill:#fff0b8,stroke:#8b6b00,color:#18202b
  classDef store fill:#e6e9ee,stroke:#687382,color:#18202b
```

- **Audit:** `make health JOB=…` recomputes `health.json` from host evidence; each check carries `pass`, `violation` or `unmeasured`.
- **Applicability:** workflow and judge checks follow locked primitive obligations, not stage names; required missing, malformed or inconsistent artifacts fail closed. Legitimate refusal, closed stop and deadline cuts remain valid when their owed evidence is complete.
- **Integrity vs. diagnostics:** independent integrity failures can invalidate a trial; dependency warnings (`D1`/`D2`) and agent-writable hook-log findings are diagnostic readings only.
- **Liveness:** `idle_killed` is graded like an agent timeout and remains a valid outcome; `kill_failed` is a violation.
- **Faults:** inspect `<job>/fault-candidates.jsonl` as provisional evidence, then reconcile with [fault/remedy records](../../lab/ledger/README.md) rather than treating a candidate as an automatic verdict.

## 3 · Pool only comparable evidence

_The analysis checks provenance even when the requested pool contains one job._

- **Provenance:** multi-job pools compare mechanics epoch, runner and toolchain digests, dirty-runner state, pack and grader recipes, arm subject and effective limits in `job.json` and `plan.json`.
- **Never lift:** records-manifest tamper, package identities, primitive code, capability declarations and per-problem parity cannot be overridden.
- **Capabilities:** all nine capability declarations must be complete and equal unless every experiment declares `varies: [harness]`; model and reasoning must still match unless separately declared varied.
- **Parity:** every valid trial of a problem must share image, seeded workspace, limits, network policy and agent-process identity, including user, `PATH` and `TMPDIR`.
- **Named lift:** `POOL_OVERRIDE=<field>` records an allowed refusal override in analysis (`mechanics_epoch`, `toolchain`, `execution_code`, `dirty_runner`, `pack_recipe`, `grader_recipe`, `subject`, `effective_limits`, `timing_cost`). Lifting `timing_cost` does not make cross-hardware timing/cost comparable; the report marks it non-comparable.
- **Old evidence:** jobs without a mechanics epoch are labelled `unmeasured`, not retroactively certified.

The [experiment workflow](experiment-workflow.md) owns analysis commands.

## 4 · Check overhead

_Real-job overhead reports are advisory unless run in strict mode._

- **Real job:** `make perf-check JOB=…` reports budget breaches, insufficient samples and missing phases; `PERF_STRICT=1` makes breaches fail. Malformed or empty input is an error, not a successful report.
- **Interpret:** compare phase p95 only with enough samples; cold-start/build tripwires use a single-sample maximum. Between-step budgets are `not_applicable` for one-checkpoint trials.
- **Contention:** inspect configured/peak concurrency and overlapping jobs before attributing a breach; reports split breached p95 samples by contention level.
- **Target budgets:** the recorded target selects its accepted budget set (unknown targets fall back to the N1 reference set), and jointly checked jobs must share a target.
