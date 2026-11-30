"""Test the replay oracle, not the model's actual language ability."""
import unittest
from tools.replay_action_scope import matches, simulate_step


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
