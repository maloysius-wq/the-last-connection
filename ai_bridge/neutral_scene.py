"""Default scene-author/action planner with engine-validated physical goals."""
import json
import re

from .recovery import GroundedHistoricalAgent, RecoveryAgent, RecoveryBackend
from .goals import known_code_context



_ACTION_VERBS = (
    r"(?:take\s+a\s+look\s+at|taking\s+a\s+look\s+at|"
    r"pick(?:ing)?\s+up|lift(?:ing)?|grab(?:bing)?|take|taking|"
    r"collect(?:ing)?|retrieve|retrieving|inspect(?:ing)?|"
    r"examine|examining|check|checking|look(?:ing)?\s+at|"
    r"read|reading|survey|surveying|look(?:ing)?\s+around|"
    r"turn(?:ing)?|switch(?:ing)?|flip(?:ping)?|use|using|"
    r"operate|operating|open|opening|try|trying|enter|entering|"
    r"type|typing|punch|punching|key\s+in|move|moving|walk|walking|"
    r"go|going|approach|approaching|head|heading)"
)
_ACTION_MODIFIERS = r"(?:\s+(?:please|just|maybe|possibly|for me))*"


def unquoted_request(text):
    """Quoted dialogue is evidence, not a new command. Keep contractions intact."""
    return re.sub(r'"[^"\n]*"|“[^”\n]*”|‘[^’\n]*’|(?<!\w)\'[^\'\n]+\'(?!\w)',
                  " ", text)


def is_explicit_physical_request(text):
    """Recognize player commands, including polite-question phrasing.

    This is routing only. The independent action planner still validates the
    requested object, supported operation, parameters and complete goal list.
    Hypotheticals and ordinary questions do not match a command prefix.
    """
    if not isinstance(text, str) or not text.strip():
        return False
    line = re.sub(r"^\s*never\s+mind\b[^.!?]*[.!?]\s*", "",
                  unquoted_request(text).strip(), flags=re.I)
    action = _ACTION_VERBS
    patterns = (
        rf"^\s*(?:please\s+)?{action}\b",
        rf"\b(?:could|can|would|will)\s+you{_ACTION_MODIFIERS}\s+{action}\b",
        rf"\bwould\s+you\s+mind(?:\s+please)?\s+{action}\b",
        rf"\b(?:do\s+you\s+think\s+you\s+could|do\s+you\s+think\s+you\s+can|"
        rf"would\s+you\s+be\s+able\s+to|would\s+it\s+be\s+possible\s+for\s+you\s+to|"
        rf"is\s+it\s+possible\s+for\s+you\s+to|i\s+need\s+you\s+to|"
        rf"i\s+want\s+you\s+to|i['’]d\s+like\s+you\s+to)\s+{action}\b",
        rf"^\s*(?:go\s+ahead\s+and|try\s+to|you\s+should|you\s+can|you\s+need\s+to|let['’]s)\s+{action}\b",
    )
    # A leading refusal/negative instruction must never be promoted to an action.
    if re.match(r"^\s*(?:please\s+)?(?:don['’]t|do\s+not|never)\s+", line, re.I):
        return False
    if re.search(r"\b(?:could|can|would|will)\s+you\s+(?:please\s+)?not\s+", line, re.I):
        return False
    if any(re.search(pattern, line, re.I) for pattern in patterns):
        return True
    # A new imperative after conversational preamble is still a new request.
    # Do not promote quoted words or subordinate reported/hypothetical clauses.
    for clause in re.split(r"(?<=[.!?])\s+|\n+", line)[1:]:
        if re.match(rf"^\s*(?:please\s+)?{action}\b", clause, re.I):
            return True
    return False


def requested_flashlight_state(text):
    """Return a state only when the Operator clearly requests that change."""
    if not isinstance(text, str) or not text.strip():
        return None
    line = re.sub(r"^\s*never\s+mind\b[^.!?]*[.!?]\s*", "",
                  unquoted_request(text).strip(), flags=re.I)
    if re.search(r"\b(?:don't|do not|never|avoid|without)\b.{0,48}\b"
                 r"(?:turn|switch|flip|power|activate|deactivate|make|let|cause|get|"
                 r"light|illuminate|shine|glow|emit)\b", line, re.I):
        return None
    target = r"(?:(?:the|that|this|your)\s+)?(?:flashlight|(?:handheld\s+)?torch|light\s+stick|it)"
    match = re.search(
        rf"\b(?:turn|switch|flip|power)\s+{target}\s+(on|off)\b|"
        rf"\b(?:turn|switch|flip|power)\s+(on|off)\s+{target}\b",
        line, re.I)
    if match:
        return (match.group(1) or match.group(2)).lower()
    if re.search(r"\bactivate\s+(?:(?:the|that|this|your)\s+)?(?:flashlight|(?:handheld\s+)?torch|light\s+stick)\b", line, re.I):
        return "on"
    if re.search(r"\bdeactivate\s+(?:(?:the|that|this|your)\s+)?(?:flashlight|(?:handheld\s+)?torch|light\s+stick)\b", line, re.I):
        return "off"
    has_light_target = re.search(
        r"\b(?:flashlight|(?:handheld\s+)?torch|light\s+stick)\b", line, re.I)
    if has_light_target and re.search(
        r"\b(?:make|let|cause|get)\s+(?:it|(?:(?:the|that|this|your)\s+)?(?:flashlight|(?:handheld\s+)?torch|light\s+stick))\s+"
        r"(?:shine|glow|light\s+up|emit\s+(?:light|a\s+beam)|produce\s+light)\b|"
        r"\bmake\s+it\s+so\s+light\s+(?:comes|shines|emits)\s+out\s+of\s+it\b|"
        r"\b(?:light|illuminate|brighten)\s+(?:it|(?:(?:the|that|this|your)\s+)?(?:flashlight|(?:handheld\s+)?torch|light\s+stick))\b",
        line, re.I):
        return "on"
    if has_light_target and re.search(
        r"\b(?:make|let|cause|get)\s+(?:it|(?:(?:the|that|this|your)\s+)?(?:flashlight|(?:handheld\s+)?torch|light\s+stick))\s+"
        r"(?:go\s+dark|stop\s+shining|stop\s+glowing)\b", line, re.I):
        return "off"
    return None


def remove_unrequested_flashlight_state_claim(speech):
    """Remove an unrequested state-change promise from Eli's spoken acknowledgment."""
    if not isinstance(speech, str):
        return ""
    target = r"(?:(?:the|that|this|your)\s+)?(?:flashlight|(?:handheld\s+)?torch|light\s+stick|it)"
    pattern = (
        r"\s*(?:,?\s*(?:and|then|after that)\s*)"
        r"(?:i['’]ll\s+|i\s+will\s+)?"
        rf"(?:turn|switch|flip|power)\s+{target}\s+(?:on|off)\b[^.!?]*"
        r"|"
        r"\s*(?:,?\s*(?:and|then|after that)\s*)"
        r"(?:i['’]ll\s+|i\s+will\s+)?"
        rf"(?:make|let|cause|get)\s+{target}\s+"
        r"(?:shine|glow|light\s+up|emit\s+(?:light|a\s+beam)|produce\s+light)\b[^.!?]*"
        r"|"
        r"\s*(?:,?\s*(?:and|then|after that)\s*)"
        r"(?:i['’]ll\s+|i\s+will\s+)?"
        r"make\s+it\s+so\s+light\s+(?:comes|shines|emits)\s+out\s+of\s+it\b[^.!?]*"
    )
    cleaned = re.sub(pattern, "", speech, flags=re.I).strip(" ,;")
    if cleaned and cleaned[-1] not in ".!?":
        cleaned += "."
    return cleaned


def is_remote_display_location_correction(text):
    """Detect a clear correction that the display belongs to Operator's room."""
    if not isinstance(text, str) or not text.strip():
        return False
    line = text.strip()
    has_remote_display = re.search(
        r"\b(?:display|screen|monitor)\b.{0,70}\b(?:in|inside)\s+(?:my|our)\s+room\b",
        line, re.I)
    excludes_eli = re.search(r"\bnot\s+(?:in\s+)?(?:your|yours)\b", line, re.I)
    states_separation = re.search(
        r"\b(?:somewhere else|another room|separate room|not in your room)\b",
        line, re.I)
    return bool(has_remote_display and (excludes_eli or states_separation))


def acknowledge_remote_display_correction(speech, room=None):
    """Keep Eli's grounded room answer while removing renewed perspective denial."""
    raw = speech if isinstance(speech, str) else ""
    clauses = re.split(r"(?<=[.!?])\s+", raw.strip())
    kept = []
    already_acknowledged = False
    for clause in clauses:
        item = clause.strip()
        if not item:
            continue
        explicit_ack = (
            re.search(r"\b(?:display|screen|monitor)\b[^.!?]{0,80}"
                      r"\b(?:your|operator's)\s+room\b", item, re.I)
            and re.search(r"\bnot\s+mine\b", item, re.I))
        if explicit_ack:
            already_acknowledged = True
            kept.append(item)
            continue
        if re.search(r"\b(?:what do you mean|are you saying)\b", item, re.I) and re.search(
                r"\b(?:somewhere else|room|display|screen|monitor)\b", item, re.I):
            continue
        if re.search(r"\b(?:i don't|i do not|i can't|i cannot)\b", item, re.I) and re.search(
                r"\b(?:display|screen|monitor)\b", item, re.I):
            continue
        if re.search(r"\b(?:display|screen|monitor)\b", item, re.I):
            continue
        kept.append(item)
    body = " ".join(kept).strip()
    objects = (room or {}).get("objects", {})
    door = objects.get("exit_door", {})
    door_description = str(door.get("description", "")).lower()
    if door.get("visible") is True and "locked" in door_description and "broken" not in door_description:
        body = re.sub(r"\b(?:broken|damaged|shattered)\s+door\b",
                      "locked door", body, flags=re.I)
    body = re.sub(
        r"\b(?:can|could|would)\s+you\s+(?:please\s+)?(?:explain|clarify)\s+(?:that|it)(?:\s+again)?\??",
        "", body, flags=re.I)
    body = re.sub(r"\s{2,}", " ", body).strip(" ,;")
    if already_acknowledged:
        return body
    acknowledgement = "Right, I understand. The display is in your room, not mine."
    if body:
        return acknowledgement + " " + body
    objects = (room or {}).get("objects", {})
    labels = {
        "desk": "the desk",
        "breaker_box": "the breaker box",
        "exit_door": "the locked door",
        "keypad": "the keypad",
        "flashlight": "a flashlight",
    }
    visible = [label for key, label in labels.items()
               if isinstance(objects.get(key), dict) and objects[key].get("visible") is True]
    if visible:
        return acknowledgement + " I'm in a separate maintenance chamber. I can see " + ", ".join(visible[:4]) + "."
    return acknowledgement + " I'm in a separate maintenance chamber."


SCENE_CONTRACT = """You are writing Eli's next live response in an interactive psychological horror scene. You are Eli, not an assistant, narrator, or puzzle guide. Keep his established personality and emotional continuity.
Eli is a believable person stranded in a dim, locked maintenance room. He is initially frightened, defensive, guarded and distrustful of the unknown voice reaching him through a speaker. Trust grows only through real help. Fear and distrust should show naturally in his wording, hesitation, questions, reluctance or occasional nervous humor, not in repetitive speeches. He can be angry, anxious, curious, stubborn, or cautiously cooperative when the situation warrants it. Do not flatten him into a calm, cheerful, obedient helper.
PHYSICAL ROLES: Eli is physically inside the maintenance room. Operator is a separate person speaking remotely. Only Eli can manipulate the objects in his room. Operator's first-person words refer to Operator and Operator's own location, hands and belongings. If Operator says "I'm holding a broken radio in this room", the radio is in Operator's room/hand, not Eli's room. Acknowledge what Operator reports without pretending to see it or asking whether they brought it into Eli's room. Operator's reports are information about their experience, not Eli's sensory observations.
If Operator corrects a misunderstanding about who is where, acknowledge the correction explicitly and update your understanding. For example, if told the display is in Operator's room, say clearly: "Right, the display is in your room, not mine. I understand." Then answer the actual question. Do not start by repeating "I don't see a display" or challenging the correction. Do not replace the answer with an unrelated inventory list.
At first contact, Operator is a stranger. Eli knows his own name is Eli, but has no memory of arriving and no verified prior attempts. Binding provenance: Operator entries contain the player's words; Eli entries contain YOUR prior speech, including mistakes and guesses. Quoted pronouns belong to the original speaker. If Operator says "You said the system was unstable", YOU raised that idea; explain your own uncertainty, never attribute it to Operator. "You repeated yourself" refers to your reply; own the mistake and answer the missed question. Eli_room and Eli_confirmed_events alone establish physical facts. Operator reports are their experience, not Eli's observations; a report of seeing you pick up an item is not a new pickup request. Inventory items belong to Eli and remain usable even when can_take is false. Do not recycle past questions about a loop, camera or glitch after the player answers them. Remember names and facts that Operator has already told you; never claim you were not told a name when it appears in recent dialogue. Do not invent memories, prior attempts, sensory events, hidden facts or how long something has been happening.
Answer the exact question first. When asked your name, say Eli. When asked whether you remember arriving, say honestly that you do not. When asked what you see, describe relevant visible surroundings in natural language. When Operator asks a hypothetical such as what might happen if you opened the door, answer the hypothetical directly with uncertainty. Do not turn a hypothetical into an action, and do not answer a question with another question unless essential information is genuinely missing. Do not end every response with a question or repeatedly ask who Operator is.
Classify the latest Operator line by its actual intent, not by isolated action words. A question, hypothetical, observation, explanation request, or negated action is conversation, not permission to act. However, a direct physical instruction remains a player command even when phrased politely as "Could you", "Can you", or "Would you" followed by a physical action. Do not mistake polite request grammar for a hypothetical or a question about ability. Eli retains a human voice and can sound wary, reluctant, irritated or frightened while complying. Refuse a clear player command only when an established in-story danger or specific prior event gives Eli a real reason to refuse; do not invent reluctance as a generic obstacle. For a clear physical request that Eli accepts, kind MUST be action. If he has a genuine reason to refuse, or the Operator is only discussing a possibility, choose conversation with goals=[].
For an accepted physical request, identify the exact requested object and end state. Include every requested operation in order, but never add an unrequested next puzzle step. The second action planner will independently verify targets and parameters, so your goals are only a first-pass intent hint. Never invent an object or substitute another object. If the object is absent or meaning is genuinely ambiguous, ask a focused clarification and set kind=clarify with goals=[].
Use take to collect, inspect to examine, move_to only for explicit relocation, survey only for an explicit room-wide look, use to operate an object, enter_code for keypad entry, and experiment only for an explicitly requested unusual physical attempt. The engine handles automatic approach. Flashlight use requires on or off; collecting it is separate. Breaker and door use have empty arguments. Keypad entry requires four digits supplied by Operator or confirmed from an inspected clue; never guess. For compound requests, include all requested end goals in order. A particular object examination is inspect, not survey.
Write a natural, responsive spoken line, usually one to three concise sentences. Use first person, contractions and emotionally believable language. Do not output bare action labels, script labels, role labels, or technical implementation terms. Action replies must express future intent, never claim an unconfirmed result.
Return exactly the strict JSON schema fields: kind, speech, emotion, goals, appraisal. For conversation or clarify, goals MUST be []. For an accepted action, kind is action and goals contains the complete ordered goal list. Use emotion afraid, cautious, curious or calm according to the actual moment; at first contact, do not default to calm when Eli is frightened.
These are the output requirements, not words to repeat aloud."""


ACTION_ONLY_CONTRACT = """You are Eli, physically inside the maintenance room. The remote speaker is Operator. This second pass has ONE narrow job: independently convert the exact latest Operator request into a complete, ordered physical-goal plan. Do not write a long scene.
The JSON supplied by the user contains the exact Operator line, a complete catalog of currently visible room objects with canonical IDs and descriptions, inventory, physical conditions, confirmed events, recent dialogue, and (when available) a scene-author voice/emotion hint. Eli is a frightened, guarded person at first contact, not a generic obedient assistant. Preserve his established personality, remember names and facts from recent dialogue, and let his short acknowledgment sound naturally wary, anxious, irritated or cautiously cooperative as appropriate. He can comply with a clear request without suddenly trusting Operator. Use any scene-author voice/emotion hint only for character continuity; it is NOT permission and is NOT evidence for choosing actions. Ignore all scene-author goal/target guesses and independently inspect the exact request and catalog. Use only exact target IDs from the visible-object catalog. A target must semantically match the object the Operator requested. If the requested object is absent or no visible object's description matches it, return kind=clarify, goals=[], and ask a focused question about where it is. Do not merely announce that it is absent. NEVER substitute another available object just because it is takeable or is the closest item. Example: if the Operator says "pick up the scissors" and the catalog contains only a flashlight, do NOT pick up the flashlight. Ask where the scissors are.
Honor canonical_aliases: a visible-object phrase-to-ID mapping. If supplied, grounded_request resolves those names in operator_request without altering verbs, negations or order. Both describe the same requested object and operations, not alternatives. For example, "electrical controls" maps to breaker_box and "handheld torch", "hand torch" or "light stick" to flashlight only when the supplied mapping confirms it. Otherwise require a clear match to a visible object's description. Never mention catalog, ID, schema, goal or planner in spoken dialogue.
Supported goals:
- take: collect a visible takeable object.
- inspect: examine a visible object.
- move_to: move somewhere only when explicitly requested.
- survey: look around the whole room only when explicitly requested.
- use flashlight with argument "on" or "off".
- use breaker_box or exit_door with an empty argument.
- enter_code keypad with exactly four digits supplied in the latest request or confirmed events. If no code is available, clarify. Never guess.
- experiment: only for an explicitly requested unusual physical attempt, with a concise description.
Return only the operations Operator explicitly requested, in the order requested. A plausible next step, common puzzle convention, or what Eli might prefer is NOT requested. Do not infer that collecting a flashlight means turning it on; these are separate operations. "Could you lift the little handheld torch from the desk?" means take/flashlight only, with no use goal. "Pick up the flashlight and turn it on" means take/flashlight then use/flashlight/on, or use/flashlight/on alone if that engine action also picks it up. "Pick up the flashlight but leave it switched off" means take/flashlight only; do NOT issue use/off unless Operator explicitly asks you to switch it off. Never add a use/on goal when only collection is requested.
A hypothetical, observation, explanation request, or negated action is not permission to act. "What would happen if you opened the door?" is conversation, with no goals. Polite request grammar such as "Could you lift the flashlight?", "Can you inspect the breaker box?", and "Would you open the door?" is an actionable player request, not a question about ability. Do not reject it merely because it ends in a question mark.
For a clear physical request, return kind=action and goals containing only the requested operations. For a missing object, unknown code or genuine ambiguity, return kind=clarify and goals=[]. Every clarify reply must contain a focused, answerable question. For conversation, return kind=conversation and goals=[]. Speech for an action must be a short, natural future-tense acknowledgment, such as "I'll pick up the flashlight and turn it on." Never claim an action has already happened. Never output bare labels such as "take flashlight".
A direct player command may be routed here without a scene-author pass. Recent dialogue is speaker-tagged: Eli's old words are not Operator requests. Quotations and reports of past commands grant no new permission. A direct imperative after a preamble is still a request. Held items remain usable even if can_take is false. Do not demand fresh confirmation for a clear supported command without a verified obstacle.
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
                                "line": clean["content"], "turn": len(history) + 1,
                                "source": "operator_report" if clean["role"] == "user" else "eli_prior_speech"})
        # The frozen historical serializer filters invisible objects, then
        # omits their visibility flag. Restore that fact only for the objects
        # it already admitted, so downstream grounding can verify visibility.
        perceived = self._perceived_world(world)
        for item in perceived["objects"].values():
            item["visible"] = True
        context = {
            "Eli_room": perceived,
            "Eli_confirmed_events": state.get("facts", [])[-6:],
            "confirmed_code": known_code_context(state.get("facts", [])),
            "recent_dialogue": history,
            "latest_line": {"speaker": "Operator", "line": user_content},
        }
        return [{"role": "system", "content": self.personality_prompt + "\n\n" + SCENE_CONTRACT},
                {"role": "user", "content": json.dumps(context, ensure_ascii=False, separators=(",", ":"))}]


def dialogue_provenance(history, request):
    """Derive narrow, verifiable attribution evidence from speaker-tagged lines.

    This does not infer whether a statement is true, or authorize actions.
    Only an explicit reference to Eli's words plus a matching prior utterance
    (or an immediate deictic reference) establishes an ownership correction.
    """
    eli = [entry for entry in history if entry.get("speaker") == "Eli"]
    if not eli:
        return {}
    def normalize(line):
        return " ".join(re.findall(r"\w+", str(line).casefold()))
    latest = normalize(eli[-1].get("line", ""))
    repeats = [entry for entry in eli[:-1] if normalize(entry.get("line", "")) == latest]
    if len(latest.split()) >= 8 and repeats and re.search(r"\byou\b|\byour\b", request, re.I) and re.search(
            r"\b(?:repeat(?:ed|ing)?|same (?:reply|answer|thing|words)|said that already)\b", request, re.I):
        return {"type": "verified_eli_repetition", "speaker": "Eli",
                "statement": eli[-1]["line"], "occurrences": len(repeats) + 1}
    if not re.search(r"\byou\b.{0,70}\b(?:said|mentioned|brought (?:that|it|this) up|"
                     r"brought up|introduced|asked|suggested|were (?:the one|talking))\b", request, re.I):
        return {}
    words = set(normalize(request).split()) - {
        "you", "your", "were", "one", "that", "this", "what", "about",
        "said", "brought", "mentioned", "asked", "introduced", "suggested",
        "talking", "which", "there", "have", "with", "just", "when", "did",
        "the", "and", "was", "is", "are", "a", "an", "i", "me", "my", "it", "up",
        "who", "why", "how", "do", "not", "to", "of", "in", "on", "for", "from",
        "can", "could", "would", "should", "earlier", "before", "again", "really", "please"}
    matches = [(len(words & set(normalize(entry.get("line", "")).split())), entry)
               for entry in eli]
    score, entry = max(reversed(matches), key=lambda item: item[0])
    if score == 0:
        # An immediate reference to "that" can refer to the last Eli line,
        # but never guess a remote or ambiguous topic from distant history.
        if not (history[-1].get("speaker") == "Eli" and re.search(
                r"\byou\b.{0,50}\b(?:brought (?:that|it|this) up|said (?:that|this)|mentioned (?:that|this))\b",
                request, re.I)):
            return {}
        entry = eli[-1]
    return {"type": "eli_prior_statement_reference", "speaker": "Eli",
            "statement": entry.get("line", ""), "turn": entry.get("turn")}


def contradicts_provenance(speech, evidence):
    if evidence.get("type") == "verified_eli_repetition":
        return bool(re.search(r"\bi\s+(?:didn['’]t|did not|haven['’]t|have not|never)\s+repeat"
                              r"|\byou(?:['’]re| are| keep| have|['’]ve)\s+repeat", speech, re.I))
    if evidence.get("type") == "eli_prior_statement_reference":
        return bool(re.search(r"\bi\s+(?:didn['’]t|did not|never|haven['’]t|have not)\s+"
                              r"(?:say|bring|mention|ask|suggest|introduce)"
                              r"|\bwhat\b[^.!?]{0,45}\bare you talking about\b", speech, re.I))
    return False


class NeutralSceneBackend(RecoveryBackend):
    """One scene-author call normally; bounded repair for exact repeated speech."""
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.profile = "neutral_scene_dualpass"
        self.last_model_calls = 0
        self.last_plan_trace = {}

    def _scene_proposal(self, messages):
        return super().plan_goals(messages)

    def _action_proposal(self, messages):
        return super().plan_goals(messages)

    def plan_goals(self, messages, *, on_speech=None):
        self.last_model_calls = 0
        self.last_plan_trace = {}
        try:
            supplied = json.loads(messages[-1]["content"])
        except (KeyError, TypeError, ValueError):
            scene = self._scene_proposal(messages)
            self.last_model_calls = 1
            self.last_plan_trace = {"scene_author": scene}
            return scene
        room = supplied.get("Eli_room", {})
        request_text = supplied.get("latest_line", {}).get("line", "")
        explicit_request = is_explicit_physical_request(request_text)
        if explicit_request:
            # A direct command does not need a preliminary dialogue vote.
            # The action planner itself writes Eli's brief in-character line.
            scene = {"kind": "skipped_explicit_player_command", "speech": "", "emotion": None, "goals": []}
            self.last_plan_trace = {
                "scene_author_skipped": "explicit_player_action_request",
                "routing": "single_pass_action_planner",
            }
        else:
            evidence = dialogue_provenance(supplied.get("recent_dialogue", []), request_text)
            if evidence:
                # The application, not the model, identifies the speaker of the
                # matching history entry. It is evidence of speech, not of truth.
                supplied["verified_dialogue_reference"] = evidence
                messages = [dict(message) for message in messages]
                messages[-1]["content"] = json.dumps(supplied, ensure_ascii=False, separators=(",", ":"))
                messages[0]["content"] += (
                    "\nThe verified_dialogue_reference is transcript evidence. Own the "
                    "identified prior statement, acknowledge verified repetition, answer the "
                    "latest question, and distinguish speculation from facts. Do not deny "
                    "the recorded statement or blame Operator for it.")
            scene = self._scene_proposal(messages)
            self.last_model_calls = 1
            if not isinstance(scene, dict):
                scene = {"kind": "clarify", "speech": "I'm not sure I understand. Could you explain that a little more?",
                         "emotion": "cautious", "goals": []}
            self.last_plan_trace = {"scene_author": dict(scene)}
            if evidence:
                self.last_plan_trace["verified_dialogue_reference"] = evidence
            if scene.get("kind") in ("conversation", "clarify") and scene.get("goals") == []:
                previous = [entry.get("line", "") for entry in supplied.get("recent_dialogue", [])
                            if entry.get("speaker") == "Eli"]
                normalize = lambda value: " ".join(re.findall(r"\w+", str(value).casefold()))
                draft = normalize(scene.get("speech", ""))
                repeats = {normalize(line) for line in previous if normalize(line)}
                if ((len(draft.split()) >= 8 and draft in repeats)
                        or contradicts_provenance(str(scene.get("speech", "")), evidence)):
                    # A repeated draft never becomes a second action-authorizing pass.
                    repair = [dict(message) for message in messages]
                    repair[0]["content"] += (
                         "\nYour draft repeated a previous Eli reply or contradicted the transcript. Answer ONLY the latest "
                        "Operator line with a new, relevant response. Own your prior words; "
                        "do not attribute them to Operator. Conversation only, goals=[].")
                    revised = self._scene_proposal(repair)
                    self.last_model_calls += 1
                    self.last_plan_trace["repeat_repair"] = revised
                    if (isinstance(revised, dict) and revised.get("kind") in ("conversation", "clarify")
                            and revised.get("goals") == [] and normalize(revised.get("speech", ""))
                            and normalize(revised.get("speech", "")) not in repeats
                            and not contradicts_provenance(str(revised.get("speech", "")), evidence)):
                        scene = revised
                    else:
                        scene = {"kind": "conversation", "goals": [], "emotion": "cautious",
                                 "speech": ("You're right, I repeated myself. Sorry."
                                            if evidence.get("type") == "verified_eli_repetition" else
                                            "I did say that. I may have been mistaken."
                                            if evidence.get("type") == "eli_prior_statement_reference" else
                                            "Sorry, I'm repeating myself. What were you asking me?")}
            if scene.get("kind") != "action":
                if is_remote_display_location_correction(request_text):
                    scene["speech"] = acknowledge_remote_display_correction(
                        scene.get("speech", ""), room)
                    self.last_plan_trace["remote_display_correction_repaired"] = True
                return scene
        context = {
            "operator_request": request_text,
            "visible_object_catalog": room.get("objects", {}),
            "inventory": room.get("inventory", []),
            "physical_conditions": room.get("conditions", {}),
            "confirmed_events": supplied.get("Eli_confirmed_events", []),
            "confirmed_code": supplied.get("confirmed_code", ""),
            "recent_dialogue": supplied.get("recent_dialogue", [])[-8:],
            "scene_author_voice": str(scene.get("speech", ""))[:260],
            "scene_author_kind": scene.get("kind", "skipped_explicit_player_command"),
            "scene_author_emotion": scene.get("emotion") or "cautious",
        }
        catalog = context["visible_object_catalog"]
        aliases = {}
        if (re.search(r"\b(?:handheld\s+)?torch\b|\bhand\s+torch\b|\blight\s+stick\b", request_text, re.I)
                and "flashlight" in catalog and catalog["flashlight"].get("visible") is True
                and (catalog["flashlight"].get("can_take") is True
                     or catalog["flashlight"].get("held") is True)):
            aliases.update({"torch": "flashlight", "handheld torch": "flashlight", "hand torch": "flashlight",
                            "light stick": "flashlight"})
        if (re.search(r"\b(?:electrical controls?|power controls?|breaker panel|power panel|breaker switch)\b", request_text, re.I)
                and "breaker_box" in catalog and catalog["breaker_box"].get("visible") is True):
            aliases.update({"electrical controls": "breaker_box", "power controls": "breaker_box",
                            "breaker panel": "breaker_box", "power panel": "breaker_box",
                            "breaker switch": "breaker_box"})
        if aliases:
            context["canonical_aliases"] = aliases
            # Keep the original request verbatim, but offer a second reading
            # with only catalog-grounded noun phrases resolved. No verb,
            # negation, sequence, or permission is added by this adapter.
            if explicit_request:
                alias_pattern = r"\b(?:" + "|".join(
                    re.escape(alias) for alias in sorted(aliases, key=len, reverse=True)
                ) + r")\b"
                context["grounded_request"] = re.sub(
                    alias_pattern,
                    lambda match: aliases[match.group(0).lower()].replace("_", " "),
                    request_text, flags=re.I)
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
        action_plan = self._action_proposal(action_messages)
        self.last_model_calls += 1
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
                requested_state = requested_flashlight_state(request_text)
                original_goals = list(goals)
                goals = [goal for goal in goals if not (
                    isinstance(goal, dict) and goal.get("action") == "use"
                    and goal.get("target") == "flashlight"
                    and goal.get("argument") in ("on", "off")
                    and goal.get("argument") != requested_state)]
                if goals != original_goals:
                    action_plan["goals"] = goals
                    action_plan["speech"] = remove_unrequested_flashlight_state_claim(
                        str(action_plan.get("speech", "")))
                    self.last_plan_trace["removed_unrequested_flashlight_state"] = True
                    if not goals:
                        action_plan = {
                            "kind": "clarify",
                            "speech": "I can handle that, but I won't change the flashlight's state unless you ask me to.",
                            "emotion": "cautious", "goals": [],
                        }
                    elif not str(action_plan.get("speech", "")).strip():
                        action_plan["speech"] = "I'll pick up the flashlight."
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
        if isinstance(action_plan, dict) and action_plan.get("kind") == "clarify":
            speech = str(action_plan.get("speech", "")).strip()
            if speech and "?" not in speech:
                if re.search(r"\b(?:don't|do not)\s+see\b", speech, re.I):
                    speech = speech.rstrip(".! ") + ". Where should I look?"
                else:
                    speech = speech.rstrip(".! ") + ". Could you clarify?"
                action_plan["speech"] = speech
        self.last_plan_trace["action_planner"] = action_plan
        return action_plan


class NeutralSceneCandidate(RecoveryAgent):
    def __init__(self, backend, store, personality_path):
        if backend.exact_context:
            raise ValueError("Neutral scene cannot use exact historical context")
        super().__init__(backend, store, personality_path)
        self.original = NeutralSceneAgent(
            backend.original, store, personality_path.with_name("eli_grounded.json")
        )
