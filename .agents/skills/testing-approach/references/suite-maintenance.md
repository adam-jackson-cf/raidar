# Suite maintenance

- Use the smallest tier that proves the contract. Apply tier markers at file level and keep the owner and affected-seam mappings in `scripts/checks/repository-owners.json` aligned with test moves.
- Run `make test-hygiene-check` and `make test-integrity-check` when changing the test layout or fixtures. Run `make test-fast` to verify the coverage floors and inspect the slowest test durations.
- Run `make gate-ci` for complete local T2 validation. Select Docker-backed checks separately when changing a Docker boundary.
- Keep existing behavior coverage during refactors. Remove a case only after locating equivalent coverage of its contract, including failure paths.
