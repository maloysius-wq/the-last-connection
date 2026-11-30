"""Actual GGUF diagnostic, never executes proposed actions or mutates game saves."""
import argparse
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
    parser.add_argument("--variant", choices=["neutral", "plain", "recovery", "frame", "render", "writer"], required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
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

if __name__ == "__main__":
    main()
