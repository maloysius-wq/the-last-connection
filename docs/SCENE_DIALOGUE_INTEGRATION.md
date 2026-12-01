# Isolated scene dialogue playtest

PR #68 shipped the explicit opt-in `isolated_scene` profile in portable-de6c0c0b74581587176e935b9fd120809d4a6b99. The default remains `nov23_recovery`. Set the profile in the existing config.json, restart and start a fresh session. Restore the default by removing the key or setting it to nov23_recovery. No model, voice or save changes.

The initial planner retains sole action proposal authority. A second writer may replace speech and emotion only when both outputs have empty goals. See DEVELOPMENT_HANDOFF.md for known semantic failures and exact published release evidence. Do not promote the opt-in profile without real-model and player acceptance.

Replay reports distinguish exact ordered validated goals, an engine-equivalent implicit flashlight pickup, and exact raw model intent. A blocked unwanted action is protection by the engine, not correct model comprehension. Structural scores are not semantic scores; review the actual dialogue and timings. Previous scores retain their original meaning. This reporting change does not modify gameplay or certify a new portable release.
