# IRA OS Technical Debt

## Plugins

### TD-PLUGIN-001
Dynamic plugin loading is intentionally deferred.
Current milestone supports only statically declared plugin descriptors.
Filesystem discovery, signed packages, marketplace installation, and remote plugins belong to future milestones.

## Next steps

- Route conversational actions through Brain, Planner, and Security before they reach device agents.
- Actions for offline devices are reported, not queued.
- Conversation history grows without limit; summarise or archive old turns.
- Brain-to-brain sync has no delete markers: a deleted fact would come back from the other brain. Nothing deletes facts today.
- Replace the Android mock bridges with real Android bridges in the device agent.
- Add vector-backed memory retrieval while retaining exact structured records as the source of truth.
