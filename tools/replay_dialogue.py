"""Run a matched, real local-GGUF comparison. No game actions or save writes.

Run from the repository root while the same local llama.cpp server is alive:
    python -m tools.replay_dialogue --output dialogue-comparison.json
Each profile receives identical room and prior transcript at each checkpoint.
For actual fresh-session trajectories use --trajectory as a separate test.
Only local loopback requests; the game must be idle while benchmarking.
"""
import argparse
from dataclasses import asdict
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import time

from ai_bridge.agent import Agent, LlamaCppBackend, SessionStore
from ai_bridge.recovery import RecoveryAgent, RecoveryBackend, RECOVERY_COMMIT

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests/fixtures/recovery_dialogue_1796055767.json"


def compare(fixture, trajectory=False):
    results = []
    for profile in ("nov23_exact", "nov23_recovery", "separated_dialogue"):
        with TemporaryDirectory() as folder:
            store = SessionStore(Path(folder))
            persona = ROOT / "data/characters/eli.json"
            agent = (RecoveryAgent(RecoveryBackend(exact_context=profile == "nov23_exact"), store, persona)
                     if profile in ("nov23_exact", "nov23_recovery") else
                     Agent(LlamaCppBackend(separate_understanding=True), store, persona))
            history = []
            for index, turn in enumerate(fixture["turns"]):
                sid = "trajectory" if trajectory else "turn_" + str(index)
                if not trajectory:
                    store.save(sid, {"history": list(history), "facts": []})
                start = time.monotonic()
                decision = agent.decide(sid, turn["user"], fixture["world"])
                trace = [json.loads(line) for line in store.trace_path(sid).read_text(
                    encoding="utf-8").splitlines()]
                results.append({"profile": profile, "turn": index + 1, "input": turn["user"],
                                "elapsed_ms": round((time.monotonic() - start) * 1000),
                                "decision": asdict(decision), "trace": trace})
                history.extend([{"role": "user", "content": turn["user"]},
                                {"role": "assistant", "content": turn["observed_reply"]}])
    return {"source_commit": RECOVERY_COMMIT, "fixture": fixture["source"],
            "mode": "fresh_trajectory" if trajectory else "matched_history",
            "results": results,
            "assessment": "Manual review required; no canned answer matching or automatic quality claim."}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--fixture", type=Path, default=FIXTURE)
    parser.add_argument("--trajectory", action="store_true")
    args = parser.parse_args()
    fixture = json.loads(args.fixture.read_text(encoding="utf-8"))
    report = compare(fixture, args.trajectory)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print("Wrote actual model outputs to", args.output)


if __name__ == "__main__":
    main()
