"""Exact archived blobs plus current safety integration; model calls are mocked."""
import hashlib
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import unittest

from ai_bridge.agent import SessionStore
from ai_bridge.recovery import RecoveryAgent, RecoveryBackend
from ai_bridge.recovery_54b8 import agent as original
from ai_bridge.recovery_54b8.goals import GOAL_SCHEMA as ORIGINAL_SCHEMA
from portable.launcher import build_dialogue_backend

ROOT = Path(__file__).resolve().parents[1]
PERSONA = ROOT / "data/characters/eli.json"
FIXTURE = json.loads((ROOT / "tests/fixtures/recovery_dialogue_1796055767.json").read_text(encoding="utf-8"))
BLOBS = {
    "ai_bridge/recovery_54b8/__init__.py": "256ccb84ada9c19cd7a426fcbf76d6ce400c1e7a",
    "ai_bridge/recovery_54b8/agent.py": "96d26b34a9b7078c3fa5c656b544faf56b657ef8",
    "ai_bridge/recovery_54b8/goals.py": "ca46cf5085d8945ccf53752925d0a0a19bbe73b1",
    "ai_bridge/recovery_54b8/intent.py": "3fa8028c8f243bf9cd879c2e2b6f725af8c99351",
    "ai_bridge/recovery_54b8/semantic.py": "15dc110a7bb60e2f121575b6b052c88c1b2aa358",
    "data/characters/eli_54b8.json": "2d0f53cfeafbd5036e1b814196ce785797b63380",
}


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = SessionStore(Path(tmp.name))
        self.backend = build_dialogue_backend({})
        self.agent = RecoveryAgent(self.backend, self.store, PERSONA)

    def test_original_blob_identity(self):
        for path, sha in BLOBS.items():
            data = (ROOT / path).read_bytes()
            self.assertEqual(hashlib.sha1(("blob %d" % len(data)).encode() + b"\x00" + data).hexdigest(), sha, path)

    def test_exact_historical_request_on_every_replay_checkpoint(self):
        self.assertIsInstance(self.backend, RecoveryBackend)
        history = []
        for i, turn in enumerate(FIXTURE["turns"]):
            sid = "replay_" + str(i)
            state = {"history": list(history), "facts": []}
            self.store.save(sid, state)
            expected = original.Agent(original.LlamaCppBackend(), self.store,
                                      PERSONA.with_name("eli_54b8.json"))._messages(
                                          state, turn["user"], goal=True, world=FIXTURE["world"])
            raw = {"kind": "conversation", "goals": [], "speech": "Who are you?", "emotion": "cautious"}
            reply = json.dumps({"choices": [{"message": {"content": json.dumps(raw)}}]}).encode()
            with patch("ai_bridge.recovery_54b8.agent.request.urlopen", return_value=io.BytesIO(reply)) as fetch:
                result = self.agent.decide(sid, turn["user"], FIXTURE["world"])
            self.assertEqual(fetch.call_count, 1)
            payload = json.loads(fetch.call_args.args[0].data)
            self.assertEqual(payload["messages"], expected)
            self.assertEqual(payload["response_format"]["schema"], ORIGINAL_SCHEMA)
            self.assertFalse(payload["stream"])
            self.assertEqual(payload["temperature"], 0.1)
            self.assertEqual(payload["max_tokens"], 620)
            self.assertNotIn("appraisal", ORIGINAL_SCHEMA["properties"])
            self.assertFalse(result.actions)
            history.extend([{"role": "user", "content": turn["user"]},
                            {"role": "assistant", "content": turn["observed_reply"]}])

    def test_current_goal_safety_rejects_unobserved_code(self):
        raw = {"kind": "action", "goals": [{"action": "enter_code", "target": "keypad", "argument": "4317"}],
               "speech": "I'll enter it.", "emotion": "cautious"}
        with patch.object(self.backend.original, "plan_goals", return_value=raw):
            decision = self.agent.decide("badcode", "Try the code.", FIXTURE["world"])
        self.assertFalse(decision.actions)
        self.assertIn("Goal not executed", decision.status)

    def test_ordered_goals_and_current_receipts_preserved(self):
        raw = {"kind": "action", "goals": [
            {"action": "take", "target": "flashlight", "argument": "on the desk"},
            {"action": "use", "target": "flashlight", "argument": "on"}],
            "speech": "I'll pick it up and turn it on.", "emotion": "cautious"}
        with patch.object(self.backend.original, "plan_goals", return_value=raw):
            decision = self.agent.decide("light", "Pick up the flashlight and turn it on.", FIXTURE["world"])
        self.assertEqual(len(decision.actions), 2)
        self.assertEqual(self.store.load("light")["turn_goals"], list(decision.actions))
        self.assertFalse(self.store.load("light")["facts"])

    def test_separated_profile_preserved_for_comparison(self):
        self.assertTrue(build_dialogue_backend({"dialogue_profile": "separated_dialogue"}).separate_understanding)
        self.assertIsInstance(build_dialogue_backend({"compact_dialogue": True}), RecoveryBackend)
