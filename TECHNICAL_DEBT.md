# IRA OS Technical Debt

## Plugins

### TD-PLUGIN-001
Dynamic plugin loading is intentionally deferred.
Current milestone supports only statically declared plugin descriptors.
Filesystem discovery, signed packages, marketplace installation, and remote plugins belong to future milestones.

## Next steps

- Route conversational actions through Brain, Planner, and Security before they reach device agents.
- Add a device registry with an authenticated pairing flow and per-device capability records.
- Replace the Android mock bridges with real Android bridges in the device agent.
- Add vector-backed memory retrieval while retaining exact structured records as the source of truth.
