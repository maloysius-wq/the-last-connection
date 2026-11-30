"""Exact archived blobs plus current safety integration; model calls are mocked."""
import hashlib
import io
import json
import re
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
        backend = build_dialogue_backend({"dialogue_profile": "nov23_exact"})
        self.assertIsInstance(backend, RecoveryBackend)
        self.assertTrue(backend.exact_context)
        agent = RecoveryAgent(backend, self.store, PERSONA)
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
                result = agent.decide(sid, turn["user"], FIXTURE["world"])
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

    def test_default_first_contact_uses_only_firsthand_knowledge(self):
        self.assertFalse(self.backend.exact_context)
        raw = {"kind": "conversation", "goals": [], "speech": "Who's there?", "emotion": "afraid"}
        reply = json.dumps({"choices": [{"message": {"content": json.dumps(raw)}}]}).encode()
        with patch("ai_bridge.recovery_54b8.agent.request.urlopen", return_value=io.BytesIO(reply)) as fetch:
            decision = self.agent.decide("first_contact", "Hello Eli.", FIXTURE["world"])
        self.assertEqual(fetch.call_count, 1)
        body = json.loads(fetch.call_args.args[0].data)
        self.assertEqual(body["messages"][-1]["content"], "Hello Eli.")
        context = body["messages"][0]["content"]
        self.assertNotRegex(context.lower(), r"\b(?:screens?|cameras?|monitors?|surveillance|control.room|watching|camera.feed)\b")
        self.assertIn('"speaker_is":"unknown voice reaching your room through a speaker"', context)
        self.assertIn('"first_contact":true', context)
        self.assertIn("A heavy locked door on the back wall.", context)
        self.assertIn("Learn about their situation from their own words.", context)
        self.assertEqual(body["response_format"]["schema"], ORIGINAL_SCHEMA)
        self.assertFalse(body["stream"])
        self.assertEqual(body["temperature"], 0.1)
        self.assertEqual(body["max_tokens"], 620)
        self.assertFalse(decision.actions)

    def test_original_reasoning_block_unchanged_and_player_reports_preserved(self):
        from ai_bridge.recovery_54b8.goals import GOAL_INSTRUCTIONS
        self.assertTrue(self.agent.original.goal_system.endswith("\n" + GOAL_INSTRUCTIONS))
        claim = "I'm in another room and I can see you on my screen."
        previous = [{"role": "user", "content": claim}, {"role": "assistant", "content": "Really?"}]
        state = {"history": previous, "facts": []}
        current = "There is a camera in your room."
        messages = self.agent.original._messages(state, current, goal=True, world=FIXTURE["world"])
        self.assertEqual(messages[1:3], previous)
        self.assertEqual(messages[-1]["content"], current)
        self.assertNotRegex(messages[0]["content"].lower(), r"\b(?:screens?|cameras?|monitors?|surveillance)\b")
        self.assertIn("Understand what they report separately from whether you believe it", messages[0]["content"])

    def test_remote_report_attribution_context_and_unchanged_user_turn(self):
        state = {"history": [
            {"role": "user", "content": "Hello Eli."},
            {"role": "assistant", "content": "Who are you?"}], "facts": []}
        claim = "I'm in another room where I can see you on a display. I'm here to help you escape."
        messages = self.agent.original._messages(state, claim, goal=True, world=FIXTURE["world"])
        self.assertIn("I and my refer to that person, while you and your refer to Eli", messages[0]["content"])
        self.assertIn("that is their experience, not a claim that you see the same thing", messages[0]["content"])
        self.assertIn("never attribute them to the other person unless they actually said them", messages[0]["content"])
        self.assertIn("A heavy locked door on the back wall.", messages[0]["content"])
        self.assertEqual(messages[1:3], state["history"])
        self.assertEqual(messages[-1], {"role": "user", "content": claim})
        self.assertNotRegex(messages[0]["content"].lower(), r"\b(?:screens?|cameras?|monitors?|surveillance)\b")

    def test_outcome_conversation_has_no_privileged_observation_equipment(self):
        state = {"history": [{"role": "user", "content": "Pick up the flashlight."}], "facts": []}
        with patch.object(self.backend, "converse", return_value="I've got it.") as converse:
            self.agent._model_outcome_reply(state, "take", "flashlight", True,
                "Eli picked up the flashlight.", FIXTURE["world"])
        messages = converse.call_args.args[0]
        for message in messages:
            self.assertNotRegex(message["content"].lower(), r"\b(?:screens?|cameras?|monitors?|surveillance|watching)\b")
        escaped_world = dict(FIXTURE["world"], escaped=True, door_unlocked=True)
        with patch.object(self.backend, "converse", return_value="I'm out.") as converse:
            self.agent._model_outcome_reply(state, "use", "exit_door", True,
                "Eli opened the unlocked door and stepped beyond the doorway.", escaped_world)
        messages = converse.call_args.args[0]
        for message in messages:
            self.assertNotRegex(message["content"].lower(), r"\b(?:screens?|cameras?|monitors?|surveillance|watching)\b")
        self.assertIn("STEPPED BEYOND THE", messages[-1]["content"])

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

    def test_frame_render_keeps_private_draft_out_of_history(self):
        backend = build_dialogue_backend({"dialogue_profile": "perspective_frame"})
        agent = RecoveryAgent(backend, self.store, PERSONA)
        raw = {"kind": "conversation", "goals": [], "emotion": "curious",
               "player_report": "The player is in another room.",
               "player_request": "conversation", "speech": "Discard this planner draft."}
        with patch.object(backend, "plan_goals", return_value=raw) as plan, patch.object(backend, "render_dialogue", side_effect=["The player is in another room and asks how Eli got here.", "I don't remember getting here."]) as render:
            reply = agent.decide("frame", "I'm in another room. How did you get here?", FIXTURE["world"])
        self.assertEqual(reply.speech, "I don't remember getting here.")
        self.assertFalse(reply.actions)
        self.assertEqual(plan.call_count, 1)
        self.assertEqual(render.call_count, 2)
        self.assertIn("The player is in another room and asks how Eli got here.", render.call_args.args[0][-1]["content"])
        self.assertNotIn("How did you get here?", render.call_args.args[0][-1]["content"])
        self.assertNotIn("Discard this planner draft.", json.dumps(self.store.load("frame")["history"]))
        self.assertFalse(self.store.load("frame")["facts"])

    def test_writer_receives_only_selected_verified_evidence(self):
        from ai_bridge.perspective_frame import listener_writer_messages
        evidence = self.agent.original._perceived_world(FIXTURE["world"])
        frame = {"player_report": "", "player_request": "Greet Eli", "reply_evidence": []}
        message = listener_writer_messages("The player greets Eli.", evidence, frame)[-1]
        self.assertEqual(json.loads(message["content"])["verified_relevant_facts"], {})
        frame["reply_evidence"] = ["obj_flashlight", "sounds", "confirmed_clue", "unavailable"]
        facts = json.loads(listener_writer_messages("The player asks what is on Eli’s desk.", evidence, frame)[-1]["content"])["verified_relevant_facts"]
        self.assertEqual(set(facts), {"obj_flashlight"})
        self.assertIn("flashlight", facts["obj_flashlight"]["description"])

    def test_frame_action_uses_existing_validator_without_render(self):
        backend = build_dialogue_backend({"dialogue_profile": "perspective_frame"})
        agent = RecoveryAgent(backend, self.store, PERSONA)
        raw = {"kind": "action", "goals": [
            {"action": "take", "target": "flashlight", "argument": ""},
            {"action": "use", "target": "flashlight", "argument": "on"},
            {"action": "use", "target": "breaker_box", "argument": ""}],
            "emotion": "cautious", "speech": "I'll try.", "player_report": "",
            "player_request": "action"}
        with patch.object(backend, "plan_goals", return_value=raw), patch.object(backend, "render_dialogue") as render:
            reply = agent.decide("frame_action", "Pick up the flashlight, turn it on, and restore power.", FIXTURE["world"])
        self.assertEqual(len(reply.actions), 3)
        render.assert_not_called()
        raw["goals"] = [{"action": "enter_code", "target": "keypad", "argument": "4317"}]
        with patch.object(backend, "plan_goals", return_value=raw), patch.object(backend, "render_dialogue") as render:
            reply = agent.decide("frame_bad_code", "Try the code.", FIXTURE["world"])
        self.assertFalse(reply.actions)
        self.assertIn("Goal not executed", reply.status)
        render.assert_not_called()

    def test_separated_profile_preserved_for_comparison(self):
        self.assertTrue(build_dialogue_backend({"dialogue_profile": "separated_dialogue"}).separate_understanding)
        self.assertIsInstance(build_dialogue_backend({"compact_dialogue": True}), RecoveryBackend)
