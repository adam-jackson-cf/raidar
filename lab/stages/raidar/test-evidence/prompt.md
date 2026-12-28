## Test evidence

Every production line you add or modify must be executed by a real test before your commit
passes the gate. Write tests that exercise your changed code paths and assert concrete
behaviours; do not add coverage pragmas, skipped tests, tautological assertions, or runner hooks
to satisfy the gate. Keep each test fast (under %%%TEST_TIMEOUT%%% s) and deterministic.
