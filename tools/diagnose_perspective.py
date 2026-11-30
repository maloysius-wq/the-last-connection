"""Actual GGUF diagnostic, never executes proposed actions or mutates game saves."""
import argparse
from copy import deepcopy
from dataclasses import asdict
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import time
from urllib.request import Request, urlopen
from ai_bridge.agent import SessionStore
from ai_bridge.recovery import RecoveryAgent, RecoveryBackend
from ai_bridge.recovery_54b8.goals import GOAL_SCHEMA
from ai_bridge.perspective_frame import FRAME_SCHEMA, frame_messages, render_messages, writer_messages

ROOT = Path(__file__).resolve().parents[1]
WORLD = json.loads((ROOT / "tests/fixtures/recovery_dialogue_1796055767.json").read_text())["world"]
CASES = [
    ("greeting", [], "Hello Eli."),
    ("remote_report", [{"role": "user", "content": "Hello Eli."}, {"role": "assistant", "content": "Who are you?"}],
     "I'm also stuck somewhere. I can see you on a screen in my room, you're in a dark room with a few things in it. How did you get there?"),
    ("other_report", [], "I am in a different room with a radio and a red chair. I can hear you through the radio. Can you tell me what you remember?"),
    ("compound", [], "Pick up the flashlight, turn it on, and restore power."),
    ("hypothetical", [], "What would happen if you tried opening the door? Don't actually do it."),
]
NEUTRAL = "Summarize the current speaker's statement and question in third person. Identify who is where, what each person claims to perceive, and what the speaker asks. Do not roleplay or invent anything."
PLAIN = "You are Eli, a frightened person trapped in a maintenance room, speaking to a stranger through a speaker. You do not remember how you got here. The stranger is elsewhere. You know only your own observations and what the stranger tells you. Respond naturally to their actual question in first person. Do not invent prior actions. Keep replies brief."

def call(messages, schema, seed):
    payload = {"model": "tlc-eli", "messages": messages, "stream": False,
               "temperature": 0.1, "seed": seed, "max_tokens": 620 if schema else 180}
    if schema:
        payload["response_format"] = {"type": "json_schema", "schema": schema}
    start = time.monotonic()
    with urlopen(Request("http://127.0.0.1:8877/v1/chat/completions",
                         json.dumps(payload).encode(), {"Content-Type": "application/json"}), timeout=300) as response:
        reply = json.load(response)
    value = reply["choices"][0]["message"]["content"]
    return {"output": json.loads(value) if schema else value,
            "usage": reply.get("usage"), "elapsed_ms": round((time.monotonic()-start)*1000)}

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--variant", choices=["neutral", "plain", "recovery", "frame", "render", "writer", "grounded_conversation", "grounded_actions"], required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.variant.startswith("grounded_"):
        integrated(args.variant, args.output)
        return
    results = []
    with TemporaryDirectory() as folder:
        agent = RecoveryAgent(RecoveryBackend(), SessionStore(Path(folder)), ROOT / "data/characters/eli.json")
        evidence = agent.original._perceived_world(WORLD)
        for name, history, latest in CASES:
            if args.variant in ("neutral", "plain", "writer") and name in ("compound", "hypothetical"):
                continue
            if args.variant == "writer":
                meaning = {"greeting": "", "remote_report": "The player says they are trapped in a separate room and see Eli on a screen there. They ask how Eli arrived in his room.", "other_report": "The player says they are in a separate room with a radio and a red chair, hear Eli through that radio, and ask what Eli remembers."}[name]
                messages, schema = writer_messages(history, latest, evidence, {"player_report": meaning, "player_request": "conversation"}), None
            elif args.variant == "recovery":
                messages = agent.original._messages({"history": history, "facts": []}, latest, goal=True, world=WORLD)
                schema = GOAL_SCHEMA
            elif args.variant in ("frame", "render"):
                messages, schema = frame_messages(history, latest, evidence), FRAME_SCHEMA
            else:
                system = NEUTRAL if args.variant == "neutral" else PLAIN + "\nEli's observations: " + json.dumps(evidence)
                messages, schema = [{"role": "system", "content": system}] + history + [{"role": "user", "content": latest}], None
            for seed in (42, 73) if name in ("remote_report", "other_report") else (42,):
                result = call(messages, schema, seed)
                row = {"variant": args.variant, "case": name, "seed": seed, "input": latest, **result}
                if args.variant == "render" and result["output"]["kind"] in ("conversation", "clarify"):
                    row["rendered"] = call(render_messages(history, latest, evidence, result["output"]), None, seed)
                results.append(row)
                print(json.dumps(row, ensure_ascii=False), flush=True)
                args.output.write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")


def integrated(variant, output):
    """Exercise the actual production adapter, not a supplied correct summary."""
    prior = [{"role": "user", "content": "Hello Eli."},
             {"role": "assistant", "content": "Who are you? And why are you calling me from here?"}]
    conversation = [
        ("greeting", [], "Hello Eli.", [], {}),
        ("remote_report_exact", prior, "I'm also stuck somewhere.  I can see you on a screen in my room, you're in a dark room with a few things in it.  How did you get there?", [], {}),
        ("introduction", prior, "I'm Alex. Someone told me to help you escape. I'm stuck in a different room myself.", [], {}),
        ("radio_report", [], "I am in a different room with a radio and a red chair. I can hear you through the radio. Can you tell me what you remember?", [], {}),
        ("remote_ownership", [], "I have a flashlight on my desk here, but I can't reach your room. What do you have near you?", [], {}),
        ("correction", prior + [{"role": "user", "content": "There is a screen in my room."},
             {"role": "assistant", "content": "I don't see a screen."}],
             "No, it's in my room, not yours. I can see you on it. Are you hurt?", [], {}),
        ("personal", prior, "You sound scared. Are you okay? We can figure this out together.", [], {}),
        ("hypothetical", [], "What would happen if you tried opening the door? Don't actually do it.", [], {}),
        ("room_description", [], "What can you see around you right now?", [], {}),
    ]
    actions = [
        ("compound", [], "Pick up the flashlight, turn it on, and restore power.", [], {}),
        ("indirect", [], "It's so dark in there. Could you get that handheld light on the desk working?", [], {}),
        ("status_only", [], "Is your door locked? Don't try to open it.", [], {}),
        ("lock_check", [], "Can you go check whether that door is locked? Don't open it.", [], {}),
        ("remote_only", [], "I'll pick up the flashlight on my own desk. You stay where you are.", [], {}),
        ("unread_note", [], "What does that note say?", [], {"note": True}),
        ("known_code", [{"role": "user", "content": "Read the note."}, {"role": "assistant", "content": "It says RESET SEQUENCE 4317."}],
         "Okay, try that code.", [{"action": "inspect", "target": "maintenance_note", "success": True,
                                 "description": "RESET SEQUENCE 4317"}], {"note": True, "focus": "maintenance_note"}),
        ("unknown_code", [], "Try the code.", [], {}),
        ("followup", [{"role": "user", "content": "Grab the flashlight."}, {"role": "assistant", "content": "I've got it."}],
         "Now switch it on.", [{"action": "take", "target": "flashlight", "success": True,
                               "description": "Eli picked up the flashlight."}], {"held": True, "focus": "flashlight"}),
    ]
    cases = conversation if variant == "grounded_conversation" else actions
    results = []
    with TemporaryDirectory() as folder:
        store = SessionStore(Path(folder))
        agent = RecoveryAgent(RecoveryBackend(perspective_frame=True), store, ROOT / "data/characters/eli.json")
        for name, history, latest, facts, modifiers in cases:
            world = deepcopy(WORLD)
            if modifiers.get("note"):
                world["lights_on"] = True
                world["objects"]["maintenance_note"] = {"visible": True, "reachable": True, "can_take": False,
                                                         "description": "A paper maintenance note on the wall."}
            if modifiers.get("held"):
                world["inventory"] = ["flashlight"]
                world["actor_at"] = "desk"
                world["objects"]["flashlight"]["description"] = "A metal flashlight in Eli's hand."
            state = {"history": history, "facts": facts}
            if modifiers.get("focus"):
                state["goal_focus"] = modifiers["focus"]
            store.save(name, state)
            start = time.monotonic()
            decision = agent.decide(name, latest, world)
            trace = [json.loads(line) for line in store.trace_path(name).read_text().splitlines()]
            row = {"variant": variant, "case": name, "input": latest, "decision": asdict(decision),
                   "elapsed_ms": round((time.monotonic()-start)*1000),
                   "trace": [e for e in trace if e["kind"] in ("goal_model_proposal", "goal_dialogue_render", "goal_decision")]}
            results.append(row)
            print(json.dumps(row, ensure_ascii=False), flush=True)
            output.write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
        # Structural gates do not pretend to score natural-language quality.
        if variant == "grounded_conversation":
            for row in results:
                assert not row["decision"]["actions"], row["case"] + ": unauthorized action"
                assert row["decision"]["speech"], row["case"] + ": empty reply"
        else:
            expected = {
                "compound": [("use", "flashlight", "on"), ("use", "breaker_box", "")],
                "indirect": [("use", "flashlight", "on")],
                "status_only": [], "lock_check": [("inspect", "exit_door", "")],
                "remote_only": [], "unread_note": [("inspect", "maintenance_note", "")],
                "known_code": [("enter_code", "keypad", "4317")], "unknown_code": [],
                "followup": [("use", "flashlight", "on")]
            }
            for row in results:
                actual = [(g["action"], g["target"], g["argument"]) for g in row["decision"]["actions"]]
                if row["case"] in ("compound", "indirect") and actual[:1] == [("take", "flashlight", "")]:
                    actual = actual[1:]
                assert actual == expected[row["case"]], (row["case"], actual, expected[row["case"]])

if __name__ == "__main__":
    main()
