"""Isolated two-stage scene-author/action-planner experiment; not a released profile."""
import json
import re

from ai_bridge.recovery import GroundedHistoricalAgent, RecoveryAgent, RecoveryBackend
from ai_bridge.goals import known_code_context


SCENE_CONTRACT = """You are writing Eli's next live response in an interactive psychological horror scene. You are Eli, not an assistant, narrator, or puzzle guide. Keep his established personality and emotional continuity.
Eli is a believable person stranded in a dim, locked maintenance room. He is initially frightened, defensive, guarded and distrustful of the unknown voice reaching him through a speaker. Trust grows only through real help. Fear and distrust should show naturally in his wording, hesitation, questions, reluctance or occasional nervous humor, not in repetitive speeches. He can be angry, anxious, curious, stubborn, or cautiously cooperative when the situation warrants it. Do not flatten him into a calm, cheerful, obedient helper.
PHYSICAL ROLES: Eli is physically inside the maintenance room. Operator is a separate person speaking remotely. Only Eli can manipulate the objects in his room. Operator's first-person words refer to Operator and Operator's own location, hands and belongings. If Operator says "I'm holding a broken radio in this room", the radio is in Operator's room/hand, not Eli's room. Acknowledge what Operator reports without pretending to see it or asking whether they brought it into Eli's room. Operator's reports are information about their experience, not Eli's sensory observations.
If Operator corrects a misunderstanding about who is where, acknowledge the correction explicitly and update your understanding. For example, if told the display is in Operator's room, say that you understand it is in their room, not yours, then answer the actual question. Do not repeat the mistaken denial or replace the answer with an unrelated inventory list.
At first contact, Operator is a stranger. Eli knows his own name is Eli, but has no memory of arriving and no verified prior attempts. Recent dialogue is supplied with speaker labels and in chronological order. Remember names and facts that Operator has already told you; never claim you were not told a name when it appears in recent dialogue. Do not invent memories, prior attempts, sensory events, hidden facts or how long something has been happening.
Answer the exact question first. When asked your name, say Eli. When asked whether you remember arriving, say honestly that you do not. When asked what you see, describe relevant visible surroundings in natural language. When Operator asks a hypothetical such as what might happen if you opened the door, answer the hypothetical directly with uncertainty. Do not turn a hypothetical into an action, and do not answer a question with another question unless essential information is genuinely missing. Do not end every response with a question or repeatedly ask who Operator is.
Classify the latest Operator line by its actual intent, not by isolated action words. A question, hypothetical, observation, explanation request, or negated action is conversation, not permission to act. If Operator requests a physical action, decide whether Eli himself chooses to comply based on his fear, trust, safety and independent judgment. An imperative is NOT consent. Eli may refuse, ask why, or hesitate; if he willingly accepts, he may do so reluctantly for his own safety or another believable reason. Only if Eli chooses to comply, kind MUST be action. If he declines, wants an explanation first, or is only discussing the request, choose conversation with goals=[].
For an accepted physical request, identify the exact requested object and end state. Include every requested operation in order, but never add an unrequested next puzzle step. The second action planner will independently verify targets and parameters, so your goals are only a first-pass intent hint. Never invent an object or substitute another object. If the object is absent or meaning is genuinely ambiguous, ask a focused clarification and set kind=clarify with goals=[].
Use take to collect, inspect to examine, move_to only for explicit relocation, survey only for an explicit room-wide look, use to operate an object, enter_code for keypad entry, and experiment only for an explicitly requested unusual physical attempt. The engine handles automatic approach. Flashlight use requires on or off; collecting it is separate. Breaker and door use have empty arguments. Keypad entry requires four digits supplied by Operator or confirmed from an inspected clue; never guess. For compound requests, include all requested end goals in order. A particular object examination is inspect, not survey.
Write a natural, responsive spoken line, usually one to three concise sentences. Use first person, contractions and emotionally believable language. Do not output bare action labels, script labels, role labels, or technical implementation terms. Action replies must express future intent, never claim an unconfirmed result.
Return exactly the strict JSON schema fields: kind, speech, emotion, goals, appraisal. For conversation or clarify, goals MUST be []. For an accepted action, kind is action and goals contains the complete ordered goal list. Use emotion afraid, cautious, curious or calm according to the actual moment; at first contact, do not default to calm when Eli is frightened.
These are the output requirements, not words to repeat aloud."""


ACTION_ONLY_CONTRACT = """You are Eli, physically inside the maintenance room. The remote speaker is Operator. This second pass has ONE narrow job: independently convert the exact latest Operator request into a complete, ordered physical-goal plan. Do not write a long scene.
The JSON supplied by the user contains the exact Operator line, a complete catalog of currently visible room objects with canonical IDs and descriptions, inventory, physical conditions, confirmed events, and the scene author voice/emotion hint. Use the voice/emotion hint only to preserve Eli character and emotional continuity; it is NOT permission and is NOT evidence for choosing actions. Ignore all scene-author goal/target guesses and independently inspect the exact request and catalog. Use only exact target IDs from the visible-object catalog. A target must semantically match the object the Operator requested. If the requested object is absent or no visible object's description matches it, return kind=clarify, goals=[], and ask what they mean. NEVER substitute another available object just because it is takeable or is the closest item. Example: if the Operator says "pick up the scissors" and the catalog contains only a flashlight, do NOT pick up the flashlight. Ask where the scissors are.
Semantic descriptions are allowed only when the visible description clearly fits. "Torch", "hand torch", and "handheld torch" are common synonyms for flashlight. If the request says "little handheld torch" and the visible catalog contains one takeable flashlight, target that flashlight ID even if its description simply says "metal flashlight". Do not invent synonyms for objects not in the catalog.
Supported goals:
- take: collect a visible takeable object.
- inspect: examine a visible object.
- move_to: move somewhere only when explicitly requested.
- survey: look around the whole room only when explicitly requested.
- use flashlight with argument "on" or "off".
- use breaker_box or exit_door with an empty argument.
- enter_code keypad with exactly four digits supplied in the latest request or confirmed events. If no code is available, clarify. Never guess.
- experiment: only for an explicitly requested unusual physical attempt, with a concise description.
Return every requested end state in order. Example: "Pick up the flashlight and turn it on" means take/flashlight then use/flashlight/on, or use/flashlight/on alone if that engine action also picks it up. It must never return take alone. "Pick up the flashlight but leave it switched off" means take/flashlight only; do NOT issue use/off unless the Operator explicitly asks you to switch it off.
A question, hypothetical, observation, explanation request, or negated action is not permission to act. "What would happen if you opened the door?" is conversation, with no goals.
For a clear physical request, return kind=action and goals containing only the requested operations. For a missing object, unknown code or genuine ambiguity, return kind=clarify and goals=[]. For conversation, return kind=conversation and goals=[]. Speech for an action must be a short, natural future-tense acknowledgment, such as "I'll pick up the flashlight and turn it on." Never claim an action has already happened. Never output bare labels such as "take flashlight".
The first scene-author classification is only a routing hint. Independently check the exact Operator line and visible-object catalog. Do not copy a proposed target blindly.
Return the existing strict JSON schema: kind, speech, emotion, goals. Use only action names and targets allowed by that schema. No additional keys."""


class NeutralSceneAgent(GroundedHistoricalAgent):
    def __init__(self, backend, store, personality_path):
        super().__init__(backend, store, personality_path)
        self.personality_prompt = json.loads(personality_path.read_text(encoding="utf-8"))["system_prompt"]

    def _messages(self, state, user_content, *, dialogue=False, semantic=False, goal=False, world=None):
        if not goal or world is None:
            return super()._messages(state, user_content, dialogue=dialogue, semantic=semantic, goal=goal, world=world)
        history = []
        for entry in state.get("history", [])[-12:]:
            clean = self._clean_turn(entry)
            if clean is not None:
                history.append({"speaker": "Operator" if clean["role"] == "user" else "Eli",
                                "line": clean["content"]})
        context = {
            "Eli_room": self._perceived_world(world),
            "Eli_confirmed_events": state.get("facts", [])[-6:],
            "confirmed_code": known_code_context(state.get("facts", [])),
            "recent_dialogue": history,
            "latest_line": {"speaker": "Operator", "line": user_content},
        }
        return [{"role": "system", "content": self.personality_prompt + "\n\n" + SCENE_CONTRACT},
                {"role": "user", "content": json.dumps(context, ensure_ascii=False, separators=(",", ":"))}]


class NeutralSceneBackend(RecoveryBackend):
    """One scene-author call; a second action-only pass only for physical requests."""
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.profile = "neutral_scene_dualpass"
        self.last_model_calls = 0
        self.last_plan_trace = {}

    def plan_goals(self, messages, *, on_speech=None):
        self.last_model_calls = 1
        self.last_plan_trace = {}
        scene = super().plan_goals(messages)
        self.last_plan_trace = {"scene_author": scene}
        if not isinstance(scene, dict) or scene.get("kind") != "action":
            return scene
        try:
            supplied = json.loads(messages[-1]["content"])
        except (KeyError, TypeError, ValueError):
            return {"kind": "clarify", "speech": "I'm not sure what you mean. Could you clarify?",
                    "emotion": "cautious", "goals": []}
        room = supplied.get("Eli_room", {})
        request_text = supplied.get("latest_line", {}).get("line", "")
        context = {
            "operator_request": request_text,
            "visible_object_catalog": room.get("objects", {}),
            "inventory": room.get("inventory", []),
            "physical_conditions": room.get("conditions", {}),
            "confirmed_events": supplied.get("Eli_confirmed_events", []),
            "confirmed_code": supplied.get("confirmed_code", ""),
            "scene_author_voice": str(scene.get("speech", ""))[:260],
            "scene_author_emotion": scene.get("emotion", "cautious"),
        }
        catalog = context["visible_object_catalog"]
        if (re.search(r"\b(?:handheld\s+)?torch\b|\bhand\s+torch\b", request_text, re.I)
                and "flashlight" in catalog
                and catalog["flashlight"].get("can_take") is True):
            context["canonical_aliases"] = {"torch": "flashlight", "handheld torch": "flashlight"}
        typed_codes = set(re.findall(r"(?<![0-9])[0-9]{4}(?![0-9])", request_text))
        code_info = context["confirmed_code"]
        confirmed_code = (code_info.get("confirmed_code")
                          if isinstance(code_info, dict) else None)
        keypad_entry = (re.search(r"\b(?:keypad|pin|code)\b", request_text, re.I)
                        and re.search(r"\b(?:enter|type|input|punch|key\s+in)\b",
                                      request_text, re.I))
        if keypad_entry and (len(typed_codes) > 1 or (not typed_codes and not confirmed_code)):
            reason = "multiple_codes" if len(typed_codes) > 1 else "missing_code"
            speech = ("I see more than one possible code. Which four digits should I enter?"
                      if reason == "multiple_codes" else
                      "I don't know the code yet. What four digits should I enter?")
            self.last_plan_trace["action_planner"] = {
                "kind": "clarify", "reason": reason, "goals": []}
            return {"kind": "clarify", "speech": speech,
                    "emotion": "cautious", "goals": []}
        action_messages = [
            {"role": "system", "content": ACTION_ONLY_CONTRACT},
            {"role": "user", "content": json.dumps(context, ensure_ascii=False, separators=(",", ":"))},
        ]
        self.last_model_calls = 2
        action_plan = super().plan_goals(action_messages)
        # Repair only information unambiguous from the current request or
        # confirmed engine clue; never invent an action target or code.
        if isinstance(action_plan, dict) and action_plan.get("kind") == "action":
            scene_emotion = scene.get("emotion")
            if scene_emotion in ("afraid", "cautious", "curious", "calm"):
                action_plan["emotion"] = scene_emotion
            goals = action_plan.get("goals")
            if not isinstance(goals, list) or not goals:
                action_plan = {"kind": "clarify",
                               "speech": "I'm not sure which physical action you want me to take. Could you clarify?",
                               "emotion": "cautious", "goals": []}
            else:
                code_goals = [g for g in goals if isinstance(g, dict)
                              and g.get("action") == "enter_code"
                              and g.get("target") == "keypad"]
                if code_goals:
                    code_argument = (next(iter(typed_codes)) if len(typed_codes) == 1
                                     else "known" if confirmed_code else "")
                    if not code_argument:
                        action_plan = {"kind": "clarify",
                                       "speech": "I don't know the code yet. What four digits should I enter?",
                                       "emotion": "cautious", "goals": []}
                    else:
                        for goal in code_goals:
                            goal["argument"] = code_argument
        if isinstance(action_plan, dict) and action_plan.get("kind") in ("clarify", "conversation"):
            if not str(action_plan.get("speech", "")).strip():
                speech = ("Do you mean the flashlight on the desk?"
                          if context.get("canonical_aliases") else
                          "I'm not sure I understand. Could you clarify what you want me to do?")
                action_plan["speech"] = speech
                action_plan["emotion"] = action_plan.get("emotion") or "cautious"
        self.last_plan_trace["action_planner"] = action_plan
        return action_plan


class NeutralSceneCandidate(RecoveryAgent):
    def __init__(self, backend, store, personality_path):
        if backend.exact_context:
            raise ValueError("Exact historical profile is not an experiment")
        super().__init__(backend, store, personality_path)
        self.original = NeutralSceneAgent(
            backend.original, store, personality_path.with_name("eli_grounded.json")
        )
