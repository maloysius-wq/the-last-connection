"""Session 1796054701: independent comprehension and natural conversation."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import unittest

from ai_bridge.agent import Agent, LlamaCppBackend, SessionStore, BackendUnavailable
from ai_bridge.turn_understanding import normalize_reading, social_appraisal
from test_emotional_relationship import PERSONA, plan, appraisal, goal
from test_semantic_planner import world

GREETING = "Hi Eli."
INTRO = ("I'm Max.  I also woke up in a room, like a control room of some sort - I can't get out.  "
         "I just have this screen with you on it, I see you in a dark room with a table with what "
         "looks like a flashlight on it, and a few other things in the background.  I want to help you in escape.")
BAD = ("Max, I don’t see you or your screen. I’m in a dark maintenance room with no visible exit. "
       "If you’re watching me, prove it. Show me something real—like a light, a door, or a sign that "
       "you’re actually here with me. Right now, I’m not trusting anything you say or show.")


def reading(intent="conversation", meaning="The remote speaker greets Eli.", signal="neutral",
            evidence="", purpose="unchanged", purpose_evidence="", boundary=""):
    return {"intent": intent, "meaning": meaning, "social_signal": signal,
            "social_evidence": evidence, "claimed_purpose": purpose,
            "purpose_evidence": purpose_evidence, "boundary": boundary}


class SeparateDialogueTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = SessionStore(Path(self.temp.name))
        self.backend = LlamaCppBackend(separate_understanding=True)
        self.agent = Agent(self.backend, self.store, PERSONA)
        self.world = world()
        self.world.update(door_unlocked=False, escaped=False)

    def test_fresh_greeting_does_not_run_action_planner_or_deteriorate(self):
        with patch.object(self.backend, "understand_turn", return_value=reading()) as listener, \
                patch.object(self.backend, "converse", return_value="Who's there?") as talk, \
                patch.object(self.backend, "plan_goals") as planner:
            answer = self.agent.decide("greeting", GREETING, self.world)
        planner.assert_not_called()
        self.assertEqual(answer.speech, "Who's there?")
        self.assertFalse(answer.actions)
        request = listener.call_args.args[0]
        self.assertNotIn("stress", request[0]["content"])
        self.assertEqual(json.loads(request[-1]["content"])["current_remote_speaker_message"], GREETING)
        dialogue = talk.call_args.args[0]
        self.assertEqual(dialogue[-1]["content"], GREETING)
        self.assertNotIn("APPRAISAL", dialogue[0]["content"])
        self.assertNotIn("screen", dialogue[0]["content"])
        self.assertIn("exit door is locked", dialogue[0]["content"])
        rel = self.store.load("greeting")["relationship"]
        self.assertEqual((rel["trust"], rel["stress"], rel["anger"]), (-40, 74, 24))

    def test_remote_introduction_is_read_as_claim_not_local_equipment(self):
        report = reading(meaning="The remote speaker says he is confined in a separate control room "
                         "and sees Eli on a screen there; he offers help.", signal="supportive",
                         evidence="I want to help you in escape.", purpose="offering_help",
                         purpose_evidence="I want to help you in escape.")
        with patch.object(self.backend, "understand_turn", return_value=report), \
                patch.object(self.backend, "converse", return_value="You're in another room? "
                             "I can see the door here, but I don't know who put us here.") as talk, \
                patch.object(self.backend, "plan_goals") as planner:
            answer = self.agent.decide("intro", INTRO, self.world)
        planner.assert_not_called()
        self.assertIn("another room", answer.speech)
        self.assertFalse(answer.actions)
        context = talk.call_args.args[0][0]["content"]
        self.assertIn("not verified facts", context)
        self.assertIn(report["meaning"], context)
        rel = self.store.load("intro")["relationship"]
        self.assertEqual(rel["claimed_purpose"], "offering_help")
        self.assertGreaterEqual(rel["trust"], -40)

    def test_actual_bad_transcript_is_rejected_even_if_regenerated(self):
        with patch.object(self.backend, "understand_turn", return_value=reading()), \
                patch.object(self.backend, "converse", return_value=BAD):
            answer = self.agent.decide("bad", INTRO, self.world)
        self.assertFalse(answer.speech)
        self.assertFalse(answer.actions)
        self.assertIn("No action", answer.status)

    def test_explicit_action_still_requires_validated_plan_and_consent(self):
        text = "Pick up the flashlight."
        with patch.object(self.backend, "understand_turn", return_value=reading(
                intent="physical_request", meaning="The remote speaker requests flashlight pickup.",
                purpose="requesting_action", purpose_evidence=text)), \
                patch.object(self.backend, "plan_goals", return_value=plan(
                    "I'll take it.", kind="action", goals=[goal("take", "flashlight")],
                    social=dict(appraisal(willingness="accept"), action_motive="self_preservation"))) as planner:
            answer = self.agent.decide("action", text, self.world)
        self.assertEqual(answer.actions, (goal("take", "flashlight"),))
        self.assertEqual(planner.call_args.args[0][-1]["content"], text)

    def test_neutral_listener_requires_verbatim_social_evidence(self):
        got = normalize_reading(reading(signal="hostile", evidence="I hate you",
                                       purpose="requesting_action", purpose_evidence="Hi Eli."), GREETING)
        self.assertEqual(got["social_signal"], "neutral")
        self.assertEqual(got["claimed_purpose"], "unchanged")
        self.assertEqual(social_appraisal(got)["trust"], 0)

    def test_no_listener_result_does_not_generate_actions(self):
        with patch.object(self.backend, "understand_turn", return_value={}), \
                patch.object(self.backend, "plan_goals") as planner:
            with self.assertRaises(BackendUnavailable):
                self.agent.decide("failure", "Hello.", self.world)
        planner.assert_not_called()
        self.assertFalse(self.store.load("failure")["history"])
