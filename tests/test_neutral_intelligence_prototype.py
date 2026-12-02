"""Contract checks for the isolated neutral intelligence prototype."""
import unittest
from ai_bridge.neutral_intelligence import native_history, NEUTRAL_ACTION, NEUTRAL_SCENE, operator_name, retained_operator_reports, relevant_transcript, focused_world_evidence
from tools.replay_neutral_intelligence import CONTINUOUS

class IntelligencePrototypeTests(unittest.TestCase):
    def test_native_speaker_ownership(self):
        rows=[{"speaker":"Operator","line":"I have a radio."},
              {"speaker":"Eli","line":"I have a flashlight."},
              {"speaker":"Eli","line":"It is off."}]
        self.assertEqual(native_history(rows,"Turn it on."),[
            {"role":"user","content":"I have a radio."},
            {"role":"assistant","content":"I have a flashlight.\nIt is off."},
            {"role":"user","content":"Turn it on."}])
    def test_assistant_first_is_marked_not_fabricated(self):
        result=native_history([{"speaker":"Eli","line":"I suggested it."}],"Why?")
        self.assertIn("unavailable",result[0]["content"])
        self.assertEqual(result[1],{"role":"assistant","content":"I suggested it."})
        self.assertEqual(result[-1],{"role":"user","content":"Why?"})
    def test_preserves_action_requirements(self):
        self.assertIn("NEVER substitute",NEUTRAL_ACTION)
        self.assertIn("Never guess",NEUTRAL_ACTION)
        self.assertNotIn("frightened, guarded person",NEUTRAL_ACTION)
        self.assertIn("goals=[]",NEUTRAL_SCENE)
    def test_reported_name_is_not_eli_identity(self):
        self.assertEqual(operator_name(["My name is Alex.", "Call me Sam."]), "Sam")
        self.assertIsNone(operator_name(['Eli said "My name is Alex."']))
        self.assertIsNone(operator_name(["What is my name?"]))

    def test_older_reports_keep_owner_and_omit_recent_duplicates(self):
        state={"operator_transcript":["My name is Alex.","I have a radio.","I found a note."]}
        recent=[{"speaker":"Operator","line":"I found a note."}]
        self.assertEqual(retained_operator_reports(state,recent),[
            {"speaker":"Operator","reported_words":"My name is Alex."},
            {"speaker":"Operator","reported_words":"I have a radio."}])
        self.assertEqual(retained_operator_reports({"operator_transcript":["x"*1500]},[]),[])

    def test_retrieval_keeps_speaker_and_verbatim_words(self):
        older=[{"speaker":"Operator","reported_words":"I'm holding a broken radio at my desk."}]
        recent=[{"speaker":"Eli","line":"I'm holding a flashlight."},
                {"speaker":"Operator","line":"I found a note at my desk."}]
        result=relevant_transcript("What am I holding?",recent,older)
        self.assertEqual(result,[{"speaker":"Operator","verbatim_prior_statement":older[0]["reported_words"]}])
        result=relevant_transcript("What did I tell you I found at my desk?",recent,older)
        self.assertEqual(result[0]["verbatim_prior_statement"],recent[1]["line"])
        self.assertEqual(result[0]["speaker"],"Operator")
    def test_current_state_remains_engine_evidence(self):
        room={"objects":{"flashlight":{"held":True},"desk":{"visible":True}},
              "inventory":["flashlight"],"conditions":{"flashlight_on":True}}
        focus=focused_world_evidence("Is your torch on now?",room)
        self.assertEqual(focus["matching_visible_objects"],{"flashlight":{"held":True}})
        self.assertTrue(focus["Eli_current_conditions"]["flashlight_on"])
    def test_continuous_oracle(self):
        self.assertEqual(len(CONTINUOUS),24)
        self.assertEqual([p for _,p,_ in CONTINUOUS if p],[
            [["take","flashlight",""]],[["use","flashlight","on"]],[["use","flashlight","off"]]])
        self.assertIn("name",CONTINUOUS[20][0])

if __name__=="__main__":
    unittest.main()
