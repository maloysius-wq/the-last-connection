import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from tools.neutral_scene_candidate import NeutralSceneCandidate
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
            history = [{"role":"user","content":"My name is Alex."},{"role":"assistant","content":"Who is there?"}]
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
