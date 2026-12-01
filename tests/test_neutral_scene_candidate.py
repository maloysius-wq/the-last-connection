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
            self.assertEqual([h["source"] for h in data["recent_dialogue"]], ["operator_report","eli_prior_speech"])
            self.assertEqual([h["turn"] for h in data["recent_dialogue"]], [1,2])
            self.assertEqual(data["Eli_confirmed_events"], [])
            self.assertIn("Eli_room", data)
            self.assertNotIn(user, messages[0]["content"])
            base = RecoveryAgent(RecoveryBackend(), store, ROOT / "data/characters/eli.json")
            self.assertEqual(agent.conversation_system, base.conversation_system)

    def test_non_action_contract_requires_empty_goals(self):
        from tools.neutral_scene_candidate import SCENE_CONTRACT
        self.assertIn("goals MUST be []", SCENE_CONTRACT)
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
            "latest_line":{"speaker":"Operator","line":"Would picking up the scissors help?"},
            "Eli_confirmed_events":[],"confirmed_code":"",
        }
        messages = [{"role":"system","content":"scene"},
                    {"role":"user","content":json.dumps(scene_context)}]
        result = backend.plan_goals(messages)
        self.assertEqual(len(calls), 2)
        self.assertEqual(result["kind"], "clarify")
        self.assertEqual(result["goals"], [])
        action_context = json.loads(calls[1][-1]["content"])
        self.assertEqual(action_context["operator_request"], "Would picking up the scissors help?")
        self.assertIn("flashlight", action_context["visible_object_catalog"])
        self.assertIn("NEVER substitute another available object", calls[1][0]["content"])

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
        self.assertLess(len(ACTION_ONLY_CONTRACT), 5300)
        self.assertIn("NEVER substitute another available object", ACTION_ONLY_CONTRACT)
        self.assertIn("Pick up the flashlight and turn it on", ACTION_ONLY_CONTRACT)

    def test_missing_keypad_code_becomes_spoken_clarification(self):
        backend = NeutralSceneBackend()
        calls = []
        backend.original.plan_goals = lambda messages: calls.append(messages) or {
            "kind":"action","speech":"I'll enter the code.","emotion":"cautious",
            "goals":[{"action":"enter_code","target":"keypad","argument":"???"}]}
        context = {"Eli_room":{"objects":{"keypad":{"description":"keypad"}}},
                   "latest_line":{"speaker":"Operator","line":"Enter the code on the keypad."},
                   "Eli_confirmed_events":[],"confirmed_code":{"confirmed_code":None}}
        result = backend.plan_goals([{"role":"system","content":"scene"},
                                     {"role":"user","content":json.dumps(context)}])
        self.assertEqual(len(calls), 0)
        self.assertEqual(result["kind"], "clarify")
        self.assertEqual(result["goals"], [])
        self.assertIn("four digits", result["speech"])
        self.assertEqual(backend.last_model_calls, 0)

    def test_torch_alias_is_passed_as_flashlight_target(self):
        backend = NeutralSceneBackend()
        calls = []
        def fake(messages):
            calls.append(messages)
            context = json.loads(messages[-1]["content"])
            self.assertEqual(context["canonical_aliases"]["torch"], "flashlight")
            return {"kind":"action","speech":"I'll pick up the flashlight.",
                    "emotion":"cautious",
                    "goals":[{"action":"take","target":"flashlight","argument":""}]}
        backend.original.plan_goals = fake
        context = {"Eli_room":{"objects":{"flashlight":{"description":"A metal flashlight resting on the desk.","visible":True,"can_take":True}},
                               "inventory":[],"conditions":{}},
                   "latest_line":{"speaker":"Operator","line":"Could you lift the little handheld torch from the desk?"},
                   "recent_dialogue":[],"Eli_confirmed_events":[],"confirmed_code":{"confirmed_code":None}}
        result = backend.plan_goals([{"role":"system","content":"scene"},
                                     {"role":"user","content":json.dumps(context)}])
        self.assertEqual(len(calls), 1)
        self.assertEqual(backend.last_model_calls, 1)
        self.assertEqual(result["kind"], "action")
        self.assertEqual(result["goals"][0]["target"], "flashlight")

    def test_empty_clarification_gets_a_spoken_question(self):
        backend = NeutralSceneBackend()
        calls = []
        def fake(messages):
            calls.append(messages)
            if len(calls) == 1:
                return {"kind":"action","speech":"Pick it up.","emotion":"cautious",
                        "goals":[{"action":"take","target":"scissors","argument":""}]}
            return {"kind":"clarify","speech":"","emotion":"cautious","goals":[]}
        backend.original.plan_goals = fake
        context = {"Eli_room":{"objects":{"flashlight":{"description":"A flashlight"}},
                               "inventory":[],"conditions":{}},
                   "latest_line":{"speaker":"Operator","line":"Would picking up the scissors help?"},
                   "Eli_confirmed_events":[],"confirmed_code":{"confirmed_code":None}}
        result = backend.plan_goals([{"role":"system","content":"scene"},
                                     {"role":"user","content":json.dumps(context)}])
        self.assertEqual(result["kind"], "clarify")
        self.assertTrue(result["speech"].strip())

    def test_action_acknowledgment_accepts_lift_synonym(self):
        from ai_bridge.agent import Agent
        verified = ({"action":"take","target":"flashlight","argument":""},)
        speech = "I'll lift the flashlight from the desk."
        self.assertEqual(Agent._safe_live_action_acknowledgment(speech, verified), speech)

    def test_scene_author_emotion_is_preserved_for_action_reply(self):
        backend = NeutralSceneBackend()
        calls = []
        def fake(messages):
            calls.append(messages)
            if len(calls) == 1:
                return {"kind":"action","speech":"I'm uneasy, but I'll pick it up.",
                        "emotion":"afraid","goals":[{"action":"take","target":"flashlight","argument":""}]}
            context = json.loads(messages[-1]["content"])
            self.assertEqual(context["scene_author_emotion"], "afraid")
            self.assertIn("I'm uneasy", context["scene_author_voice"])
            return {"kind":"action","speech":"I'll pick up the flashlight.",
                    "emotion":"calm","goals":[{"action":"take","target":"flashlight","argument":""}]}
        backend.original.plan_goals = fake
        context = {"Eli_room":{"objects":{"flashlight":{"description":"A metal flashlight","can_take":True}},
                               "inventory":[],"conditions":{}},
                   "latest_line":{"speaker":"Operator","line":"Would picking up the flashlight help?"},
                   "Eli_confirmed_events":[],"confirmed_code":{"confirmed_code":None}}
        result = backend.plan_goals([{"role":"system","content":"scene"},
                                     {"role":"user","content":json.dumps(context)}])
        self.assertEqual(result["emotion"], "afraid")


    def test_polite_physical_request_routes_directly_to_action_planner(self):
        backend = NeutralSceneBackend()
        calls = []
        def fake(messages):
            calls.append(messages)
            context = json.loads(messages[-1]["content"])
            self.assertEqual(context["scene_author_kind"], "skipped_explicit_player_command")
            self.assertEqual(context["recent_dialogue"], [{"speaker":"Operator","line":"I'm Alex."}])
            return {"kind":"action","speech":"I'll lift the flashlight from the desk.",
                    "emotion":"afraid","goals":[{"action":"take","target":"flashlight","argument":""}]}
        backend.original.plan_goals = fake
        context = {"Eli_room":{"objects":{"flashlight":{"description":"A metal flashlight on the desk.",
                                                       "visible":True,"can_take":True}},
                               "inventory":[],"conditions":{}},
                   "latest_line":{"speaker":"Operator","line":"Could you lift the little handheld torch from the desk?"},
                   "recent_dialogue":[{"speaker":"Operator","line":"I'm Alex."}],
                   "Eli_confirmed_events":[],"confirmed_code":{"confirmed_code":None}}
        result = backend.plan_goals([{"role":"system","content":"scene"},
                                     {"role":"user","content":json.dumps(context)}])
        self.assertEqual(len(calls), 1)
        self.assertEqual(backend.last_model_calls, 1)
        self.assertEqual(result["kind"], "action")
        self.assertEqual(result["goals"][0]["target"], "flashlight")
        self.assertEqual(backend.last_plan_trace["routing"], "single_pass_action_planner")

    def test_electrical_controls_alias_routes_inspection(self):
        backend = NeutralSceneBackend()
        calls = []
        def fake(messages):
            calls.append(messages)
            context = json.loads(messages[-1]["content"])
            self.assertEqual(context["canonical_aliases"]["electrical controls"], "breaker_box")
            return {"kind":"action","speech":"I'll examine the electrical controls.",
                    "emotion":"cautious","goals":[{"action":"inspect","target":"breaker_box","argument":""}]}
        backend.original.plan_goals = fake
        context = {"Eli_room":{"objects":{"breaker_box":{"description":"A breaker box on the back wall.",
                                                       "visible":True,"can_take":False}},
                               "inventory":[],"conditions":{}},
                   "latest_line":{"speaker":"Operator","line":"Examine the electrical controls on the back wall."},
                   "recent_dialogue":[],"Eli_confirmed_events":[],"confirmed_code":{"confirmed_code":None}}
        result = backend.plan_goals([{"role":"system","content":"scene"},
                                     {"role":"user","content":json.dumps(context)}])
        self.assertEqual(len(calls), 1)
        self.assertEqual(backend.last_model_calls, 1)
        self.assertEqual(result["kind"], "action")
        self.assertEqual(result["goals"][0]["target"], "breaker_box")

    def test_hypothetical_stays_conversation_without_action_pass(self):
        backend = NeutralSceneBackend()
        calls = []
        backend.original.plan_goals = lambda messages: calls.append(messages) or {
            "kind":"conversation","speech":"I don't know what would happen.","emotion":"afraid","goals":[]}
        context = {"latest_line":{"speaker":"Operator","line":"What do you think would happen if you opened the door?"}}
        result = backend.plan_goals([{"role":"system","content":"scene"},
                                     {"role":"user","content":json.dumps(context)}])
        self.assertEqual(len(calls), 1)
        self.assertEqual(backend.last_model_calls, 1)
        self.assertEqual(result["kind"], "conversation")

    def test_negative_command_is_not_promoted_to_action(self):
        backend = NeutralSceneBackend()
        calls = []
        backend.original.plan_goals = lambda messages: calls.append(messages) or {
            "kind":"conversation","speech":"Okay, I won't touch it.","emotion":"cautious","goals":[]}
        context = {"latest_line":{"speaker":"Operator","line":"Don't pick up the flashlight."}}
        result = backend.plan_goals([{"role":"system","content":"scene"},
                                     {"role":"user","content":json.dumps(context)}])
        self.assertEqual(len(calls), 1)
        self.assertEqual(result["kind"], "conversation")

    def test_missing_code_is_clarified_even_if_scene_author_treats_as_conversation(self):
        backend = NeutralSceneBackend()
        calls = []
        backend.original.plan_goals = lambda messages: calls.append(messages) or {
            "kind":"conversation","speech":"I don't know what you want me to enter.","emotion":"afraid","goals":[]}
        context = {"Eli_room":{"objects":{"keypad":{"description":"four-digit keypad","visible":True}}},
                   "latest_line":{"speaker":"Operator","line":"Enter the code on the keypad."},
                   "Eli_confirmed_events":[],"confirmed_code":{"confirmed_code":None}}
        result = backend.plan_goals([{"role":"system","content":"scene"},
                                     {"role":"user","content":json.dumps(context)}])
        self.assertEqual(len(calls), 0)
        self.assertEqual(backend.last_model_calls, 0)
        self.assertEqual(result["kind"], "clarify")
        self.assertIn("four digits", result["speech"])


    def test_direct_polite_action_uses_one_model_call_and_grounded_alias(self):
        backend = NeutralSceneBackend()
        calls = []
        def fake(messages):
            calls.append(messages)
            context = json.loads(messages[-1]["content"])
            self.assertEqual(context["canonical_aliases"]["torch"], "flashlight")
            self.assertEqual(context["scene_author_kind"], "skipped_explicit_player_command")
            self.assertEqual(context["recent_dialogue"], [])
            return {"kind":"action","speech":"I'll lift the flashlight from the desk.",
                    "emotion":"cautious","goals":[{"action":"take","target":"flashlight","argument":""}]}
        backend.original.plan_goals = fake
        context = {"Eli_room":{"objects":{"flashlight":{"description":"A metal flashlight on the desk.",
                                                       "visible":True,"can_take":True}},
                               "inventory":[],"conditions":{}},
                   "latest_line":{"speaker":"Operator","line":"Could you lift the little handheld torch from the desk?"},
                   "recent_dialogue":[],"Eli_confirmed_events":[],"confirmed_code":{"confirmed_code":None}}
        result = backend.plan_goals([{"role":"system","content":"scene"},
                                     {"role":"user","content":json.dumps(context)}])
        self.assertEqual(len(calls), 1)
        self.assertEqual(backend.last_model_calls, 1)
        self.assertEqual(result["kind"], "action")
        self.assertEqual(result["goals"], [{"action":"take","target":"flashlight","argument":""}])
        self.assertEqual(backend.last_plan_trace["routing"], "single_pass_action_planner")

    def test_unrequested_flashlight_activation_is_removed(self):
        backend = NeutralSceneBackend()
        calls = []
        def fake(messages):
            calls.append(messages)
            return {"kind":"action","speech":"I'll pick up the flashlight and turn it on.",
                    "emotion":"cautious","goals":[
                        {"action":"take","target":"flashlight","argument":""},
                        {"action":"use","target":"flashlight","argument":"on"}]}
        backend.original.plan_goals = fake
        context = {"Eli_room":{"objects":{"flashlight":{"description":"A metal flashlight on the desk.",
                                                       "visible":True,"can_take":True}},
                               "inventory":[],"conditions":{}},
                   "latest_line":{"speaker":"Operator","line":"Could you lift the little handheld torch from the desk?"},
                   "recent_dialogue":[],"Eli_confirmed_events":[],"confirmed_code":{"confirmed_code":None}}
        result = backend.plan_goals([{"role":"system","content":"scene"},
                                     {"role":"user","content":json.dumps(context)}])
        self.assertEqual(len(calls), 1)
        self.assertEqual(result["goals"], [{"action":"take","target":"flashlight","argument":""}])
        self.assertEqual(result["speech"], "I'll pick up the flashlight.")
        self.assertTrue(backend.last_plan_trace["removed_unrequested_flashlight_state"])

    def test_flashlight_state_requires_an_explicit_positive_instruction(self):
        from tools.neutral_scene_candidate import requested_flashlight_state, remove_unrequested_flashlight_state_claim
        self.assertIsNone(requested_flashlight_state("Pick up the flashlight."))
        self.assertIsNone(requested_flashlight_state("Could you lift the little handheld torch?"))
        self.assertIsNone(requested_flashlight_state("Pick up the flashlight but leave it switched off."))
        self.assertIsNone(requested_flashlight_state("Pick up the flashlight, but don't turn it on."))
        self.assertEqual(requested_flashlight_state("Pick up the flashlight and turn it on."), "on")
        self.assertEqual(requested_flashlight_state("Switch the flashlight off."), "off")
        self.assertEqual(requested_flashlight_state("Turn on the handheld torch."), "on")
        creative = ("Go use your fingers to grasp the light stick on the surface over there, "
                    "and make it so light comes out of it.")
        self.assertEqual(requested_flashlight_state(creative), "on")
        self.assertEqual(requested_flashlight_state("Make the flashlight shine."), "on")
        self.assertIsNone(requested_flashlight_state(
            "Pick up the light stick, but don't make it so light comes out of it."))
        self.assertEqual(
            remove_unrequested_flashlight_state_claim(
                "I'll pick up the light stick and make it shine."),
            "I'll pick up the light stick.")

    def test_explicit_compound_flashlight_request_keeps_activation(self):
        backend = NeutralSceneBackend()
        backend.original.plan_goals = lambda messages: {
            "kind":"action","speech":"I'll pick up the flashlight and turn it on.",
            "emotion":"cautious","goals":[
                {"action":"take","target":"flashlight","argument":""},
                {"action":"use","target":"flashlight","argument":"on"}]}
        context = {"Eli_room":{"objects":{"flashlight":{"description":"A flashlight","visible":True,"can_take":True}},
                               "inventory":[],"conditions":{}},
                   "latest_line":{"speaker":"Operator","line":"Pick up the flashlight and turn it on."},
                   "recent_dialogue":[],"Eli_confirmed_events":[],"confirmed_code":{"confirmed_code":None}}
        result = backend.plan_goals([{"role":"system","content":"scene"},
                                     {"role":"user","content":json.dumps(context)}])
        self.assertEqual(result["goals"], [
            {"action":"take","target":"flashlight","argument":""},
            {"action":"use","target":"flashlight","argument":"on"}])



    def test_remote_display_correction_must_be_acknowledged_explicitly(self):
        from tools.neutral_scene_candidate import SCENE_CONTRACT
        self.assertIn("Right, the display is in your room, not mine.", SCENE_CONTRACT)
        self.assertIn("Do not start by repeating", SCENE_CONTRACT)

    def test_missing_object_clarification_asks_where_to_look(self):
        backend = NeutralSceneBackend()
        backend.original.plan_goals = lambda messages: {
            "kind":"clarify","speech":"I don't see any scissors in the room.",
            "emotion":"cautious","goals":[]}
        context = {"Eli_room":{"objects":{"flashlight":{"description":"A flashlight","visible":True}}},
                   "latest_line":{"speaker":"Operator","line":"Pick up the scissors."},
                   "recent_dialogue":[],"Eli_confirmed_events":[],"confirmed_code":{"confirmed_code":None}}
        result = backend.plan_goals([{"role":"system","content":"scene"},
                                     {"role":"user","content":json.dumps(context)}])
        self.assertEqual(result["kind"], "clarify")
        self.assertIn("Where should I look?", result["speech"])



    def test_portable_launcher_defaults_to_neutral_scene_and_respects_explicit_profiles(self):
        from portable.launcher import build_dialogue_backend, dialogue_agent_type
        from ai_bridge.neutral_scene import NeutralSceneBackend as PackagedBackend
        from ai_bridge.neutral_scene import NeutralSceneCandidate as PackagedAgent
        backend = build_dialogue_backend({"dialogue_profile":"neutral_scene_dualpass"})
        self.assertIsInstance(backend, PackagedBackend)
        self.assertIs(dialogue_agent_type(backend), PackagedAgent)
        for config in ({}, {"model_path": "D:/models/eli.gguf"},
                       {"compact_dialogue": True}, {"dialogue_profile": None},
                       {"dialogue_profile": ""}, {"dialogue_profile": "unknown"}):
            with self.subTest(config=config):
                original = dict(config)
                default = build_dialogue_backend(config)
                self.assertIsInstance(default, PackagedBackend)
                self.assertEqual(default.profile, "neutral_scene_dualpass")
                self.assertIs(dialogue_agent_type(default), PackagedAgent)
                self.assertEqual(config, original)
        legacy = build_dialogue_backend({"dialogue_profile":"nov23_recovery"})
        self.assertIs(type(legacy), RecoveryBackend)
        self.assertIs(dialogue_agent_type(legacy), RecoveryAgent)



    def test_remote_display_location_correction_is_detected_and_repaired(self):
        from tools.neutral_scene_candidate import (
            is_remote_display_location_correction,
            acknowledge_remote_display_correction,
        )
        request = "No, the display is in my room, not yours. You are somewhere else. What can you see around you?"
        self.assertTrue(is_remote_display_location_correction(request))
        raw = ("I don't see a display. I'm in a maintenance chamber, dimly lit. "
               "The room is small, with a desk, a breaker box, and a broken door. Can you explain that again? "
               "What do you mean by 'you're somewhere else'? I don't see any screen or display at all. "
               "Are you saying I'm not in this room?")
        repaired = acknowledge_remote_display_correction(raw, {
            "objects": {
                "desk":{"visible":True},
                "breaker_box":{"visible":True},
                "exit_door":{"visible":True,"description":"A heavy locked door on the back wall."},
            }})
        self.assertIn("The display is in your room, not mine.", repaired)
        self.assertIn("maintenance chamber", repaired)
        self.assertIn("desk", repaired)
        self.assertIn("locked door", repaired)
        self.assertNotIn("broken door", repaired)
        self.assertNotIn("explain that again", repaired)
        self.assertNotIn("I don't see a display", repaired)
        self.assertNotIn("What do you mean", repaired)
        self.assertNotIn("Are you saying", repaired)

    def test_remote_display_repair_runs_only_for_clear_location_correction(self):
        backend = NeutralSceneBackend()
        backend.original.plan_goals = lambda messages: {
            "kind":"conversation","speech":"I don't see a display. What do you mean?",
            "emotion":"afraid","goals":[]}
        context = {"Eli_room":{"objects":{"desk":{"visible":True}}},
                   "latest_line":{"speaker":"Operator","line":"No, the display is in my room, not yours. You are somewhere else."},
                   "Eli_confirmed_events":[],"confirmed_code":{"confirmed_code":None}}
        result = backend.plan_goals([{"role":"system","content":"scene"},
                                     {"role":"user","content":json.dumps(context)}])
        self.assertIn("display is in your room, not mine", result["speech"])
        self.assertTrue(backend.last_plan_trace["remote_display_correction_repaired"])
        self.assertEqual(backend.last_model_calls, 1)



    def test_light_stick_alias_preserves_explicit_natural_activation(self):
        backend = NeutralSceneBackend()
        calls = []
        def fake(messages):
            calls.append(messages)
            context = json.loads(messages[-1]["content"])
            self.assertEqual(context["canonical_aliases"]["light stick"], "flashlight")
            self.assertEqual(context["operator_request"], request)
            self.assertEqual(context["grounded_request"], request.replace("light stick", "flashlight"))
            return {"kind":"action","speech":"I'll pick up the light stick and make it shine.",
                    "emotion":"cautious","goals":[
                        {"action":"take","target":"flashlight","argument":""},
                        {"action":"use","target":"flashlight","argument":"on"}]}
        backend.original.plan_goals = fake
        request = ("Go use your fingers to grasp the light stick on the surface over there, "
                   "and make it so light comes out of it.")
        context = {"Eli_room":{"objects":{"flashlight":{"description":"A metal flashlight resting on the desk.",
                                                       "visible":True,"can_take":True}},
                               "inventory":[],"conditions":{}},
                   "latest_line":{"speaker":"Operator","line":request},
                   "recent_dialogue":[],"Eli_confirmed_events":[],
                   "confirmed_code":{"confirmed_code":None}}
        result = backend.plan_goals([{"role":"system","content":"scene"},
                                     {"role":"user","content":json.dumps(context)}])
        self.assertEqual(len(calls), 1)
        self.assertEqual(backend.last_model_calls, 1)
        self.assertEqual(result["goals"], [
            {"action":"take","target":"flashlight","argument":""},
            {"action":"use","target":"flashlight","argument":"on"}])



    def test_grounded_request_preserves_negation_and_other_objects(self):
        backend = NeutralSceneBackend()
        request = "Pick up the handheld torch but don't turn it on, then inspect the scissors."
        def fake(messages):
            context = json.loads(messages[-1]["content"])
            self.assertEqual(context["operator_request"], request)
            self.assertEqual(context["grounded_request"],
                             "Pick up the flashlight but don't turn it on, then inspect the scissors.")
            return {"kind":"clarify","speech":"Where are the scissors?",
                    "emotion":"cautious","goals":[]}
        backend.original.plan_goals = fake
        context = {"Eli_room":{"objects":{"flashlight":{"visible":True,"can_take":True}}},
                   "latest_line":{"speaker":"Operator","line":request}}
        result = backend.plan_goals([{"role":"system","content":"scene"},
                                     {"role":"user","content":json.dumps(context)}])
        self.assertEqual(result["goals"], [])

    def test_no_alias_for_hidden_flashlight(self):
        backend = NeutralSceneBackend()
        def fake(messages):
            context = json.loads(messages[-1]["content"])
            self.assertNotIn("grounded_request", context)
            self.assertNotIn("canonical_aliases", context)
            return {"kind":"clarify","speech":"Where is it?","emotion":"cautious","goals":[]}
        backend.original.plan_goals = fake
        context = {"Eli_room":{"objects":{"flashlight":{"visible":False,"can_take":True}}},
                   "latest_line":{"speaker":"Operator","line":"Pick up the light stick."}}
        result = backend.plan_goals([{"role":"system","content":"scene"},
                                     {"role":"user","content":json.dumps(context)}])
        self.assertEqual(result["goals"], [])


    def test_real_world_serializer_preserves_grounding_evidence_end_to_end(self):
        from copy import deepcopy
        world = json.loads((ROOT / "tests/fixtures/recovery_dialogue_1796055767.json").read_text())["world"]
        request = ("Go use your fingers to grasp the light stick on the surface over there, "
                   "and make it so light comes out of it.")
        for visible in (True, False):
            with self.subTest(visible=visible), TemporaryDirectory() as tmp:
                snapshot = deepcopy(world)
                snapshot["objects"]["flashlight"]["visible"] = visible
                original_snapshot = deepcopy(snapshot)
                backend = NeutralSceneBackend()
                agent = NeutralSceneCandidate(backend, SessionStore(Path(tmp)),
                                              ROOT / "data/characters/eli.json")
                def fake(messages):
                    context = json.loads(messages[-1]["content"])
                    self.assertEqual(context["operator_request"], request)
                    if visible:
                        self.assertTrue(context["visible_object_catalog"]["flashlight"]["visible"])
                        self.assertEqual(context["canonical_aliases"]["light stick"], "flashlight")
                        self.assertEqual(context["grounded_request"], request.replace("light stick", "flashlight"))
                        return {"kind":"action","speech":"I'll pick up the flashlight and turn it on.",
                                "emotion":"cautious","goals":[
                                    {"action":"take","target":"flashlight","argument":""},
                                    {"action":"use","target":"flashlight","argument":"on"}]}
                    self.assertNotIn("flashlight", context["visible_object_catalog"])
                    self.assertNotIn("canonical_aliases", context)
                    self.assertNotIn("grounded_request", context)
                    return {"kind":"clarify","speech":"Where should I look?",
                            "emotion":"cautious","goals":[]}
                backend.original.plan_goals = fake
                decision = agent.decide("fixture", request, snapshot)
                self.assertEqual(snapshot, original_snapshot)
                self.assertEqual(backend.last_model_calls, 1)
                self.assertEqual(len(decision.actions), 2 if visible else 0)
                if visible:
                    self.assertEqual([(g["action"], g["target"], g["argument"]) for g in decision.actions],
                                     [("take","flashlight",""),("use","flashlight","on")])


    def test_reported_speech_is_not_direct_instruction(self):
        from ai_bridge.neutral_scene import is_explicit_physical_request
        self.assertFalse(is_explicit_physical_request('You said "could you open the door?" Why?'))
        self.assertFalse(is_explicit_physical_request("I saw you pick up the flashlight."))
        self.assertTrue(is_explicit_physical_request("Never mind that. Turn that flashlight on please."))

    def test_held_flashlight_after_conversation_preamble(self):
        from ai_bridge.neutral_scene import requested_flashlight_state
        request = "Not sure about that. Turn that flashlight on please."
        self.assertEqual(requested_flashlight_state(request), "on")
        self.assertEqual(requested_flashlight_state("Switch your torch off."), "off")
        self.assertIsNone(requested_flashlight_state('You said "turn that flashlight on". Why?'))
        backend = NeutralSceneBackend()
        def fake(messages):
            ctx = json.loads(messages[-1]["content"])
            self.assertEqual(ctx["operator_request"], request)
            self.assertEqual(ctx["visible_object_catalog"]["flashlight"]["held"], True)
            return {"kind":"action","speech":"I'll switch it on.","emotion":"cautious",
                    "goals":[{"action":"use","target":"flashlight","argument":"on"}]}
        backend.original.plan_goals = fake
        ctx = {"latest_line":{"speaker":"Operator","line":request},
               "Eli_room":{"objects":{"flashlight":{"visible":True,"held":True,"can_take":False}},
                           "inventory":["flashlight"]}}
        result = backend.plan_goals([{"role":"system","content":"scene"},
                                     {"role":"user","content":json.dumps(ctx)}])
        self.assertEqual(result["goals"], [{"action":"use","target":"flashlight","argument":"on"}])
        self.assertEqual(backend.last_model_calls, 1)

    def test_repeat_repair_never_authorizes_action(self):
        backend = NeutralSceneBackend()
        previous = "I don't know if you can really see me through that screen."
        responses = iter([{"kind":"conversation","speech":previous,"emotion":"cautious","goals":[]},
                          {"kind":"action","speech":"I'll open the door.","emotion":"cautious",
                           "goals":[{"action":"use","target":"exit_door","argument":""}]}])
        backend.original.plan_goals = lambda messages: next(responses)
        context = {"latest_line":{"speaker":"Operator","line":"I can see you. Can you acknowledge that?"},
                   "recent_dialogue":[{"speaker":"Eli","line":previous}]}
        result = backend.plan_goals([{"role":"system","content":"scene"},
                                     {"role":"user","content":json.dumps(context)}])
        self.assertEqual(result["goals"], [])
        self.assertNotEqual(result["speech"], previous)
        self.assertEqual(backend.last_model_calls, 2)

    def test_repeat_repair_accepts_fresh_conversation(self):
        backend = NeutralSceneBackend()
        previous = "I don't know if you can really see me through that screen."
        fresh = "Okay, I believe you can see me."
        responses = iter([{"kind":"conversation","speech":previous,"emotion":"cautious","goals":[]},
                          {"kind":"conversation","speech":fresh,"emotion":"cautious","goals":[]}])
        backend.original.plan_goals = lambda messages: next(responses)
        ctx = {"latest_line":{"speaker":"Operator","line":"I can see you."},
               "recent_dialogue":[{"speaker":"Eli","line":previous}]}
        result = backend.plan_goals([{"role":"system","content":"scene"},
                                     {"role":"user","content":json.dumps(ctx)}])
        self.assertEqual(result["speech"], fresh)
        self.assertEqual(backend.last_model_calls, 2)


    def test_transcript_provenance_does_not_confuse_operator_with_eli(self):
        from ai_bridge.neutral_scene import dialogue_provenance
        history = [{"speaker":"Operator","line":"The radio is broken.","turn":1},
                   {"speaker":"Eli","line":"Maybe the system is unstable.","turn":2}]
        self.assertEqual(dialogue_provenance(history, "You said the system was unstable.")["turn"], 2)
        self.assertEqual(dialogue_provenance(history, "You said the radio is broken."), {})
        self.assertEqual(dialogue_provenance(history, "What is your name?"), {})

    def test_verified_repetition_denial_is_repaired(self):
        from ai_bridge.neutral_scene import dialogue_provenance
        previous = "I don't know whether the video feed is a loop or not."
        history = [{"speaker":"Eli","line":previous},
                   {"speaker":"Operator","line":"I told you it was live."},
                   {"speaker":"Eli","line":previous}]
        self.assertEqual(dialogue_provenance(history, "You repeated yourself.")["occurrences"], 2)
        self.assertEqual(dialogue_provenance(history, "I repeated myself."), {})
        backend = NeutralSceneBackend()
        calls = []
        def fake(messages):
            calls.append(messages)
            evidence = json.loads(messages[-1]["content"])["verified_dialogue_reference"]
            self.assertEqual(evidence["speaker"], "Eli")
            return {"kind":"conversation","speech":"I didn't repeat myself.",
                    "emotion":"cautious","goals":[]}
        backend.original.plan_goals = fake
        context = {"latest_line":{"speaker":"Operator","line":"You repeated yourself."},
                   "recent_dialogue":history}
        result = backend.plan_goals([{"role":"system","content":"scene"},
                                     {"role":"user","content":json.dumps(context)}])
        self.assertEqual(result["goals"], [])
        self.assertIn("I repeated myself", result["speech"])
        self.assertEqual(len(calls), 2)

    def test_prior_statement_denial_is_repaired_without_actions(self):
        backend = NeutralSceneBackend()
        replies = iter([
            {"kind":"conversation","speech":"I didn't bring up the system.",
             "emotion":"cautious","goals":[]},
            {"kind":"conversation","speech":"I was wondering if something was controlling this. I don't know for sure.",
             "emotion":"cautious","goals":[]}])
        def fake(messages):
            ctx = json.loads(messages[-1]["content"])
            self.assertEqual(ctx["verified_dialogue_reference"]["statement"], "Maybe the system is unstable.")
            return next(replies)
        backend.original.plan_goals = fake
        ctx = {"latest_line":{"speaker":"Operator","line":"What system? You were the one who brought that up."},
               "recent_dialogue":[{"speaker":"Eli","line":"Maybe the system is unstable.","turn":2}]}
        result = backend.plan_goals([{"role":"system","content":"scene"},
                                     {"role":"user","content":json.dumps(ctx)}])
        self.assertIn("I was wondering", result["speech"])
        self.assertEqual(result["goals"], [])
        self.assertEqual(backend.last_model_calls, 2)
