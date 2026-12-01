import unittest
from tools.scene_structured_plan import normalize_scene_plan, PLAN_SCHEMA
from ai_bridge.agent import BackendUnavailable

class SceneStructuredPlanTests(unittest.TestCase):
    def test_null_never_becomes_action(self):
        result = normalize_scene_plan({"requested_goals":None,"speech":"I can hear you.","emotion":"afraid"})
        self.assertEqual(result["kind"], "conversation")
        self.assertEqual(result["goals"], [])

    def test_explicit_plan_is_preserved(self):
        goals = [{"action":"take","target":"flashlight","argument":""}]
        result = normalize_scene_plan({"requested_goals":goals,"speech":"I'll get it.","emotion":"cautious"})
        self.assertEqual(result["kind"], "action")
        self.assertEqual(result["goals"], goals)

    def test_invalid_wire_not_promoted(self):
        for goals in ([], "take", [{"action":"take"}]):
            with self.assertRaises(BackendUnavailable):
                normalize_scene_plan({"requested_goals":goals,"speech":"I'll try.","emotion":"cautious"})
        with self.assertRaises(BackendUnavailable):
            normalize_scene_plan({"requested_goals":None,"speech":"Fine.","emotion":"calm","kind":"action"})

    def test_schema_disallows_empty_action_array(self):
        null, array = PLAN_SCHEMA["properties"]["requested_goals"]["anyOf"]
        self.assertEqual(null["type"], "null")
        self.assertEqual(array["minItems"], 1)
