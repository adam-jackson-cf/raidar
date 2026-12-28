# Scoring

- A scorer implementation change, including its imports, requires relocking every tracked experiment.
  Semantic changes to `framework/metrics.py` do too.
- Keep scorers offline: write Assessments outside the job and never rerun agents.
- Use `verification-effort@1` for host-written `gate/1` manipulation checks and fix-round effort.
