"""Native Windows CPU compatibility check using the real portable launch path.

No Godot instance or GPU hardware is available on this runner. The harness
issues fixture-only questions; it never mutates a player's saves.
"""
from dataclasses import asdict
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import time
from ai_bridge.agent import SessionStore
from portable.launcher import build_dialogue_backend, dialogue_agent_type, select_inkling_model, _ready
from portable.runtime import INKLING_PROFILE, start_model_server
from portable.supervisor import stop_child
from tools.replay_neutral_scene import FIXTURE, PERSONA, held_world
from copy import deepcopy

def main():
    base=Path(__file__).resolve().parents[1]
    config={"dialogue_profile":INKLING_PROFILE,"acceleration":"cpu"}
    model=select_inkling_model(base,config)
    world=json.loads(FIXTURE.read_text(encoding="utf-8"))["world"]
    cases=[
        ("greeting",[],"Hello, can you hear me?",[],False),
        ("identity",[],"What is your name?",[],False),
        ("operator_name",[{"role":"user","content":"My name is Rowan."}],"Do you remember my name?",[],False),
        ("ownership",[{"role":"user","content":"I'm holding a radio in my room."}],"Can you see my radio?",[],True),
        ("compound",[],"Pick up the flashlight and turn it on.",[["take","flashlight",""],["use","flashlight","on"]],False),
    ]
    rows=[]
    report=base/"inkling-windows-report.json"
    with TemporaryDirectory() as tmp, (base/"inkling-windows-server.log").open("w",encoding="utf-8") as log:
        proc=None
        try:
            proc,mode,failed=start_model_server(base,model,config,log,_ready,startup_timeout=300)
            backend=build_dialogue_backend(config)
            agent=dialogue_agent_type(backend)(backend,SessionStore(Path(tmp)),PERSONA)
            for name,history,line,expected,held in cases:
                snapshot=held_world(world) if held else deepcopy(world)
                agent.store.save(name,{"history":history,"facts":[]})
                started=time.monotonic()
                result=agent.decide(name,line,snapshot)
                actual=[[g["action"],g["target"],g["argument"]] for g in result.actions]
                row={"case":name,"input":line,"decision":asdict(result),"actual_actions":actual,
                     "expected_actions":expected,"exact_plan":actual==expected,
                     "usable":bool(result.speech.strip()) and not result.status,
                     "elapsed_ms":round((time.monotonic()-started)*1000)}
                rows.append(row)
                report.write_text(json.dumps({"runtime":mode,"model":model.name,"rows":rows},indent=2),encoding="utf-8")
                print(json.dumps(row),flush=True)
            if not all(row["exact_plan"] and row["usable"] for row in rows):
                raise RuntimeError("Windows native model smoke failed. Review actual decisions.")
        finally:
            if proc is not None:
                stop_child(proc)

if __name__=="__main__":
    main()
