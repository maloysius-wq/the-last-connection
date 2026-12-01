# Neutral scene and action planner experiment

The single-call scene author improved first-contact perspective, name recall and responses to corrections, but its action goals were incomplete or substituted available objects for missing items. The current baseline still fails the perspective and two action-scope probes.

The dual-pass candidate separates conversation from physical planning. One scene-author call handles dialogue and classifies the turn. Only for an action turn, a second compact action-only prompt independently checks the exact request against the visible-object catalog, inventory and confirmed clue history. It has no character-personality instructions, keeping the action context small and unambiguous. Unknown objects/codes must be clarified; compound end goals must be complete; no substitute targets. This is an experiment, not a release.

Acceptance requires usable speech on every turn, correct actor perspective, remembering a just-given name, no invented arrival/physical events, exact action scope, correct indirect target mapping, correct compound actions, and clarification for missing objects/unknown codes. Compare against current baseline on identical pinned GGUF. Do not publish based only on green CI or action-count scores.
