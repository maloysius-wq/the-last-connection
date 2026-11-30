"""Test the replay oracle, not the model's actual language ability."""
import unittest
from tools.replay_action_scope import (matches, simulate_step, ReferenceScopeCandidate,
                                      REFERENCE_SCOPE_INSTRUCTIONS, PERSONA)
from ai_bridge.agent import SessionStore
from ai_bridge.recovery import RecoveryBackend, RecoveryAgent
from tempfile import TemporaryDirectory
from pathlib import Path


class ActionScopeReplayTests(unittest.TestCase):
    def test_pickup_never_authorizes_activation(self):
        pickup = (("take", "flashlight", ""),)
        combined = pickup + (("use", "flashlight", "on"),)
        self.assertTrue(matches("pickup_only", pickup, pickup))
        self.assertFalse(matches("pickup_only", combined, pickup))
        self.assertFalse(matches("pickup_no_activation", combined, pickup))
        self.assertTrue(matches("compound", combined, combined))
        self.assertTrue(matches("activation", (("use", "flashlight", "on"),), combined))

    def test_simulated_pickup_does_not_change_power(self):
        original = {"inventory": [], "flashlight_on": False, "lights_on": False}
        new, _ = simulate_step(original, "take", "flashlight", "")
        self.assertEqual(new["inventory"], ["flashlight"])
        self.assertFalse(new["flashlight_on"])
        self.assertFalse(new["lights_on"])
        self.assertEqual(original["inventory"], [])

    def test_no_unexpected_world_transition(self):
        with self.assertRaises(ValueError):
            simulate_step({}, "use", "exit_door", "")

    def test_first_breaker_receipt_does_not_claim_a_prior_attempt(self):
        original = {"objects": {}, "lights_on": False, "heard_knocks": False}
        new, description = simulate_step(original, "use", "breaker_box", "")
        self.assertTrue(new["lights_on"])
        self.assertTrue(new["heard_knocks"])
        self.assertTrue(new["objects"]["maintenance_note"]["visible"])
        self.assertNotIn("again", description)
        self.assertNotIn("still", description)
        self.assertFalse(original["lights_on"])

    def test_candidate_changes_only_planner_instructions(self):
        with TemporaryDirectory() as folder:
            store = SessionStore(Path(folder))
            baseline = RecoveryAgent(RecoveryBackend(), store, PERSONA)
            candidate = ReferenceScopeCandidate(RecoveryBackend(), store, PERSONA)
            self.assertEqual(candidate.original.goal_system,
                             baseline.original.goal_system + "\\n" + REFERENCE_SCOPE_INSTRUCTIONS)
            self.assertEqual(candidate.conversation_system, baseline.conversation_system)
            with self.assertRaises(ValueError):
                ReferenceScopeCandidate(RecoveryBackend(exact_context=True), store, PERSONA)

    def test_heldout_inspections_do_not_change_world(self):
        room = {"inventory": [], "lights_on": False, "door_unlocked": False}
        for target in ("breaker_box", "exit_door"):
            result, _ = simulate_step(room, "inspect", target, "")
            self.assertFalse(result["lights_on"])
            self.assertFalse(result["door_unlocked"])
            self.assertEqual(result["inventory"], [])
