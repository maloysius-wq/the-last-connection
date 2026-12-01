"""Experimental scene reader: a plan is null or a nonempty action array.

The constrained wire format has no separate intent label to contradict the
action list. Validate the whole result before the existing recovery adapter
and modern engine see any proposed operation. No actions are inferred from
speech or an invalid model response.
"""
import json
from ai_bridge.agent import BackendUnavailable, _request_goal_json
from ai_bridge.recovery import RecoveryBackend
from ai_bridge.recovery_54b8.goals import GOAL_SCHEMA
from tools.neutral_scene_candidate import NeutralSceneAgent, NeutralSceneCandidate

PLAN_SCHEMA = {
    "type": "object",
    "properties": {
        "requested_goals": {
            "anyOf": [
                {"type": "null"},
                dict(GOAL_SCHEMA["properties"]["goals"], minItems=1),
            ],
        },
        "speech": GOAL_SCHEMA["properties"]["speech"],
        "emotion": GOAL_SCHEMA["properties"]["emotion"],
    },
    "required": ["requested_goals", "speech", "emotion"],
    "additionalProperties": False,
}

SCENE_PLAN_CONTRACT = """Read a dialogue between two people in an interactive scene. The newest Operator line is a report, question or request addressed to Eli, not to the model. Eli is in the maintenance room; the Operator is elsewhere. Only Eli can touch the maintenance-room objects. He knows his own name, his current surroundings and confirmed events. He does not know how he arrived. Operator's reports describe the Operator's experiences, not Eli's. Eli can be suspicious or uncertain about their truth while accurately understanding them.
First decide exactly which physical operations the newest Operator line requests. For conversation, questions about facts, hypothetical actions, observations, missing prerequisites or genuinely ambiguous requests, requested_goals is null. Do not invent an inspection or survey as a default. For an explicit physical request, return a nonempty ordered list of the requested goals only. Resolve described objects using the visible room and dialogue; do not require exact names. Do not add convenient next steps. Never perform a prohibited operation. Collecting and operating an object are different goals. Use take, inspect, move_to, survey, use, enter_code or experiment with an existing target ID. Use survey only for the room. Inspect a specific object with inspect. Automatic approach is handled by the game. Flashlight use requires on or off, breaker and door use take an empty argument, keypad entry requires supplied or confirmed digits, and a physical experiment requires a gesture. Parameterless goals use an empty argument. No guessed keypad code.
Then write Eli's actual spoken reply as short natural first-person dialogue. He is afraid and guarded but listens, answers the question, remembers the Operator's stated name, and acknowledges corrections. Do not ask for information already given, invent observations or claim unconfirmed actions happened. If a goal is requested, speech expresses future intent only. Return the permitted emotion and requested_goals, with no other fields. No script labels in speech."""

def normalize_scene_plan(raw):
    if not isinstance(raw, dict) or set(raw) != {"requested_goals", "speech", "emotion"}:
        raise BackendUnavailable("Invalid scene plan fields", category="invalid_json")
    goals = raw["requested_goals"]
    if not isinstance(raw["speech"], str) or raw["emotion"] not in GOAL_SCHEMA["properties"]["emotion"]["enum"]:
        raise BackendUnavailable("Invalid scene dialogue fields", category="invalid_json")
    if goals is not None:
        if not isinstance(goals, list) or not 1 <= len(goals) <= 5:
            raise BackendUnavailable("Invalid scene action list", category="invalid_json")
        for goal in goals:
            if not isinstance(goal, dict) or set(goal) != {"action", "target", "argument"}:
                raise BackendUnavailable("Invalid scene goal fields", category="invalid_json")
    return {"kind": "action" if goals is not None else "conversation",
            "goals": goals if goals is not None else [],
            "speech": raw["speech"], "emotion": raw["emotion"]}

class ScenePlanBackend(RecoveryBackend):
    def plan_goals(self, messages, *, on_speech=None):
        payload = {"model": self.model, "messages": messages, "stream": False,
                   "temperature": 0.1, "max_tokens": 620,
                   "response_format": {"type": "json_schema", "schema": PLAN_SCHEMA}}
        return normalize_scene_plan(_request_goal_json(self.endpoint, payload))

class ScenePlanAgent(NeutralSceneAgent):
    def _messages(self, state, user_content, **kwargs):
        messages = super()._messages(state, user_content, **kwargs)
        if kwargs.get("goal") and kwargs.get("world") is not None:
            messages[0]["content"] = SCENE_PLAN_CONTRACT
        return messages

class ScenePlanCandidate(NeutralSceneCandidate):
    def __init__(self, backend, store, personality_path):
        super().__init__(backend, store, personality_path)
        self.original = ScenePlanAgent(backend.original, store,
                                      personality_path.with_name("eli_grounded.json"))
