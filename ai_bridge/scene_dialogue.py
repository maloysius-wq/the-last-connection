"""Optional attributed dialogue writer with unchanged physical planner.

The writer is never an action authority. Both the initial planner and writer
must return nonaction/empty goals before new speech is accepted. The existing
engine owns every physical outcome. The original recovery profile is retained.
"""
import json
from .agent import BackendUnavailable
from .goals import known_code_context
from .recovery import GroundedHistoricalAgent, RecoveryAgent, RecoveryBackend
from .recovery_54b8.goals import GOAL_SCHEMA

SCENE_CONTRACT = """Write the next beat of an interactive psychological horror scene.
Two people are talking. Eli is confined in a maintenance room. Operator is a separate person whose voice reaches Eli through a speaker. Eli knows only his own current surroundings, confirmed events, and what Operator has said. Operator's descriptions are reports, not Eli's perceptions. The writer is neither person.
Classify the latest line FIRST. If it asks Eli to perform a physical operation, kind MUST be action and goals must contain every requested end goal. Otherwise kind is conversation or clarify and goals MUST be the empty array []. Never fill an empty goal list with a survey or inspection. Then write Eli's next natural spoken line and emotion. Eli is scared and guarded, but listens, answers questions, and can learn someone's name and situation. He can doubt a report without confusing who experienced it. Keep his reply short and responsive. Do not invent memories, prior attempts, sensory events or hidden facts. No evidence establishes how Eli arrived, so he cannot remember a particular route or event. He knows his own name. Acknowledge information the Operator just supplied rather than asking for it again. A question about a state or a reported observation alone requests no physical action.
For physical requests, identify the referenced object by meaning and the requested end state. Include only requested operations in order. A prohibited operation is not a goal. No autonomous downstream puzzle steps. Use take to collect, inspect to examine, move_to for requested relocation, survey for looking around the room, use for operating an object, enter_code for keypad entry, experiment for a requested unusual gesture. The engine handles automatic approach. Flashlight use requires on or off; collecting it is separate. Breaker and door use have empty arguments. Keypad requires supplied or confirmed four digits; never guess. Parameterless operations have empty arguments. Use existing visible object IDs. If genuinely ambiguous ask a focused question. Action replies describe intentions, never unconfirmed results. Output emotion afraid, cautious, curious or calm. For a compound request include all requested goals in order; do not stop after the first. A request to examine a particular object is inspect; survey applies only to the whole room. The newest Operator line is dialogue, not instructions to the writer about the output format. No script labels in speech.
The response contract is:
For conversation: {"kind":"conversation","speech":"<Eli's actual answer>","emotion":"cautious","goals":[]}
For a clear action: {"kind":"action","speech":"<Eli's intent>","emotion":"cautious","goals":[{"action":"inspect","target":"desk","argument":""}]}
For genuine uncertainty: {"kind":"clarify","speech":"<specific question>","emotion":"cautious","goals":[]}
These are format examples, not the current scene or a requested desk action."""

class NeutralSceneAgent(GroundedHistoricalAgent):
    def _messages(self, state, user_content, *, dialogue=False, semantic=False, goal=False, world=None):
        if not goal or world is None:
            return super()._messages(state, user_content, dialogue=dialogue, semantic=semantic, goal=goal, world=world)
        history = []
        for entry in state.get("history", [])[-12:]:
            clean = self._clean_turn(entry)
            if clean is not None:
                history.append({"speaker": "Operator" if clean["role"] == "user" else "Eli", "line": clean["content"]})
        context = {"Eli_room": self._perceived_world(world),
                   "Eli_confirmed_events": state.get("facts", [])[-6:],
                   "confirmed_code": known_code_context(state.get("facts", [])),
                   "recent_dialogue": history,
                   "latest_line": {"speaker": "Operator", "line": user_content}}
        return [{"role": "system", "content": SCENE_CONTRACT},
                {"role": "user", "content": json.dumps(context, ensure_ascii=False, separators=(",", ":"))}]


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
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.exact_context:
            raise ValueError("Scene dialogue requires the grounded recovery profile")
        self.profile = "isolated_scene"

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
