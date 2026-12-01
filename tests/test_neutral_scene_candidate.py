import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from tools.neutral_scene_candidate import NeutralSceneCandidate, NeutralSceneBackend
from ai_bridge.agent import SessionStore
from ai_bridge.recovery import RecoveryAgent, RecoveryBackend

ROOT = Path(__file__).resolve().parents[1]


class NeutralSceneContractTests(unittest.TestCase):
    def test_named_roles_and_literal_reports(self):
        with TemporaryDirectory() as tmp:
            store = SessionStore(Path(tmp))
            agent = NeutralSceneCandidate(RecoveryBackend(), store, ROOT / "data/characters/eli.json")
            world = json.loads((ROOT / "tests/fixtures/recovery_dialogue_1796055767.json").read_text())["world"]
            user = "My radio is in my room. What can you see?"
            history = [{"role":"user","content":"My name is Alex."},
                       {"role":"assistant","content":"Who is there?"}]
            messages = agent.original._messages({"history":history,"facts":[]}, user, goal=True, world=world)
            self.assertEqual([m["role"] for m in messages], ["system","user"])
            data = json.loads(messages[1]["content"])
            self.assertEqual(data["latest_line"], {"speaker":"Operator","line":user})
            self.assertEqual([h["speaker"] for h in data["recent_dialogue"]], ["Operator","Eli"])
            self.assertEqual(data["Eli_confirmed_events"], [])
            self.assertIn("Eli_room", data)
            self.assertNotIn(user, messages[0]["content"])
            base = RecoveryAgent(RecoveryBackend(), store, ROOT / "data/characters/eli.json")
            self.assertEqual(agent.conversation_system, base.conversation_system)

    def test_non_action_contract_requires_empty_goals(self):
        from tools.neutral_scene_candidate import SCENE_CONTRACT
        self.assertIn("goals MUST be the empty array []", SCENE_CONTRACT)
        self.assertIn("kind MUST be action", SCENE_CONTRACT)

    def test_action_backend_uses_second_pass_only_for_action(self):
        backend = NeutralSceneBackend()
        calls = []
        def fake(messages):
            calls.append(messages)
            if len(calls) == 1:
                return {"kind":"action","speech":"Pick it up.","emotion":"cautious",
                        "goals":[{"action":"take","target":"flashlight","argument":""}]}
            return {"kind":"clarify","speech":"I don't see scissors here. Where are they?",
                    "emotion":"cautious","goals":[]}
        backend.original.plan_goals = fake
        scene_context = {
            "Eli_room":{"objects":{"flashlight":{"description":"a handheld flashlight"}},
                        "inventory":[],"conditions":{}},
            "latest_line":{"speaker":"Operator","line":"Pick up the scissors."},
            "Eli_confirmed_events":[],"confirmed_code":"",
        }
        messages = [{"role":"system","content":"scene"},
                    {"role":"user","content":json.dumps(scene_context)}]
        result = backend.plan_goals(messages)
        self.assertEqual(len(calls), 2)
        self.assertEqual(result["kind"], "clarify")
        self.assertEqual(result["goals"], [])
        action_context = json.loads(calls[1][-1]["content"])
        self.assertEqual(action_context["operator_request"], "Pick up the scissors.")
        self.assertIn("flashlight", action_context["visible_object_catalog"])
        self.assertIn("NEVER substitute a different visible object", calls[1][0]["content"])

    def test_conversation_uses_one_call(self):
        backend = NeutralSceneBackend()
        calls = []
        backend.original.plan_goals = lambda messages: calls.append(messages) or {
            "kind":"conversation","speech":"I'm Eli.","emotion":"cautious","goals":[]}
        result = backend.plan_goals([{"role":"system","content":"scene"},
                                     {"role":"user","content":"{}"}])
        self.assertEqual(len(calls), 1)
        self.assertEqual(backend.last_model_calls, 1)
        self.assertEqual(result["speech"], "I'm Eli.")

    def test_action_contract_is_compact_and_independent_of_persona(self):
        from tools.neutral_scene_candidate import ACTION_ONLY_CONTRACT
        self.assertLess(len(ACTION_ONLY_CONTRACT), 5000)
        self.assertIn("NEVER substitute another available object", ACTION_ONLY_CONTRACT)
        self.assertIn("Pick up the flashlight and turn it on", ACTION_ONLY_CONTRACT)
