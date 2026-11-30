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
