# Experiment definitions

- Author one schema_version=3 experiment.yaml under `<kind>/<runtime>__<subject>__<intent>/`.
- An arm is an agent release plus a workflow release: `agents[]` names registered agent releases
  (`lab/agents/<name>.yaml`) and `arms[]` pairs an agent with an optional `workflow: <ns>/<name>@N`
  (default `raidar/one-shot@2`; workflows live in `lab/workflows/<ns>/<name>/workflow.yaml`).
- Add variants as arms in the existing experiment.
  Create a new experiment only for a new question: different problems, baseline arm or analysis plan.
- Keep arms different only in their agent or workflow release.
- Reference only releases registered in `lab/releases.yaml`; edit a released agent, workflow or
  stage in place, update its existing `@N` digest in `lab/releases.yaml`, and relock/rerun affected
  experiments.
- Relock after changing an experiment, a referenced release or a problem pin; never hand-edit a lock.
