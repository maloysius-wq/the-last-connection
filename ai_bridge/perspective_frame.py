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
