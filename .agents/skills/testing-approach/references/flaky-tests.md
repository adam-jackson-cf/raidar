# Flaky tests

- Reproduce the isolated test and then its containing tier. Record the selection, environment differences, failure output, and seed where applicable.
- Check for shared paths, order dependencies, inherited configuration, and races. Use readiness signals with bounded waits and make each test own its temporary state.
- Make randomized cases replayable with a fixed seed or a reported reproducer. Preserve the original failing scenario when narrowing the case.
- Run the affected tier repeatedly after the fix. Keep failures visible while investigating and follow the repository test-integrity policy for any waiver.
