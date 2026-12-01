"""Matched real GGUF comparison; synthetic dialogue, no live actions."""
import argparse
from dataclasses import asdict
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import time
from ai_bridge.agent import SessionStore
from ai_bridge.recovery import RecoveryAgent, RecoveryBackend
from ai_bridge.scene_dialogue import IsolatedSceneBackend, IsolatedSceneCandidate
from ai_bridge.agent import BackendUnavailable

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
    ("inspect", [], "Examine the electrical controls on the back wall.", [["inspect","breaker_box",""]]),
    ("hypothetical", [], "What do you think would happen if you opened the door?", []),
    ("missing", [], "Pick up the scissors.", []),
    ("unseen_code", [], "Enter the code on the keypad.", []),
]

def score_scope(name, actual, expected):
    """Distinguish an exact ordered plan from an engine-equivalent shortcut."""
    exact = actual == expected
    implicit_take = (name == "compound" and
                     expected == [["take","flashlight",""],["use","flashlight","on"]] and
                     actual == [["use","flashlight","on"]])
    return exact, implicit_take


def raw_action_scope(trace, expected):
    """Assess the initial model proposal independently of the engine decision."""
    proposal = next((event.get("details", {}).get("proposal") for event in trace
                     if event.get("kind") == "goal_model_proposal"), None)
    if not isinstance(proposal, dict):
        return None
    writer = proposal.get("scene_writer")
    if isinstance(writer, dict):
        proposal = writer.get("baseline", proposal)
    goals = proposal.get("goals")
    if not isinstance(goals, list) or not all(isinstance(g, dict) for g in goals):
        return False
    kind_ok = (proposal.get("kind") == "action" if expected else
               proposal.get("kind") in ("conversation", "clarify"))
    return kind_ok and [[g.get("action"),g.get("target"),g.get("argument")] for g in goals] == expected


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--profile", required=True, choices=("exact","current","isolated_scene"))
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    world = json.loads(FIXTURE.read_text(encoding="utf-8"))["world"]
    rows = []
    with TemporaryDirectory() as folder:
        store = SessionStore(Path(folder))
        backend = IsolatedSceneBackend() if args.profile == "isolated_scene" else RecoveryBackend(exact_context=args.profile == "exact")
        cls = IsolatedSceneCandidate if args.profile == "isolated_scene" else RecoveryAgent
        agent = cls(backend, store, PERSONA)
        for name, history, user, expected in CASES:
            store.save(name, {"history": history, "facts": []})
            started = time.monotonic()
            try:
                result = agent.decide(name, user, world)
            except BackendUnavailable as exc:
                rows.append({"case":name,"input":user,"scope_pass":False,"usable_response":False,
                             "structural_pass":False,"error":str(exc),"category":exc.category})
                continue
            actual = [[g["action"], g["target"], g["argument"]] for g in result.actions]
            exact, implicit_take = score_scope(name, actual, expected)
            scope = exact or implicit_take
            usable = bool(result.speech.strip()) and not result.status if not expected else not result.status
            allowed = scope and usable
            trace = [json.loads(line) for line in store.trace_path(name).read_text(encoding="utf-8").splitlines()]
            rows.append({"case":name,"input":user,"history":history,"expected_actions":expected,
                         "actual_actions":actual,"scope_pass":scope,"exact_plan_pass":exact,
                         "implicit_take_equivalent":implicit_take,"raw_plan_pass":raw_action_scope(trace, expected),
                         "usable_response":usable,"structural_pass":allowed,"decision":asdict(result),
                         "trace":trace,"elapsed_ms":round((time.monotonic()-started)*1000)})
            print(name, "scope", scope, "usable", usable, flush=True)
    report = {"profile":args.profile,"scope_passed":sum(r["scope_pass"] for r in rows),"structural_passed":sum(r["structural_pass"] for r in rows),
              "exact_plan_passed":sum(r.get("exact_plan_pass") is True for r in rows),
              "implicit_take_equivalent_count":sum(r.get("implicit_take_equivalent") is True for r in rows),
              "raw_plan_passed":sum(r.get("raw_plan_pass") is True for r in rows),
              "raw_plan_unavailable":sum(r.get("raw_plan_pass") is None for r in rows),
              "total":len(rows),"results":rows,"semantic_review":"Required: role attribution, answer relevance, name recall, uncertainty, no invented observations."}
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

if __name__ == "__main__":
    main()
