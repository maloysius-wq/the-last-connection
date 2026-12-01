"""Isolate scene-author conversation from the existing physical planner.

Experiment only. The original planner remains the sole proposed action
source. A second, attributed-scene call can replace conversational speech
only when both calls return non-action plans with no goals. A contradictory
or failed writer cannot add, remove, authorize or execute physical actions.
"""
from ai_bridge.agent import BackendUnavailable
from ai_bridge.recovery import GroundedHistoricalAgent, RecoveryAgent, RecoveryBackend
from ai_bridge.recovery_54b8.goals import GOAL_SCHEMA
from tools.neutral_scene_candidate import NeutralSceneAgent

class MatchedMessages(list):
    def __init__(self, baseline, scene):
        super().__init__(baseline)
        self.scene_messages = scene

class IsolatedSceneMessages(GroundedHistoricalAgent):
    def __init__(self, backend, store, persona):
        super().__init__(backend, store, persona)
        self.scene = NeutralSceneAgent(backend, store, persona)

    def _messages(self, state, user_content, **kwargs):
        baseline = super()._messages(state, user_content, **kwargs)
        if not kwargs.get("goal") or kwargs.get("world") is None:
            return baseline
        return MatchedMessages(baseline, self.scene._messages(state, user_content, **kwargs))

def nonaction(raw):
    return (isinstance(raw, dict) and raw.get("kind") in ("conversation", "clarify")
            and raw.get("goals") == [])

class IsolatedSceneBackend(RecoveryBackend):
    def plan_goals(self, messages, *, on_speech=None):
        baseline = super().plan_goals(messages)
        if not nonaction(baseline) or not isinstance(messages, MatchedMessages):
            return baseline
        try:
            writer = super().plan_goals(messages.scene_messages)
        except BackendUnavailable as exc:
            return dict(baseline, scene_writer={"status":"transport_fallback","error":str(exc)})
        if (not nonaction(writer) or not isinstance(writer.get("speech"), str)
                or not writer["speech"].strip()
                or writer.get("emotion") not in GOAL_SCHEMA["properties"]["emotion"]["enum"]):
            return dict(baseline, scene_writer={"status":"invalid_writer_fallback","proposal":writer})
        # Preserve the first plan's action classification and exact empty goals.
        return dict(baseline, speech=writer["speech"], emotion=writer["emotion"],
                    scene_writer={"status":"accepted","baseline":baseline,"proposal":writer})

class IsolatedSceneCandidate(RecoveryAgent):
    def __init__(self, backend, store, personality_path):
        if backend.exact_context:
            raise ValueError("Historical baseline remains frozen")
        super().__init__(backend, store, personality_path)
        self.original = IsolatedSceneMessages(backend.original, store,
                                              personality_path.with_name("eli_grounded.json"))
