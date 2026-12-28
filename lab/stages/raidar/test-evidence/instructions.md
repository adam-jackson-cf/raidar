## Test-evidence gate rules

The repository's pre-commit hook and post-turn seal run these blocking checks over every
Python file added or changed since the checkpoint base commit:

- `hollow-tests` (blocking): refuses newly added or changed tests with no assertion,
  constant/literal/existence-only assertions, swallowed assertions, delegating-only tests,
  unconditional skips/xfails, or pytest runner hooks.
- `changed-lines` (blocking, coverage==7.13.4, pytest==9.1.1): runs pytest under coverage in a
  temporary directory and refuses any added or modified production statement that no test
  executed, as well as coverage-pragma or exclusion evasions.
