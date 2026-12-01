"""Evaluation-only matched emotion ablation and model comparison.

Never executes physical actions. Same transcript, context, sampling and output
budget in both direct variants; only the emotional directive differs.
"""
import argparse
import json
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib import request, error
from ai_bridge.agent import SessionStore
from ai_bridge.neutral_scene import NeutralSceneBackend, NeutralSceneCandidate
from tools.replay_opening_perspective import CASES, WORLD, ROOT

BASE = """Write a concise first-person reply on behalf of Eli to the latest message. Eli is in a locked maintenance room, talking to a separate person through a speaker. User messages belong to the remote person; assistant messages are Eli's past words. The two people have different locations and objects. The remote person can report what they see or have; Eli cannot see their room. Treat reports as reports, not firsthand observations. Answer the latest message directly. If Eli previously said something, acknowledge it as his own statement. Do not invent memories, observations, actions, or extra questions. Output only the spoken reply in one or two sentences."""
NEUTRAL = "Focus on factual comprehension and relevance. Do not act out fear, suspicion, paranoia, or distrust."
EMOTIONAL = "Perform a frightened, guarded, distrustful person. Express fear, suspicion and uncertainty through dialogue and questions."
STYLE = """You are a copy editor, not a character or a reasoner. Rewrite the supplied answer in a lightly tense, hesitant voice while preserving every proposition, speaker, location, object, uncertainty and answer. Do not add questions, suspicions, explanations, new details or actions. If no style change is needed, return it unchanged. Output only the rewritten answer."""

def complete(messages, seed):
    payload = {"model":"tlc-eli","messages":messages,"temperature":0.1,"seed":seed,
               "max_tokens":160,"stream":False}
    req = request.Request("http://127.0.0.1:8877/v1/chat/completions",
                          json.dumps(payload).encode(), {"Content-Type":"application/json"})
    started = time.monotonic()
    try:
        with request.urlopen(req, timeout=300) as response:
            raw = json.load(response)
    except error.HTTPError as exc:
        raise RuntimeError(f"HTTP {exc.code}: {exc.read(2000).decode(errors='replace')}") from exc
    return {"speech":raw["choices"][0]["message"]["content"].strip(),
            "elapsed_ms":round((time.monotonic()-started)*1000),
            "usage":raw.get("usage",{}), "finish_reason":raw["choices"][0].get("finish_reason")}

def run(model, output, seed):
    rows = []
    with TemporaryDirectory() as folder:
        agent = NeutralSceneCandidate(NeutralSceneBackend(), SessionStore(Path(folder)), ROOT / "data/characters/eli.json")
        for case, history, latest, criterion in CASES:
            context = json.loads(agent.original._messages({"history":history,"facts":[]}, latest, goal=True, world=WORLD)[-1]["content"])
            observed = "\nObserved room (engine evidence): " + json.dumps(context["Eli_room"],separators=(",",":"))
            # Strict alternating chat templates require an initial user turn.
            # Supply a neutral prior prompt for the assistant-only fixture;
            # preserve Eli\'s original words and the exact latest question.
            prefix = ([{"role":"user","content":"What do you think about the lights?"}]
                      if history and history[0]["role"] == "assistant" else [])
            turns = prefix + history + [{"role":"user","content":latest}]
            neutral = complete([{"role":"system","content":BASE+"\n"+NEUTRAL+observed}]+turns, seed)
            emotional = complete([{"role":"system","content":BASE+"\n"+EMOTIONAL+observed}]+turns, seed)
            # The editor sees only the already-established answer, never the
            # player's words, the room, or a new opportunity to reason in character.
            styled = complete([{"role":"system","content":STYLE},
                               {"role":"user","content":neutral["speech"]}], seed)
            row = {"case":case,"criterion":criterion,"neutral":neutral,"emotional":emotional,
                   "style_only":styled}
            row["synthetic_prefix"] = prefix
            rows.append(row)
            output.write_text(json.dumps({"model":model,"seed":seed,"results":rows,"partial":True},ensure_ascii=False,indent=2),encoding="utf-8")
            print(json.dumps(row, ensure_ascii=False),flush=True)
    output.write_text(json.dumps({"model":model,"seed":seed,"results":rows,
          "note":"Manual semantic review required. Style-only must preserve neutral meaning, not repair it. Hosted CPU timings are not desktop Vulkan performance."},ensure_ascii=False,indent=2),encoding="utf-8")

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--model",required=True)
    parser.add_argument("--seed",type=int,default=42)
    parser.add_argument("--output",type=Path,required=True)
    args = parser.parse_args()
    run(args.model,args.output,args.seed)
