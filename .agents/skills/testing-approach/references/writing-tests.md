# Writing tests

- Extend the existing behavior owner's file when it covers the scenario. Give a distinct responsibility its own file with behavior-specific test names.
- Exercise the normal entry point, arrange realistic inputs, and assert the observable result and relevant persisted evidence. Include refusal or recovery cases when the contract specifies them.
- Use `tmp_path` for files and the closest existing support module for reusable builders. Keep scenario-specific setup with the scenario.
- Check a new regression against the faulty behavior before running its owning tier. Keep fixture scope narrow so failures identify the behavior that broke.
