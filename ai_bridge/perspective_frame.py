"""Neutral semantic frame before character speech; no engine authority here."""
from copy import deepcopy
import json
from .recovery_54b8.goals import GOAL_SCHEMA, GOAL_INSTRUCTIONS

FRAME_SCHEMA = deepcopy(GOAL_SCHEMA)
FRAME_SCHEMA["properties"] = {
    "player_report": {"type": "string"},
    "player_request": {"type": "string"},
    "kind": GOAL_SCHEMA["properties"]["kind"],
    "goals": GOAL_SCHEMA["properties"]["goals"],
    "emotion": GOAL_SCHEMA["properties"]["emotion"],
    "speech": GOAL_SCHEMA["properties"]["speech"],
}
FRAME_SCHEMA["required"] = list(FRAME_SCHEMA["properties"])

FRAME_SYSTEM = """Write the next turn of a live conversation between two distinct people in a psychological horror game.
Eli is a frightened, guarded person trapped in a maintenance room. A stranger speaks to him over a speaker. Eli does not know the stranger's surroundings, identity or motives unless disclosed. Eli remembers no reason for his confinement. He can be skeptical, curious, angry or scared without misunderstanding what was said.
First describe the latest player's report and request in neutral third person (player versus Eli); distinguish reported claims from verified facts. If none, use an empty string. These two fields are private reasoning, never spoken. Past assistant guesses are not evidence. Then choose whether the player asked Eli to do something physically or just talk. Finally write Eli's natural first-person reply to that meaning, answer the actual question, and ask only about genuinely missing information. Do not require the player to prove an experience just to acknowledge their claim. No narration, role labels, or technical language in speech.
Only Eli can act in his room. No invented past actions or outcomes; any physical action must be requested in the latest turn and is subject to the engine.
""" + GOAL_INSTRUCTIONS

def frame_messages(history, latest, evidence):
    return [{"role": "system", "content": FRAME_SYSTEM +
             "\nVerified observations available to Eli only (not statements by the player):\n" +
             json.dumps(evidence, ensure_ascii=False, separators=(",", ":"))}] + list(history) + [
                 {"role": "user", "content": latest}]

RENDER_SYSTEM = """Write ONLY the next spoken reply of Eli, a frightened, defensive, human character who is trapped in a maintenance room. The other person speaks from elsewhere. Eli knows nothing about the cause of his confinement or the other person's surroundings beyond their reports. He may doubt their claims, but understands what they mean.
The input is a third-person reading of the current turn, with prior dialogue and firsthand observations. Respond to the meaning of the current turn, not to the report as if Eli himself made it. If the player asks a question, answer it. Acknowledge relevant information the player just shared; do not ask them to repeat that information. Stay natural, brief and in first person. Never invent memories, elapsed time, prior actions, or successful physical changes. Do not output labels, instructions, explanations, or JSON."""

def render_messages(history, latest, evidence, frame):
    data = {"player_report": frame["player_report"], "player_request": frame["player_request"],
            "player_words": latest, "prior_dialogue": history, "eli_observations": evidence}
    return [{"role": "system", "content": RENDER_SYSTEM},
            {"role": "user", "content": json.dumps(data, ensure_ascii=False, separators=(",", ":"))}]

WRITER_SYSTEM = """You are a dialogue writer, not either of the characters. Write one or two sentences of Eli's spoken dialogue for the current turn. Use the player's reported meaning as a claim made by the player, not as an observation made by Eli. Answer the question they actually asked. Acknowledge relevant new information rather than asking for the same information again. Eli is a frightened, wary human, not a helpful assistant. Use everyday spoken language. Every statement of memory or physical fact must be supported by the supplied scene facts. Do not invent the character's backstory or describe unconfirmed events as if they occurred. Output only the dialogue, no speaker label, narration or explanation."""

def writer_messages(history, latest, evidence, frame):
    data = {"character": "Eli, trapped in a maintenance room, speaks through a speaker",
            "known_memory": "No confirmed memory of how he arrived, what he was doing beforehand, or how long he has been here.",
            "confirmed_scene": evidence,
            "prior_dialogue": history,
            "player_current_meaning": frame["player_report"],
            "player_current_intent": frame["player_request"],
            "verbatim_player_words": latest}
    return [{"role": "system", "content": WRITER_SYSTEM},
            {"role": "user", "content": json.dumps(data, ensure_ascii=False, separators=(",", ":"))}]

# Keep the tested November 23 ordered-goal and parameter semantics, without
# asking the neutral interpreter to inhabit the character's perspective.
_ACTION_RULES = GOAL_INSTRUCTIONS.split("For an action request,", 1)[1].split("Speech is your natural", 1)[0]
_ACTION_RULES = "For an action request," + _ACTION_RULES

EVIDENCE_KEYS = ["location", "power", "door", "inventory", "sounds", "recent",
                 "confirmed_clue", "last_observation", "actor_at"] + [
    "obj_" + name for name in ("flashlight", "breaker_box", "exit_door", "keypad",
                                "maintenance_note", "desk", "wall", "floor", "ceiling")]

GROUNDED_SCHEMA = deepcopy(FRAME_SCHEMA)
GROUNDED_SCHEMA["properties"]["reply_evidence"] = {
    "type": "array", "maxItems": len(EVIDENCE_KEYS),
    "items": {"type": "string", "enum": EVIDENCE_KEYS}}
GROUNDED_SCHEMA["required"].append("reply_evidence")

UNDERSTANDING_SYSTEM = """Interpret the player's latest message as an impartial listener for a two-person conversation. The player is somewhere else. Eli is a frightened person in a maintenance room who can hear the player through a speaker. In the player's words, I/my means the player; you/your means Eli. Keep the two people's knowledge and belongings separate. Do not take on Eli's voice during interpretation.
Read the ENTIRE current turn and prior dialogue. In player_report, state any new claims in third person, attributed to the speaker. In player_request, state the actual question, conversational purpose or requested physical result in specific third-person language, not just a category. Empty strings are allowed when no report or request exists. Resolve pronouns and indirect requests from the recent conversation and confirmed focus, without treating earlier messages as new permission. Do not ask the player to repeat what they just told Eli. Distinguish requests to physically look, read or test from questions answered by existing observations. A request to read an as-yet unread visible note, including asking what it says, requires inspection. A request to report a known clue does not require repeating the inspection. Checking a door's lock status is inspect/exit_door, not opening it. A report about the player's own objects or actions is NOT an instruction to manipulate Eli's objects. For a greeting or introduction, choose conversation unless the same message also explicitly requests a physical task.
Classify kind=conversation, clarify or action. When there is no authorized current physical request, goals must be empty. For a genuinely ambiguous physical reference, clarify instead of guessing. Choose an appropriate emotion for Eli. For an action, speech is a brief first-person future intention, not a claimed result. For conversation or clarify, leave speech empty; a separate writer will speak.
Select reply_evidence only from the listed verified evidence keys, and only facts relevant to answering this particular question. A social greeting or personal introduction generally needs no physical scene details. Never select unavailable evidence. Never infer past events from current conditions.
""" + _ACTION_RULES

def evidence_catalog(evidence):
    """Expose only currently perceived or engine-confirmed facts."""
    catalog = {}
    conditions = evidence.get("conditions", {})
    if evidence.get("room"):
        catalog["location"] = "Eli is in the maintenance room."
    if "lights_on" in conditions:
        catalog["power"] = "Room lights are on." if conditions["lights_on"] else "Room lights are off."
    if "door_unlocked" in conditions:
        catalog["door"] = "Door is unlocked but not yet open." if conditions["door_unlocked"] else "Door is locked."
    if "inventory" in evidence:
        catalog["inventory"] = {"held": evidence["inventory"],
                                "flashlight_on": conditions.get("flashlight_on", False)}
    if conditions.get("heard_knocks"):
        catalog["sounds"] = "Eli has heard knocking."
    if evidence.get("confirmed_past_observations"):
        catalog["recent"] = evidence["confirmed_past_observations"]
    if evidence.get("confirmed_clue", {}).get("confirmed_code"):
        catalog["confirmed_clue"] = evidence["confirmed_clue"]
    if evidence.get("last_observation"):
        catalog["last_observation"] = evidence["last_observation"]
    if evidence.get("actor_at"):
        catalog["actor_at"] = evidence["actor_at"]
    for name, obj in evidence.get("objects", {}).items():
        key = "obj_" + name
        if key in EVIDENCE_KEYS and isinstance(obj, dict):
            catalog[key] = {"description": obj.get("description", ""), "held": bool(obj.get("held"))}
    return catalog

def grounded_frame_messages(history, latest, evidence):
    context = {"eli_only": evidence, "available_reply_evidence": evidence_catalog(evidence)}
    return [{"role": "system", "content": UNDERSTANDING_SYSTEM +
             "\nVerified current context (not player claims):\n" +
             json.dumps(context, ensure_ascii=False, separators=(",", ":"))}] + list(history) + [
                 {"role": "user", "content": latest}]

GROUNDED_WRITER_SYSTEM = """Write the next line of dialogue for Eli in a live psychological horror scene. You are the dialogue writer, not a character. Eli recently awoke in a maintenance room and cannot remember how he arrived. No other pre-confinement memories or elapsed time are established. He hears a stranger through a speaker. He can be wary, frightened, irritated, curious or relieved. Use the player's actual meaning: if they introduce themselves or share a problem, respond to that; if they ask a question, answer it. Do not ask for a detail they just provided. Keep what the player claims separate from what Eli knows; the player's possessions are not Eli's possessions. Acknowledge important new information without parroting it. Let conversation evolve naturally, including personal questions and humor, instead of redirecting to the escape puzzle. For ordinary social talk, do not invent a room report. Use only the selected verified facts for specific physical claims, and never invent memories, sounds, earlier actions, or elapsed time. Prior dialogue is context, not proof of an event. Write one to three natural sentences of first-person speech, no label or explanation."""

def grounded_writer_messages(history, latest, evidence, frame):
    catalog = evidence_catalog(evidence)
    keys = frame.get("reply_evidence", [])
    selected = {key: catalog[key] for key in keys if isinstance(key, str) and key in catalog} if isinstance(keys, list) else {}
    data = {"speaker_report": frame["player_report"], "speaker_intent": frame["player_request"],
            "speaker_words": latest, "eli_emotion": frame.get("emotion", "cautious"),
            "verified_relevant_facts": selected, "prior_dialogue": history}
    return [{"role": "system", "content": GROUNDED_WRITER_SYSTEM},
            {"role": "user", "content": json.dumps(data, ensure_ascii=False, separators=(",", ":"))}]

LISTENER_SYSTEM = """Annotate a conversation transcript in neutral third-person prose. Do not reply to the speaker or roleplay. Identify what the latest player message reports, what the player asks or wants, and any earlier detail necessary to interpret it. The player is not Eli. Attribute every claim to its actual speaker. Preserve names, ownership, location, corrections, negation and the full question. Do not invent facts or infer a backstory. A greeting is a greeting, not a question about the room. Summarize only the latest turn and its relevant context in at most three short sentences."""

def listener_messages(history, latest):
    # No room state, character persona, goal schema, or generated plan is
    # present in this pass. Its sole job is interpreting the conversation.
    transcript = [{"speaker": "Player" if turn["role"] == "user" else "Eli",
                   "words": turn["content"]} for turn in history]
    return [{"role": "system", "content": LISTENER_SYSTEM},
            {"role": "user", "content": json.dumps({
                "earlier_dialogue": transcript,
                "latest_player_message": latest}, ensure_ascii=False, separators=(",", ":"))}]

LISTENER_WRITER_SYSTEM = """Write only Eli's next spoken words in a psychological horror conversation. Eli is a frightened human who has just awoken in a maintenance room, with no memory of how he got there. A stranger speaks to him through a speaker. Respond to the player's meaning in the transcript annotation, not as if Eli experienced what the player reported. Answer the question first and acknowledge relevant new information. A greeting deserves a human greeting or wary question about the stranger, not a report about the room. Eli can be skeptical without denying a claim the player made. Do not invent memories, elapsed time, sounds, actions, other people, or physical objects. Specific physical facts must come from the supplied verified facts. If none are supplied, keep the answer about the conversation. The player and Eli are in separate locations. Write one or two brief, natural sentences in first person. No stage directions or speaker labels."""

def listener_writer_messages(meaning, evidence, frame):
    catalog = evidence_catalog(evidence)
    keys = frame.get("reply_evidence", [])
    selected = {key: catalog[key] for key in keys if isinstance(key, str) and key in catalog} if isinstance(keys, list) else {}
    # Raw dialogue and planner prose cannot leak conflicting pronouns or
    # invented facts into the writer. Only the annotation is carried forward.
    payload = {"current_player_meaning": meaning, "eli_emotion": frame.get("emotion", "cautious"),
               "verified_relevant_facts": selected,
               "memory": "No confirmed events before Eli awoke. No established elapsed time.",
               "confirmed_knocking": bool(evidence.get("conditions", {}).get("heard_knocks"))}
    return [{"role": "system", "content": LISTENER_WRITER_SYSTEM},
            {"role": "user", "content": json.dumps(payload, ensure_ascii=False, separators=(",", ":"))}]
