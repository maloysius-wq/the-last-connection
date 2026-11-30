"""Real transcript regression 1796052246: comprehension before distrust."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from ai_bridge.agent import Agent, SessionStore
from test_emotional_relationship import Model, plan, appraisal, PERSONA
from test_semantic_planner import world

INTRO = ("My name is Max - I just woke up in this control room.  I can't seem to get out, "
         "and there's all these screens here in front of me.  I see you on one of them, in this dark room, "
         "and I have instructions on another to help you escape.  Are you trapped there?")
CORRECTION = ("What are you talking about?  Of course I'm not in the room, I just told you that.  "
              "And you don't have any screens, I have screens in MY room.  And if you aren't trapped, then leave.")
BAD = "I'm not trapped, and I don't know who you are or where you are. You're not in my room, and I don't see any screens. What's going on?"
BAD_REPAIR = ("I don’t see any screens, and I’m not in a room with you. You’re describing something that "
              "doesn’t match what I’m experiencing. If you’re not in my room, then how do you know what’s "
              "happening here? I’m not going to follow instructions I don’t see.")


def locked_world():
    data = world()
    data.update(door_unlocked=False, escaped=False)
    return data


class PerspectiveRegression(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = SessionStore(Path(self.temp.name))

    def test_first_bad_answer_requires_repair(self):
        model = Model(plan(BAD, emotion="frustrated", social=appraisal(trust=-1)),
                      reaction="Yeah, the door's locked. You're saying you can see me from somewhere else? Why should I trust that?")
        result = Agent(model, self.store, PERSONA).decide("intro", INTRO, locked_world())
        self.assertIn("door's locked", result.speech)
        self.assertFalse(result.actions)
        self.assertEqual(result.emotion, "frustrated")
        self.assertEqual(len(model.reactions), 1)
        self.assertIn('"your_exit_status":"confined inside; exit locked"', model.requests[0][0]["content"])
        self.assertEqual(self.store.load("intro")["relationship"]["trust"], -40)

    def test_real_failed_repair_is_not_accepted(self):
        self.store.save("correction", {"history":[{"role":"user","content":INTRO},
                                               {"role":"assistant","content":BAD}], "facts":[]})
        model = Model(plan(BAD, social=appraisal(trust=-1)), reaction=BAD_REPAIR)
        answer = Agent(model, self.store, PERSONA).decide("correction", CORRECTION, locked_world())
        self.assertFalse(answer.speech)
        self.assertFalse(answer.actions)
        self.assertIn("No action", answer.status)

    def test_correct_remote_skepticism_is_not_repaired(self):
        model = Model(plan("So you're in another room and you can see me? The door here is locked. Who gave you those instructions?"))
        answer = Agent(model, self.store, PERSONA).decide("valid", INTRO, locked_world())
        self.assertIn("another room", answer.speech)
        self.assertFalse(model.reactions)
        self.assertFalse(answer.actions)

    def test_local_display_answer_without_remote_objection_is_valid(self):
        self.assertFalse(Agent._conversation_issue("I don't see any screens.", {}, locked_world(),
                                                  "Do you see any screens in your room?"))
        self.assertFalse(Agent._conversation_issue("I'm not trapped forever.", {}, locked_world(),
                                                  "Do you think we'll ever get out?"))

    def test_escaped_eli_may_truthfully_deny_confinement(self):
        data = locked_world()
        data.update(door_unlocked=True, escaped=True)
        self.assertFalse(Agent._conversation_issue("I'm not trapped anymore.", {}, data, "Are you free?"))

    def test_remote_correction_is_not_a_new_physical_outcome(self):
        reason = Agent._conversation_issue(BAD_REPAIR, {"history":[{"role":"user","content":INTRO}]},
                                           locked_world(), CORRECTION)
        self.assertIn("speaker's reported view", reason)
