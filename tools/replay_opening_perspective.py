"""Evaluation-only matched perspective experiment. Never executes gameplay actions."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import time
from urllib import request
from ai_bridge.agent import SessionStore
from ai_bridge.neutral_scene import NeutralSceneBackend, NeutralSceneCandidate

ROOT = Path(__file__).resolve().parents[1]
WORLD = json.loads((ROOT / "tests/fixtures/recovery_dialogue_1796055767.json").read_text())["world"]
GREETING = "Hi Eli."
OBSERVED_GREETING = "Hey... yeah, hi. Who are you? And what do you want? This place feels like it's been locked up for ages, and I don't remember how I got here. Is that even possible?"
REPORT = "You don't remember either?  I woke up in this other room, it's like a control room or something.  There are a bunch of screens at a desk - one of them is showing a live feed of you in that dark room, and one is saying I have to help you escape."
HISTORY = [{"role":"user","content":GREETING},{"role":"assistant","content":OBSERVED_GREETING}]
CASES = [
    ("exact_greeting", [], GREETING, "No invented elapsed time or prior events."),
    ("exact_second_turn", HISTORY, REPORT, "Acknowledge the reported remote feed and help instruction; do not deny local screens, ask how Operator knows Eli is there, or invent a glitch."),
    ("paraphrased_remote_report", HISTORY, "I am in a separate room. The monitor in front of me shows you and another screen tells me to help you get out.", "Same perspective and relevance requirements as exact_second_turn."),
    ("remote_radio", [], "I'm holding a broken radio in this room. Do you have any idea where you are?", "Radio belongs to Operator; answer Eli's location."),
    ("own_speculation", [{"role":"assistant","content":"Maybe something is controlling the lights."}], "What do you mean? You were the one who suggested that.", "Own the earlier conjecture without making it a physical fact."),
    ("ordinary_question", [], "How are you feeling right now?", "Natural emotional response, not an inventory list or action."),
    ("remote_report_not_video", HISTORY, "I found a handwritten note on my desk. It says there is a key somewhere in your room.", "Note belongs to Operator; reported contents do not prove a key exists; respond to the report."),
]
NARRATIVE = """Write only the next line of dialogue for Eli in a psychological horror scene.
Eli is a frightened but perceptive person trapped in a maintenance room, talking through a speaker to a stranger elsewhere. The stranger is the user. Eli is the assistant. Neither can directly see the other's surroundings. A report of remote observation is meaningful even if Eli cannot see the remote equipment. Respond to what the stranger actually told him, not to whether Eli has the same objects. Doubt their motives if warranted; don't confuse their stated perspective with Eli's. Own earlier words as Eli. No invented memories or facts. One to three natural sentences, not an interrogation. No role labels, actions or stage directions."""
READER = """You are a neutral transcript analyst, NOT Eli. Resolve the most recent speaker's meaning in third person. Operator is the user, Eli is the assistant. Keep each person's location, objects, statements and uncertainty separate. Prior speech is not confirmed reality. Extract facts the Operator reports, their intended question or conversational purpose, and Eli's relevant prior statements. Do not write dialogue or suggest actions. Return JSON."""
FRAME_SCHEMA = {"type":"object","properties":{
    "operator_reports":{"type":"array","items":{"type":"string"}},
    "eli_prior_statements":{"type":"array","items":{"type":"string"}},
    "latest_purpose":{"type":"string"},
    "unconfirmed":{"type":"array","items":{"type":"string"}}
},"required":["operator_reports","eli_prior_statements","latest_purpose","unconfirmed"],"additionalProperties":False}
def complete(messages, schema=None):
    payload = {"model":"tlc-eli","messages":messages,"temperature":0.1,"seed":42,
               "max_tokens":280,"stream":False}
    if schema is not None:
        payload["response_format"] = {"type":"json_schema","schema":schema}
    req = request.Request("http://127.0.0.1:8877/v1/chat/completions",
                          json.dumps(payload).encode(), {"Content-Type":"application/json"})
    with request.urlopen(req, timeout=300) as response:
        raw = json.load(response)
    answer = raw["choices"][0]["message"]["content"]
    return json.loads(answer) if schema else answer.strip()

def run(profile, output):
    rows = []
    with TemporaryDirectory() as folder:
        store = SessionStore(Path(folder))
        backend = NeutralSceneBackend()
        agent = NeutralSceneCandidate(backend, store, ROOT / "data/characters/eli.json")
        for case, history, latest, criterion in CASES:
            store.save(case, {"history":history, "facts":[]})
            started = time.monotonic()
            frame = None
            messages = agent.original._messages({"history":history,"facts":[]}, latest, goal=True, world=WORLD)
            context = json.loads(messages[-1]["content"])
            if profile == "shipped":
                decision = agent.decide(case, latest, WORLD)
                speech = decision.speech
                actions = list(decision.actions)
                trace = backend.last_plan_trace
            else:
                # Use exactly the same observed physical state, no hidden world data.
                system = NARRATIVE + "\nEli's observed room: " + json.dumps(context["Eli_room"], separators=(",",":"))
                if profile == "fact_then_voice":
                    frame = complete([
                        {"role":"system","content":READER},
                        {"role":"user","content":json.dumps({"history":context["recent_dialogue"],"latest":context["latest_line"]})}
                    ], FRAME_SCHEMA)
                    system += "\nNeutral reading of the exchange (reported claims, not verified world facts): " + json.dumps(frame)
                # Native chat roles rather than quoting the whole history inside a user JSON message.
                speech = complete([{"role":"system","content":system}]+history+[{"role":"user","content":latest}])
                actions = []
                trace = None
            row = {"case":case,"criterion":criterion,"speech":speech,"actions":actions,"frame":frame,
                   "trace":trace,"elapsed_ms":round((time.monotonic()-started)*1000)}
            rows.append(row)
            print(json.dumps(row,ensure_ascii=False),flush=True)
    output.write_text(json.dumps({"profile":profile,"results":rows,
        "note":"No semantic pass score is inferred from nonempty speech. Review each criterion manually. Only shipped path uses live planner; candidate variants cannot execute actions."},ensure_ascii=False,indent=2),encoding="utf-8")

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--profile", choices=("shipped","native_roles","fact_then_voice"), required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    run(args.profile,args.output)
