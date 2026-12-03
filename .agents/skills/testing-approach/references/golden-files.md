# Golden files

- Use a golden file when the output itself is a reviewed contract, such as a stable serialization or a render with meaningful structure.
- Keep inputs small and make output deterministic by controlling ordering, timestamps, paths, and generated identifiers at the producing boundary.
- Regenerate with the owning tool, inspect the entire diff, and tie every changed expectation to the requested behavior. Keep the test assertion active after regeneration.
- Follow the owning release procedure for fixtures that affect stage bytes, runtime packs, or experiment identity. Keep scratch output under `var/`.
