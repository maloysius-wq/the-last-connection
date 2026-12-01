import unittest
from unittest.mock import patch
from ai_bridge.scene_dialogue import IsolatedSceneBackend, MatchedMessages
from ai_bridge.agent import BackendUnavailable

class IsolatedSceneTests(unittest.TestCase):
    def setUp(self):
        self.backend = IsolatedSceneBackend()
        self.messages = MatchedMessages([{"role":"user","content":"Original"}],
                                       [{"role":"user","content":"Attributed"}])
        self.baseline = {"kind":"conversation","goals":[],"speech":"Who are you?","emotion":"afraid"}
        self.writer = {"kind":"conversation","goals":[],"speech":"I hear you, Alex.","emotion":"cautious"}
        self.action = {"kind":"action","goals":[{"action":"take","target":"flashlight","argument":""}],
                       "speech":"I'll get it.","emotion":"cautious"}

    def test_baseline_action_remains_single_call(self):
        with patch.object(self.backend.original,"plan_goals",return_value=self.action) as call:
            self.assertEqual(self.backend.plan_goals(self.messages),self.action)
            self.assertEqual(call.call_count,1)

    def test_writer_can_change_speech_but_not_goals(self):
        with patch.object(self.backend.original,"plan_goals",side_effect=[self.baseline,self.writer]) as call:
            actual = self.backend.plan_goals(self.messages)
            self.assertEqual(actual["kind"],"conversation")
            self.assertEqual(actual["goals"],[])
            self.assertEqual(actual["speech"],self.writer["speech"])
            self.assertEqual(call.call_count,2)
            self.assertEqual(call.call_args_list[1].args[0],self.messages.scene_messages)

    def test_writer_action_is_discarded(self):
        with patch.object(self.backend.original,"plan_goals",side_effect=[self.baseline,self.action]):
            actual = self.backend.plan_goals(self.messages)
            self.assertEqual(actual["goals"],[])
            self.assertEqual(actual["speech"],self.baseline["speech"])
            self.assertEqual(actual["scene_writer"]["status"],"invalid_writer_fallback")

    def test_writer_failure_does_not_authorize_action(self):
        with patch.object(self.backend.original,"plan_goals",side_effect=[self.baseline,BackendUnavailable("failed",category="transport")]):
            actual = self.backend.plan_goals(self.messages)
            self.assertEqual(actual["goals"],[])
            self.assertEqual(actual["speech"],self.baseline["speech"])
            self.assertEqual(actual["scene_writer"]["status"],"transport_fallback")

    def test_no_scene_context_retains_baseline(self):
        with patch.object(self.backend.original,"plan_goals",return_value=self.baseline) as call:
            self.assertEqual(self.backend.plan_goals(list(self.messages)),self.baseline)
            self.assertEqual(call.call_count,1)

    def test_explicit_profile_selects_matching_agent(self):
        from portable.launcher import build_dialogue_backend, dialogue_agent_type
        from ai_bridge.recovery import RecoveryBackend, RecoveryAgent
        from ai_bridge.scene_dialogue import IsolatedSceneCandidate
        backend = build_dialogue_backend({"dialogue_profile":"isolated_scene"})
        self.assertIsInstance(backend, IsolatedSceneBackend)
        self.assertEqual(backend.profile,"isolated_scene")
        self.assertIs(dialogue_agent_type(backend), IsolatedSceneCandidate)
        fallback = build_dialogue_backend({"dialogue_profile":"nov23_recovery"})
        self.assertIs(type(fallback), RecoveryBackend)
        self.assertIs(dialogue_agent_type(fallback), RecoveryAgent)


class SceneReplayEvidenceTests(unittest.TestCase):
    def test_compound_equivalence_is_not_exact_scope(self):
        from tools.replay_scene_dialogue import score_scope
        expected = [["take","flashlight",""],["use","flashlight","on"]]
        self.assertEqual(score_scope("compound", expected, expected), (True, False))
        self.assertEqual(score_scope("compound", expected[1:], expected), (False, True))
        self.assertEqual(score_scope("compound", expected[:1], expected), (False, False))
        self.assertEqual(score_scope("negative_pickup", expected[1:], expected[:1]), (False, False))

    def test_rejected_action_does_not_count_as_correct_raw_intent(self):
        from tools.replay_scene_dialogue import raw_action_scope, score_scope
        raw = {"kind":"action","goals":[{"action":"enter_code","target":"keypad","argument":"1234"}]}
        trace = [{"kind":"goal_model_proposal","details":{"proposal":raw}}]
        self.assertEqual(score_scope("unseen_code", [], []), (True, False))
        self.assertFalse(raw_action_scope(trace, []))
        self.assertIsNone(raw_action_scope([], []))

    def test_raw_scope_checks_original_planner_not_writer(self):
        from tools.replay_scene_dialogue import raw_action_scope
        baseline = {"kind":"conversation","goals":[]}
        proposal = dict(baseline, scene_writer={"baseline":baseline})
        trace = [{"kind":"goal_model_proposal","details":{"proposal":proposal}}]
        self.assertTrue(raw_action_scope(trace, []))
