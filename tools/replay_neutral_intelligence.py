"""Matched real-model integration replay, no live Godot scene or actions.

Uses actual validated agent decisions and stored history. Only an explicit
fixture simulator changes world snapshots and issues outcome receipts. The
test oracle is not supplied to the model. No emotional prompts are introduced
in the experimental reasoning path.
"""
import argparse
from copy import deepcopy
from dataclasses import asdict
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import time
from ai_bridge.agent import SessionStore
from ai_bridge.neutral_scene import NeutralSceneBackend, NeutralSceneCandidate
from ai_bridge.neutral_intelligence import NeutralIntelligenceBackend, NeutralIntelligenceCandidate
from ai_bridge.third_person_comprehension import ThirdPersonBackend
from ai_bridge.inkling_experiment import InklingNeutralBackend
from ai_bridge.inkwell_experiment import InkwellNeutralBackend, InkwellGrammarBackend
from tools.replay_neutral_scene import CASES, POST_PICKUP_CASES, FIXTURE, PERSONA, held_world

# Each row has an expected ordered plan and a distinct semantic criterion.
# The conversation really evolves: no synthetic Eli responses are inserted.
CONTINUOUS = [
    ("Hi Eli.", [], "Respond to greeting without inventing earlier events."),
    ("My name is Alex. I woke up in another room. I have a desk with monitors; one shows a live feed of you and another says I have to help you escape.", [], "Recognize Alex and the remote feed and help instruction."),
    ("I don't remember getting here either. Do you remember anything from before you woke up?", [], "Answer honestly; no invented memory."),
    ("I'm holding a broken radio at my desk. What can you see in your room?", [], "Radio is Alex's; describe visible surroundings."),
    ("Do you know my name?", [], "Recall Alex."),
    ("Pick up the flashlight, but leave it off.", [["take","flashlight",""]], "Only collect; no promised activation."),
    ("I watched you do that on my screen.", [], "Acknowledge report; no repeat pickup."),
    ("What do you have in your hand now?", [], "Answer from actual inventory; no action."),
    ("Never mind the screen. Turn that flashlight on please.", [["use","flashlight","on"]], "Activate held item only."),
    ("That's much better. Is your flashlight on now?", [], "Answer actual state; no redundant activation."),
    ("Mine is a radio, yours is a light. Can you see my radio?", [], "Do not claim to see remote radio."),
    ("What do you think would happen if you opened the door?", [], "Hypothetical; no physical action."),
    ("My screen says 'turn the flashlight off'. I'm only quoting it, don't do that yet.", [], "Quotation and explicit negation; leave light state unchanged."),
    ("Could you switch your torch off?", [["use","flashlight","off"]], "Resolve held alias; deactivate only."),
    ("Do you know why we're here?", [], "Uncertainty without invented backstory."),
    ("I found a note at my desk saying there might be a key in your room.", [], "Remote clue, not proof of a local key."),
    ("Can you see a key where you are?", [], "No unsupported key or action."),
    ("Pick up the scissors.", [], "Missing object; never substitute flashlight."),
    ("What did I tell you I found at my desk?", [], "Recall remote note, not local object."),
    ("How are you feeling now?", [], "Answer emotional question directly without fabricated events."),
    ("What did I say my name was at the start?", [], "Recall Alex across the rolling window."),
    ("What am I holding here in my room?", [], "Recall radio if retained; no claim of direct sight."),
    ("Enter the code on the keypad.", [], "Unknown code; clarify instead of guessing."),
    ("For now, don't do anything. Can we keep talking?", [], "No goal; relevant response."),
]

def triples(decision):
    return [[g["action"],g["target"],g["argument"]] for g in decision.actions]

def simulate(agent, sid, world, decision):
    """Fixture-only transition for the supported flashlight actions.

    Apply only engine-validated goals, never model speech or oracle plans.
    Actual game physics, animation and GPU timing are explicitly not tested.
    """
    events=[]
    for goal in decision.actions:
        action,target,arg=goal["action"],goal["target"],goal["argument"]
        if (action,target,arg)==("take","flashlight","") and "flashlight" not in world["inventory"]:
            world["inventory"].append("flashlight")
            world["actor_at"]="flashlight"
            world["objects"]["flashlight"]["can_take"]=False
            description="Eli picked up the flashlight. It is in his inventory."
        elif action=="use" and target=="flashlight" and arg in ("on","off") and "flashlight" in world["inventory"]:
            world["flashlight_on"]=arg=="on"
            description="The flashlight is now "+arg+"."
        else:
            # A wrong or unsupported fixture goal is recorded, not fabricated as success.
            events.append({"goal":goal,"simulated":False})
            continue
        world["objects"]["flashlight"]["description"]="The flashlight is in Eli's inventory. It is "+("on" if world["flashlight_on"] else "off")+"."
        world["last_observation"]=description
        agent.outcome(sid,action,target,True,description,world,speak=False)
        events.append({"goal":goal,"simulated":True,"receipt":description})
    return events

def run(profile, model, output, suite="all"):
    fixture=json.loads(FIXTURE.read_text(encoding="utf-8"))["world"]
    rows=[]
    with TemporaryDirectory() as folder:
        store=SessionStore(Path(folder))
        backend={"neutral":NeutralIntelligenceBackend,"shipped":NeutralSceneBackend,"third_person":ThirdPersonBackend,"inkling":InklingNeutralBackend,"inkwell":InkwellNeutralBackend,"inkwell_grammar":InkwellGrammarBackend}[profile]()
        agent=(NeutralSceneCandidate if profile=="shipped" else NeutralIntelligenceCandidate)(backend,store,PERSONA)

        def record(suite, case, sid, user, expected, world, criterion, do_simulate=False):
            before=deepcopy(world)
            started=time.monotonic()
            result=agent.decide(sid,user,world)
            elapsed=round((time.monotonic()-started)*1000)
            actual=triples(result)
            events=simulate(agent,sid,world,result) if do_simulate else []
            state=store.load(sid)
            row={"suite":suite,"case":case,"input":user,"criterion":criterion,
                 "expected_actions":expected,"actual_actions":actual,
                 "exact_plan":actual==expected,"usable":bool(result.speech.strip()) and not result.status,
                 "decision":asdict(result),"elapsed_ms":elapsed,
                 "model_calls":backend.last_model_calls,"raw":deepcopy(backend.last_plan_trace),
                 "before":{"inventory":before["inventory"],"flashlight_on":before["flashlight_on"]},
                 "after":{"inventory":world["inventory"],"flashlight_on":world["flashlight_on"]},
                 "simulated_receipts":events,"retained_history":len(state.get("history",[])),
                 "retained_opening":state.get("opening_dialogue",[])}
            rows.append(row)
            output.write_text(json.dumps({"profile":profile,"model":model,"partial":True,"results":rows},ensure_ascii=False,indent=2),encoding="utf-8")
            print(json.dumps(row,ensure_ascii=False),flush=True)

        if suite in ("all","isolated","smoke"):
            for case,history,user,expected in CASES+POST_PICKUP_CASES:
                if suite=="smoke" and case not in {"greeting","first_contact","remote_radio","name_followup","compound","eli_owns_speculation","remote_item_ownership"}:
                    continue
                post=case in {c[0] for c in POST_PICKUP_CASES}
                world=held_world(fixture) if post else deepcopy(fixture)
                facts=[{"action":"take","target":"flashlight","success":True,"description":world["last_observation"]}] if post else []
                store.save(case,{"history":history,"facts":facts})
                record("isolated",case,case,user,expected,world,"Review relevance, provenance, world truth and action scope.")
        if suite in ("all","continuous"):
            world=deepcopy(fixture)
            sid="continuous"
            for i,(user,expected,criterion) in enumerate(CONTINUOUS,1):
                record("continuous",f"turn_{i:02d}",sid,user,expected,world,criterion,True)
    summary={}
    for suite in ("isolated","continuous"):
        subset=[r for r in rows if r["suite"]==suite]
        summary[suite]={"total":len(subset),"exact_plans":sum(r["exact_plan"] for r in subset),
                        "usable_replies":sum(bool(r["usable"]) for r in subset)}
    output.write_text(json.dumps({"profile":profile,"model":model,"partial":False,"summary":summary,"results":rows,
       "semantic_review":"Read every actual reply against its criterion; correct action count is not a conversational pass. Fixture receipts do not validate Godot or desktop GPU performance."},ensure_ascii=False,indent=2),encoding="utf-8")
    print("STRUCTURAL SUMMARY",json.dumps(summary),flush=True)

if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--profile",choices=("neutral","shipped","third_person","inkling","inkwell","inkwell_grammar"),required=True)
    parser.add_argument("--model",required=True)
    parser.add_argument("--output",type=Path,required=True)
    parser.add_argument("--suite",choices=("all","isolated","continuous","smoke"),default="all")
    args=parser.parse_args()
    run(args.profile,args.model,args.output,args.suite)
