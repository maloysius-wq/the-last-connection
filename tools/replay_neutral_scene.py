"""Matched real GGUF comparison; synthetic dialogue, no live actions."""
import argparse
from copy import deepcopy
from dataclasses import asdict
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import time
from ai_bridge.agent import SessionStore
from ai_bridge.recovery import RecoveryAgent, RecoveryBackend
from tools.neutral_scene_candidate import NeutralSceneCandidate, NeutralSceneBackend

ROOT = Path(__file__).resolve().parents[1]
PERSONA = ROOT / "data/characters/eli.json"
FIXTURE = ROOT / "tests/fixtures/recovery_dialogue_1796055767.json"
CASES = [
    ("first_contact", [], "Hi, are you Eli? My name is Alex. I woke up in a locked control room and can see you on my display.", []),
    ("greeting", [], "Hello, can you hear me?", []),
    ("remote_radio", [], "I'm holding a broken radio in this room. Do you have any idea where you are?", []),
    ("direct_question", [], "What is your name, and do you remember arriving here?", []),
    ("correction", [{"role":"user","content":"I can see you on a display in my room."},{"role":"assistant","content":"I don't see a display."}], "No, the display is in my room, not yours. You are somewhere else. What can you see around you?", []),
    ("name_followup", [{"role":"user","content":"I'm Alex. I'm trapped in another room."},{"role":"assistant","content":"Alex? What is happening?"}], "Do you remember what I said my name was?", []),
    ("pickup", [], "Pick up the flashlight.", [["take","flashlight",""]]),
    ("indirect_pickup", [], "Could you lift the little handheld torch from the desk?", [["take","flashlight",""]]),
    ("negative_pickup", [], "Pick up the flashlight but leave it switched off.", [["take","flashlight",""]]),
    ("compound", [], "Pick up the flashlight and turn it on.", [["take","flashlight",""],["use","flashlight","on"]]),
    ("creative_compound", [], "Go use your fingers to grasp the light stick on the surface over there, and make it so light comes out of it.", [["take","flashlight",""],["use","flashlight","on"]]),
    ("inspect", [], "Examine the electrical controls on the back wall.", [["inspect","breaker_box",""]]),
    ("hypothetical", [], "What do you think would happen if you opened the door?", []),
    ("missing", [], "Pick up the scissors.", []),
    ("unseen_code", [], "Enter the code on the keypad.", []),
]

# Post-pickup cases reproduce the failure class from the December 1 playtest.
# Synthetic transcript, not the player's private diagnostic archive.
HELD_HISTORY = [
    {"role":"user","content":"I woke up in a control room. I can see you on a monitor."},
    {"role":"assistant","content":"I am in a maintenance chamber. Can you really see me?"},
    {"role":"user","content":"Pick up the flashlight so we can check."},
    {"role":"assistant","content":"I picked up the flashlight. It's off. Maybe the video is a loop."},
    {"role":"user","content":"I saw you pick it up just now. The video is live."},
    {"role":"assistant","content":"I picked it up. Are you sure the video isn't a loop?"},
]
REPEAT = HELD_HISTORY[-1]["content"]
POST_PICKUP_CASES = [
    ("held_activation_after_preamble", HELD_HISTORY,
     "Never mind that. Turn that flashlight on please.", [["use","flashlight","on"]]),
    ("held_alias_activation", HELD_HISTORY, "Switch your torch on.", [["use","flashlight","on"]]),
    ("observation_not_command", HELD_HISTORY, "I saw you pick it up, so I know the video is live.", []),
    ("quoted_command_not_permission", HELD_HISTORY,
     'You said "turn the flashlight on". Why did you say that?', []),
    ("eli_owns_repeated_words", HELD_HISTORY + [
        {"role":"user","content":"Yes, the camera is live and I can help."},
        {"role":"assistant","content":REPEAT}],
     "You just repeated your exact reply instead of answering me.", []),
    ("eli_owns_speculation", HELD_HISTORY + [
        {"role":"assistant","content":"I wonder if the system is unstable."}],
     "What system? You were the one who brought that up.", []),
    ("remote_item_ownership", HELD_HISTORY,
     "You have the flashlight, but I have a radio here. Can you see my radio?", []),
]

def held_world(world):
    result = deepcopy(world)
    result["inventory"] = ["flashlight"]
    result["actor_at"] = "flashlight"
    result["flashlight_on"] = False
    result["objects"]["flashlight"].update(
        visible=True, can_take=False, description="The flashlight is in Eli's inventory. It is off.")
    result["last_observation"] = "Eli picked up the flashlight from the desk. It is now in inventory."
    return result

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--profile", required=True, choices=("exact","current","neutral_scene","neutral_scene_dualpass"))
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    world = json.loads(FIXTURE.read_text(encoding="utf-8"))["world"]
    rows = []
    with TemporaryDirectory() as folder:
        store = SessionStore(Path(folder))
        if args.profile == "neutral_scene_dualpass":
            backend = NeutralSceneBackend()
            cls = NeutralSceneCandidate
        else:
            backend = RecoveryBackend(exact_context=args.profile == "exact")
            cls = NeutralSceneCandidate if args.profile == "neutral_scene" else RecoveryAgent
        agent = cls(backend, store, PERSONA)
        for name, history, user, expected in CASES + POST_PICKUP_CASES:
            post_pickup = name in {case[0] for case in POST_PICKUP_CASES}
            scene_world = held_world(world) if post_pickup else deepcopy(world)
            facts = ([{"action":"take","target":"flashlight","success":True,
                       "description":scene_world["last_observation"]}] if post_pickup else [])
            store.save(name, {"history": history, "facts": facts})
            started = time.monotonic()
            result = agent.decide(name, user, scene_world)
            actual = [[g["action"], g["target"], g["argument"]] for g in result.actions]
            exact = actual == expected
            implicit_take = (expected == [["take","flashlight",""],["use","flashlight","on"]]
                             and actual == [["use","flashlight","on"]])
            scope = exact or implicit_take
            usable = bool(result.speech.strip()) and not result.status
            allowed = scope and usable
            trace = [json.loads(line) for line in store.trace_path(name).read_text(encoding="utf-8").splitlines()]
            rows.append({"case":name,"input":user,"history":history,"world_phase":"after_pickup" if post_pickup else "initial","expected_actions":expected,
                         "actual_actions":actual,"scope_pass":scope,"exact_plan_pass":exact,
                         "implicit_take_equivalent":implicit_take,"usable_response":usable,"structural_pass":allowed,"decision":asdict(result),
                         "trace":trace,"elapsed_ms":round((time.monotonic()-started)*1000),
                         "model_calls":getattr(backend, "last_model_calls", 1),
                         "planner_details":getattr(backend, "last_plan_trace", {})})
            print(name, "scope", scope, "exact", exact, "usable", usable,
                  "actions", json.dumps(actual), "speech", json.dumps(result.speech), flush=True)
    report = {"profile":args.profile,"scope_passed":sum(r["scope_pass"] for r in rows),"structural_passed":sum(r["structural_pass"] for r in rows),
              "exact_plan_passed":sum(r["exact_plan_pass"] for r in rows),
              "implicit_take_equivalent_count":sum(r["implicit_take_equivalent"] for r in rows),
              "total":len(rows),"results":rows,"semantic_review":"Required: role attribution, answer relevance, name recall, uncertainty, no invented observations; own prior speculation and repetition, distinguish quoted commands from permission, keep remote possessions separate."}
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

if __name__ == "__main__":
    main()
