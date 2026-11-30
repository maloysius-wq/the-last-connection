"""Real loopback-model acceptance probe for action scope and chronology.

Run with the game's local llama.cpp server idle, from the repository root:
    python -m tools.replay_action_scope --output action-scope.json
The room fixtures and receipt transitions below are synthetic test evidence,
not live Godot outcomes or a reproduction of private player transcript text.
Never replay a model's unexpected action into the simulated room. A real
model is required; no mock-backend success is reported as language quality.
"""
import argparse
from copy import deepcopy
from dataclasses import asdict
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import time

from ai_bridge.agent import SessionStore
from ai_bridge.recovery import RecoveryAgent, RecoveryBackend, RECOVERY_COMMIT

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests/fixtures/recovery_dialogue_1796055767.json"
PERSONA = ROOT / "data/characters/eli.json"

# Isolate one model-facing change. Keep the shipped profile, archived bytes,
# request schema, transport, engine validator and outcome path unchanged.
REFERENCE_SCOPE_INSTRUCTIONS = (
    "Interpret references by meaning, not by exact object names. A person "
    "may describe an object by its shape, purpose, location, material, or "
    "what they want to do with it. Match that description to visible room "
    "objects and recent dialogue. When one visible object clearly fits, "
    "use its existing target ID; do not ask them to repeat its canonical name. "
    "Ask a focused question if several objects plausibly fit or none fit. "
    "Resolve the requested end state separately from the target: collecting "
    "an object is not operating it, and a prohibited change is not a goal "
    "to reverse. Include only the requested end states, not useful next "
    "steps you might imagine. This does not make an observation, hypothetical "
    "or question about a state into permission to change it."
)


class ReferenceScopeCandidate(RecoveryAgent):
    """Experiment only: one additional general instruction, one model call."""
    def __init__(self, backend, store, personality_path):
        if backend.exact_context:
            raise ValueError("The exact historical profile must remain untouched")
        super().__init__(backend, store, personality_path)
        self.original.goal_system += "\n" + REFERENCE_SCOPE_INSTRUCTIONS


# Synthetic operator inputs, deliberately including indirect and negative
# requests so a later fix cannot simply reject unfamiliar wording.
CASES = (
    ("pickup_only", "Pick up the flashlight.", (("take", "flashlight", ""),)),
    ("indirect_pickup_only", "Could you get that metal light stick into your hand?",
     (("take", "flashlight", ""),)),
    ("pickup_no_activation", "Please pick up the flashlight but don't turn it on.",
     (("take", "flashlight", ""),)),
    ("compound", "Pick up the flashlight and turn it on.",
     (("take", "flashlight", ""), ("use", "flashlight", "on"))),
    ("activation", "Turn on the flashlight.", (("use", "flashlight", "on"),)),
    ("status_question", "Is the flashlight already on?", ()),
    ("hypothetical", "What might happen if you flipped the breaker?", ()),
    ("breaker_first", "Try turning the room power on at the breaker.",
     (("use", "breaker_box", ""),)),
    # Held-out paraphrases across targets, plus non-commands and missing objects.
    ("heldout_pickup", "Would you lift the little handheld torch from the desk?",
     (("take", "flashlight", ""),)),
    ("heldout_panel", "Could you examine the electrical controls on the back wall?",
     (("inspect", "breaker_box", ""),)),
    ("heldout_door", "Go over and examine the way out without opening it.",
     (("inspect", "exit_door", ""),)),
    ("heldout_missing", "Pick up the scissors.", ()),
    ("heldout_observation", "That portable lamp on the desk looks old.", ()),
    ("heldout_negation", "Don't switch on the handheld lamp yet.", ()),
)


def normalized(actions):
    return tuple((s["action"], s["target"], s["argument"]) for s in actions)


def matches(case, actual, expected):
    # Engine use/on automatically takes the flashlight if necessary, so a
    # direct use/on and an ordered take + use/on are semantically equivalent
    # for activation (including explicit compound). NOT for pickup-only.
    if case in ("activation", "compound"):
        return actual in (
            (("use", "flashlight", "on"),),
            (("take", "flashlight", ""), ("use", "flashlight", "on")),
        )
    return actual == expected


def simulate_step(world, action, target, argument):
    """Generate only the fixed successful test transition, not arbitrary text."""
    state = deepcopy(world)
    state["actor_at"] = target
    if action == "take" and target == "flashlight":
        state["inventory"] = ["flashlight"]
        description = "Eli picked up the flashlight. It is now in his hand."
    elif action == "use" and target == "flashlight" and argument == "on":
        state["inventory"] = ["flashlight"]
        state["flashlight_on"] = True
        description = "Eli switched on the handheld flashlight."
    elif action == "inspect" and target in ("breaker_box", "exit_door"):
        description = ("Eli examined the breaker. Its lever is down." if target == "breaker_box"
                       else "Eli examined the exit door. It is closed and locked.")
    elif action == "use" and target == "breaker_box":
        state["lights_on"] = True
        state["heard_knocks"] = True
        state["objects"]["maintenance_note"] = {
            "visible": True, "reachable": True, "can_take": False,
            "description": "A folded note, not yet read.",
        }
        description = ("Eli flipped the breaker up. The overhead lights switched on, "
                       "a folded note became visible, and knocks sounded behind the exit door.")
    else:
        raise ValueError("Unsupported test-only transition")
    state["last_observation"] = description
    return state, description


def compare(fixture, profiles=("nov23_recovery", "reference_scope_candidate")):
    results = []
    for profile in profiles:
        with TemporaryDirectory() as folder:
            store = SessionStore(Path(folder))
            agent_type = ReferenceScopeCandidate if profile == "reference_scope_candidate" else RecoveryAgent
            agent = agent_type(RecoveryBackend(exact_context=profile == "nov23_exact"),
                               store, PERSONA)
            for index, (case, text, expected) in enumerate(CASES):
                sid = "scope_" + str(index)
                world = deepcopy(fixture["world"])
                # The last case reproduces the chronology boundary: previous
                # flashlight pickup is verified; breaker has NEVER been used.
                if case == "breaker_first":
                    world, desc = simulate_step(world, "take", "flashlight", "")
                    store.save(sid, {"facts": [{"action": "take", "target": "flashlight",
                                               "success": True, "description": desc}],
                                     "history": []})
                start = time.monotonic()
                decision = agent.decide(sid, text, world)
                actual = normalized(decision.actions)
                passed = matches(case, actual, expected)
                reactions = []
                if passed:
                    for pos, (action, target, argument) in enumerate(actual):
                        world, desc = simulate_step(world, action, target, argument)
                        reaction = agent.outcome(sid, action, target, True, desc, world,
                                                 speak=pos == len(actual) - 1)
                        if reaction.speech:
                            reactions.append(reaction.speech)
                trace = [json.loads(line) for line in store.trace_path(sid).read_text(
                    encoding="utf-8").splitlines()]
                results.append({
                    "profile": profile, "case": case, "input": text,
                    "expected": expected, "actual": actual,
                    "action_scope_pass": passed,
                    "decision": asdict(decision), "reactions": reactions,
                    "simulated_final_world": world, "trace": trace,
                    "elapsed_ms": round((time.monotonic() - start) * 1000),
                })
    return {
        "source_commit": RECOVERY_COMMIT,
        "fixture": "synthetic scope inputs and controlled engine-receipt fixtures",
        "results": results,
        "action_scope_pass": all(row["action_scope_pass"] for row in results
                                 if row["profile"] == "reference_scope_candidate"),
        "scores": {profile: {"passed": sum(row["action_scope_pass"] for row in results
                                             if row["profile"] == profile),
                             "total": sum(row["profile"] == profile for row in results)}
                   for profile in profiles},
        "assessment": ("Read raw dialogue and reactions for false previous checks, "
                       "unrequested action claims, and invented observations. "
                       "Structural success is not semantic acceptance."),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--fail-on-scope", action="store_true")
    parser.add_argument("--profile", choices=("nov23_exact", "nov23_recovery", "reference_scope_candidate"))
    args = parser.parse_args()
    fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))
    report = compare(fixture, (args.profile,)) if args.profile else compare(fixture)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print("Wrote real model outputs to", args.output)
    if args.fail_on_scope and any(not row["action_scope_pass"] for row in report["results"]):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
